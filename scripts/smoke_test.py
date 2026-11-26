#!/usr/bin/env python3
"""End-to-end smoke test / benchmark through the real pipeline (no UI).

  python scripts/smoke_test.py --preset draft --frames 17
  python scripts/smoke_test.py --preset draft --frames 33 --segments 2   # segmented test
Writes outputs/jobs/<id>/ and appends a row to logs/benchmarks.jsonl."""
import argparse, json, shutil, sys, threading, time, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import psutil  # noqa: E402
from comfy_client import ComfyClient  # noqa: E402
from pipeline import Job  # noqa: E402

PROMPT = ("A young woman with dark hair tied in a neat high bun, with a few loose strands framing her face, "
          "is dancing outdoors on a sunny coastal hillside. She has a normal-sized head and a slim face, with no "
          "hat, no headwear, and no oversized hair volume. She wears a fitted black long-sleeve crop top with a "
          "shoulder cutout, extremely baggy black cargo pants with straps and pockets, and chunky black combat "
          "boots. She performs energetic dance moves with one leg lifted and arms extended, moving naturally in "
          "front of a large tree, a small white stone house with a terracotta roof, and a bright blue sea under a "
          "clear sky with light clouds.")  # official template prompt for the sample assets


class MemMon(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.peak_used = self.peak_swap = self.peak_comfy = 0
        self.base_swap = psutil.swap_memory().used
        self.stop = False

    def comfy_rss(self):
        tot = 0
        for p in psutil.process_iter(["cmdline", "memory_info"]):
            if p.info["cmdline"] and "main.py" in " ".join(p.info["cmdline"]) and "8188" in " ".join(p.info["cmdline"]):
                tot += p.info["memory_info"].rss
        return tot

    def run(self):
        while not self.stop:
            vm = psutil.virtual_memory()
            self.peak_used = max(self.peak_used, vm.total - vm.available)
            self.peak_swap = max(self.peak_swap, psutil.swap_memory().used)
            self.peak_comfy = max(self.peak_comfy, self.comfy_rss())
            time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="draft")
    ap.add_argument("--frames", type=int)
    ap.add_argument("--segments", type=int, default=1, help="max segments to generate")
    ap.add_argument("--video", default=str(ROOT / "tests/assets/driving_outdoor_dance.mp4"))
    ap.add_argument("--ref", default=str(ROOT / "tests/assets/reference_streetwear_character.png"))
    ap.add_argument("--prompt", default=PROMPT)
    ap.add_argument("--subject", default="human")
    ap.add_argument("--set", action="append", default=[], help="override key=json")
    ap.add_argument("--job", help="resume an existing job id")
    a = ap.parse_args()
    presets = json.loads((ROOT / "config/presets.json").read_text())["presets"]
    s = dict(presets[a.preset]["settings"])
    if a.frames:
        s["frames"] = a.frames
    s.update(prompt=a.prompt, subject=a.subject, ref_subject="human", max_segments=a.segments)
    for kv in a.set:
        k, v = kv.split("=", 1)
        s[k] = json.loads(v)
    jid = a.job or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    jd = ROOT / "outputs/jobs" / jid
    jd.mkdir(parents=True, exist_ok=True)
    if not a.job:
        shutil.copyfile(a.video, jd / ("source" + Path(a.video).suffix))
        shutil.copyfile(a.ref, jd / ("reference" + Path(a.ref).suffix))
    s["source_name"] = "source" + Path(a.video).suffix
    s["ref_name"] = "reference" + Path(a.ref).suffix
    (jd / "settings.json").write_text(json.dumps(s, indent=2))
    c = ComfyClient(input_dir=ROOT / "temp/comfy_input", output_dir=ROOT / "temp/comfy_output")
    assert c.alive(), "ComfyUI not running on 127.0.0.1:8188 (./scripts/start.sh)"
    mon = MemMon(); mon.start()
    last = {"m": None}

    def emit(e):
        msg = e.get("message") or e.get("node")
        if msg != last["m"]:
            print(f"[{time.strftime('%H:%M:%S')}] {e['stage']}: {msg}", flush=True)
            last["m"] = msg
    t0 = time.time()
    job = Job(jd, s, c, emit)
    out = job.run()
    dt = time.time() - t0
    mon.stop = True
    st = job.state
    row = {"job": jid, "preset": a.preset, "unet": s.get("unet"), "width": st["width"], "height": st["height"],
           "frames_per_segment": s["frames"], "segments": len(st["plan"]), "steps": s.get("steps") or (6 if s.get("turbo", True) else 40),
           "turbo": s.get("turbo", True), "output_frames": st["output_info"]["frames"], "fps": st["fps"],
           "output_seconds": st["output_info"]["duration"], "total_seconds": round(dt, 1),
           "segment_seconds": st.get("segment_times"), "peak_system_used_gb": round(mon.peak_used / 1e9, 1),
           "peak_comfy_rss_gb": round(mon.peak_comfy / 1e9, 1), "peak_swap_gb": round(mon.peak_swap / 1e9, 1),
           "baseline_swap_gb": round(mon.base_swap / 1e9, 1), "output": str(out)}
    with open(ROOT / "logs/benchmarks.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row, indent=1))


if __name__ == "__main__":
    main()
