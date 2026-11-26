#!/usr/bin/env python3
"""Inspect the Mac, verify MPS inside the ComfyUI venv, and recommend a preset from *measured*
benchmarks (logs/benchmarks.jsonl) rather than theoretical memory requirements.
Writes config/hardware.json and updates config/presets.json["recommended"]."""
import json, platform, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_SECONDS_PER_OUTPUT_SECOND = 420  # default preset must cost <= 7 min of generation per second of video


def sh(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return ""


def main():
    hw = sh("system_profiler", "SPHardwareDataType")
    gpu = sh("system_profiler", "SPDisplaysDataType")
    info = {
        "chip": (re.search(r"Chip: (.+)", hw) or [None, "?"])[1].strip(),
        "cpu_cores": (re.search(r"Total Number of Cores: (.+)", hw) or [None, "?"])[1].strip(),
        "gpu_cores": int((re.search(r"Total Number of Cores: (\d+)", gpu) or [None, 0])[1]),
        "memory_gb": int(sh("sysctl", "-n", "hw.memsize").strip() or 0) // 2**30,
        "macos": sh("sw_vers", "-productVersion").strip(),
        "arch": platform.machine(),
        "disk_free_gb": round(shutil.disk_usage(Path.home()).free / 1e9, 1),
        "ffmpeg": shutil.which("ffmpeg"),
    }
    try:
        import torch
        info["torch"] = torch.__version__
        info["mps_available"] = torch.backends.mps.is_available()
        if info["mps_available"]:
            x = torch.randn(256, 256, device="mps", dtype=torch.float16)
            info["mps_matmul_ok"] = bool(torch.isfinite((x @ x).float()).all())
    except ImportError:
        info["torch"] = None
        info["mps_available"] = None
    mem = info["memory_gb"]
    # Static guidance (starting points only)
    info["suggested_quant"] = ("not recommended" if mem < 16 else "Q2_K/Q3_K_M (experimental)" if mem < 24 else
                               "Q3_K_M" if mem < 32 else "Q4_K_M" if mem < 48 else "Q5_K_M" if mem < 64 else "Q8_0")
    # Measured: pick the largest preset whose benchmark completed without heavy swapping
    bench = []
    bf = ROOT / "logs/benchmarks.jsonl"
    if bf.exists():
        bench = [json.loads(l) for l in bf.read_text().splitlines() if l.strip()]
    info["benchmarks"] = bench[-20:]
    presets = json.loads((ROOT / "config/presets.json").read_text())["presets"]
    info["preset_evidence"] = {}
    rec = "draft"
    for name in ("draft", "balanced", "high"):
        ps = presets[name]["settings"]
        rows = [b for b in bench if (b.get("width"), b.get("height"), b.get("frames_per_segment")) ==
                (ps["width"], ps["height"], ps["frames"])]
        good = [b for b in rows if b.get("baseline_swap_gb") is not None and b.get("peak_swap_gb") is not None
                and b["peak_swap_gb"] - b["baseline_swap_gb"] < 4]
        cost = [sum((b.get("segment_seconds") or {}).values()) / b["output_seconds"] for b in good if b.get("output_seconds")]
        spos = round(min(cost), 1) if cost else None  # generation seconds per output second
        info["preset_evidence"][name] = {"matching_runs": len(rows), "memory_safe_runs": len(good),
                                         "memory_safe": bool(good), "gen_seconds_per_output_second": spos,
                                         "segment_seconds": [list((b.get("segment_seconds") or {}).values()) for b in rows]}
        if not good:
            break  # a larger preset only counts if every smaller one is proven too
        if spos is not None and spos > MAX_SECONDS_PER_OUTPUT_SECOND:
            continue  # safe but too slow to be the default; still selectable
        rec = name
    info["recommended_preset"] = rec
    (ROOT / "config/hardware.json").write_text(json.dumps(info, indent=2))
    pp = ROOT / "config/presets.json"
    p = json.loads(pp.read_text())
    p["recommended"] = rec
    pp.write_text(json.dumps(p, indent=2))
    print(json.dumps({k: v for k, v in info.items() if k != "benchmarks"}, indent=2))


if __name__ == "__main__":
    sys.exit(main())
