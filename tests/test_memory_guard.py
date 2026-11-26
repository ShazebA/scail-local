"""The memory guard must stop a running job (resumable) under sustained critical pressure."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import job_manager as jm  # noqa: E402
from comfy_client import Cancelled  # noqa: E402


class FakeClient:
    def interrupt(self): pass
    def queue(self): return {}
    def delete_queued(self, ids): pass
    def free(self, unload=True): pass


class FakeJob:
    def __init__(self, d, s, c, emit, cancelled):
        self.cancelled = cancelled

    def run(self, mask_only=False):
        for _ in range(200):
            if self.cancelled():
                raise Cancelled("cancelled")
            time.sleep(0.05)


def test_guard_stops_job_under_critical_pressure(tmp_path, monkeypatch):
    monkeypatch.setattr(jm, "Job", FakeJob)
    monkeypatch.setattr(jm, "MEM_POLL_SECONDS", 0.1)
    monkeypatch.setattr(jm, "mem_snapshot", lambda: {"used_gb": 47.0, "swap_gb": 30.0, "pressure": 4})
    m = jm.JobManager(tmp_path, FakeClient())
    jid = m.create({"prompt": "x"}, "full")
    m.enqueue(jid)
    for _ in range(100):
        j = m.get(jid)
        if j["status"] in ("failed", "completed", "cancelled"):
            break
        time.sleep(0.1)
    assert j["status"] == "failed", j
    assert "critical memory pressure" in j["message"]
    assert j["progress"]["memory"]["pressure"] == 4
