"""SQLite-backed job history + a single worker thread (one job at a time so concurrent jobs
can't exhaust unified memory)."""
from __future__ import annotations

import json
import queue
import subprocess
import sqlite3
import threading
import time
import traceback
import uuid
from pathlib import Path

from comfy_client import Cancelled, ComfyClient
from pipeline import Job

ACTIVE = {"queued", "preparing", "tracking", "generating", "decoding", "postprocessing"}
MEM_POLL_SECONDS = 5


def mem_snapshot():
    """System memory + macOS pressure level (1 normal, 2 warn, 4 critical)."""
    import psutil
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    try:
        lvl = int(subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                                 capture_output=True, text=True, timeout=3).stdout.strip() or 1)
    except Exception:
        lvl = 1
    return {"used_gb": round((vm.total - vm.available) / 1e9, 1), "swap_gb": round(sw.used / 1e9, 1), "pressure": lvl}


class JobManager:
    def __init__(self, root: Path, client: ComfyClient):
        self.root = Path(root)
        self.jobs_dir = self.root / "outputs" / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.client = client
        self.db_path = self.root / "outputs" / "jobs.db"
        self.lock = threading.Lock()
        self._init_db()
        self.q: queue.Queue = queue.Queue()
        self.cancel_flags: dict[str, bool] = {}
        self.current: str | None = None
        # anything left running by a crash/restart is resumable, not lost
        with self._db() as db:
            n = db.execute("UPDATE jobs SET status='interrupted', message='Interrupted (server restarted) - resume to continue' "
                           "WHERE status IN (%s)" % ",".join("?" * len(ACTIVE)), tuple(ACTIVE)).rowcount
        if n:  # a prompt from the previous backend may still be running in ComfyUI; stop it
            try:
                self.client.interrupt()
                q = self.client.queue()
                self.client.delete_queued([x[1] for x in q.get("queue_pending", [])])
            except Exception:
                pass
        threading.Thread(target=self._worker, daemon=True).start()

    # ------------------------------------------------------------------ db
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def _init_db(self):
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, created REAL, updated REAL, status TEXT, stage TEXT, message TEXT,
                mode TEXT, settings TEXT, progress TEXT, error TEXT, started REAL, finished REAL,
                parent TEXT)""")

    def _update(self, jid, **kw):
        kw["updated"] = time.time()
        cols = ",".join(f"{k}=?" for k in kw)
        with self.lock, self._db() as db:
            db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*[json.dumps(v) if isinstance(v, (dict, list)) else v for v in kw.values()], jid))

    def get(self, jid):
        with self._db() as db:
            r = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        return self._row(r) if r else None

    def list(self, limit=100):
        with self._db() as db:
            rows = db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def _row(self, r):
        d = dict(r)
        for k in ("settings", "progress"):
            d[k] = json.loads(d[k]) if d.get(k) else {}
        jd = self.jobs_dir / d["id"]
        st = jd / "state.json"
        d["state"] = json.loads(st.read_text()) if st.exists() else {}
        d["files"] = sorted(p.name for p in jd.glob("*") if p.is_file() and p.suffix in (".mp4", ".png", ".mov", ".webm", ".jpg", ".jpeg", ".webp", ".m4v"))
        d["segments_done"] = len(list(jd.glob("segments/seg*/.done")))
        d["queue_position"] = self._queue_pos(d["id"]) if d["status"] == "queued" else None
        return d

    def _queue_pos(self, jid):
        return list(self.q.queue).index(jid) + 1 if jid in list(self.q.queue) else None

    # ------------------------------------------------------------- actions
    def create(self, settings: dict, mode: str, parent: str | None = None) -> str:
        jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        (self.jobs_dir / jid).mkdir(parents=True)
        with self.lock, self._db() as db:
            db.execute("INSERT INTO jobs(id,created,updated,status,stage,message,mode,settings,progress,parent) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (jid, time.time(), time.time(), "new", "", "", mode,
                                                       json.dumps(settings), "{}", parent))
        return jid

    def enqueue(self, jid, mode=None, settings=None):
        kw = {"status": "queued", "stage": "queued", "message": "Waiting for the GPU", "error": None}
        if mode:
            kw["mode"] = mode
        if settings is not None:
            kw["settings"] = settings
        self.cancel_flags[jid] = False
        self._update(jid, **kw)
        self.q.put(jid)

    def cancel(self, jid):
        j = self.get(jid)
        if not j:
            return False
        self.cancel_flags[jid] = True
        if j["status"] == "queued":
            self._update(jid, status="cancelled", stage="cancelled", message="Cancelled before start")
        return True

    # -------------------------------------------------------------- worker
    def _worker(self):
        while True:
            jid = self.q.get()
            j = self.get(jid)
            if not j or j["status"] != "queued" or self.cancel_flags.get(jid):
                continue
            self.current = jid
            t0 = time.time()
            peak = {"used_gb": 0, "swap_gb": 0, "pressure": 1, "swap_start_gb": mem_snapshot()["swap_gb"]}
            self.mem_reason = None
            stop_mon = threading.Event()

            def monitor(jid=jid):
                crit = 0
                while not stop_mon.wait(MEM_POLL_SECONDS):
                    m = mem_snapshot()
                    for k in ("used_gb", "swap_gb", "pressure"):
                        peak[k] = max(peak[k], m[k])
                    crit = crit + 1 if m["pressure"] >= 4 else 0
                    if crit >= 3:  # ~15 s of critical pressure: stop before the system becomes unstable
                        self.mem_reason = (f"Stopped: critical memory pressure (used {m['used_gb']} GB, swap {m['swap_gb']} GB). "
                                           "Use a smaller preset/fewer frames or close other apps, then Resume.")
                        self.cancel_flags[jid] = True
                        return
            threading.Thread(target=monitor, daemon=True).start()
            self._update(jid, status="preparing", stage="preparing", message="Preparing input", started=t0)

            def emit(e, jid=jid):
                stage = e.get("stage", "")
                prog = {k: v for k, v in e.items() if k in ("segment", "segments", "step", "steps", "node")}
                prog["elapsed"] = round(time.time() - t0, 1)
                prog["memory"] = dict(peak)
                self._update(jid, status=stage, stage=stage, message=e.get("message") or e.get("node") or stage,
                             progress=prog)
            try:
                job = Job(self.jobs_dir / jid, j["settings"], self.client, emit,
                          cancelled=lambda jid=jid: self.cancel_flags.get(jid, False))
                if j["mode"] == "mask":
                    job.run(mask_only=True)
                    self._update(jid, status="mask_ready", stage="mask_ready",
                                 message="Mask ready - check the preview, then Generate", finished=time.time(),
                                 progress={"elapsed": round(time.time() - t0, 1), "memory": dict(peak)})
                else:
                    job.run()
                    self._update(jid, status="completed", stage="completed", message="Done", finished=time.time(),
                                 progress={"elapsed": round(time.time() - t0, 1), "memory": dict(peak)})
            except Cancelled:
                self._update(jid, status="failed" if self.mem_reason else "cancelled",
                             stage="failed" if self.mem_reason else "cancelled",
                             message=self.mem_reason or "Cancelled - completed segments are kept; resume to continue",
                             finished=time.time(), progress={"elapsed": round(time.time() - t0, 1), "memory": dict(peak)})
            except Exception as ex:  # noqa: BLE001
                self._update(jid, status="failed", stage="failed", message=str(ex)[:500],
                             error=traceback.format_exc()[-6000:], finished=time.time(),
                             progress={"elapsed": round(time.time() - t0, 1)})
            finally:
                stop_mon.set()
                self.current = None
                try:
                    self.client.free(unload=False)  # release cached activations, keep weights
                except Exception:
                    pass
