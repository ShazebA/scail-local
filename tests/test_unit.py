"""Fast tests (no inference). Run: ~/Repos/ComfyUI/.venv/bin/python -m pytest tests -q"""
import json
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import video_processor as vp  # noqa: E402
import workflow_builder as wb  # noqa: E402


def test_segment_plan_matches_official_offsets():
    # official note: pose offset = 76 x (index - 1) for 81/5
    plan = vp.segment_plan(169, 81, 5)
    assert [p["start"] for p in plan] == [0, 76, 152]
    assert [p["keep_from"] for p in plan] == [0, 5, 5]
    kept = 81 + sum(81 - 5 for _ in plan[1:])
    assert kept >= 169
    assert [p["keep_count"] for p in plan] == [81, 76, 169 - 157]
    assert vp.segment_plan(81, 81, 5) == [{"index": 1, "start": 0, "end": 81, "length": 81, "keep_from": 0,
                                           "base": True, "shot": 0, "keep_count": 81}]
    assert len(vp.segment_plan(82, 81, 5)) == 2


def test_segment_plan_restarts_at_scene_cuts():
    plan = vp.segment_plan(200, 33, 5, cuts=[50, 120])
    bases = [p for p in plan if p["base"]]
    assert [p["start"] for p in bases] == [0, 50, 120]
    # every source frame is produced exactly once
    covered = []
    for p in plan:
        s0 = p["start"] + p["keep_from"]
        covered += list(range(s0, s0 + p["keep_count"]))
    assert covered == list(range(200))


def test_constraints():
    assert wb.snap32(720) == 704 and wb.snap32(1280) == 1280 and wb.snap32(480) == 480
    assert all((wb.snap_frames(n) - 1) % 4 == 0 for n in range(1, 200))
    presets = json.loads((ROOT / "config/presets.json").read_text())["presets"]
    for name, p in presets.items():
        s = p["settings"]
        assert s["width"] % 32 == 0 and s["height"] % 32 == 0, name
        assert (s["frames"] - 1) % 4 == 0, name
        assert s["height"] > s["width"], f"{name} must be vertical 9:16-ish"


def test_fit_dims_keeps_orientation():
    assert vp.fit_dims(1920, 1080, 480, 832) == (832, 480)
    assert vp.fit_dims(1080, 1920, 480, 832) == (480, 832)


def test_builder_switch_resolution():
    p = wb.GenParams(prompt="x")
    assert p.resolved() == (6, 1.0)
    p.turbo = False
    assert p.resolved() == (40, 5.0)
    g = wb.segment_prompt(p, pose_file="a.mkv", mask_file="b.mkv", ref_file="r.png", refmask_file="m.png")
    assert not any(n["inputs"].get("lora_name", "").startswith("lightx2v") for n in g.values())
    p.turbo = True
    g = wb.segment_prompt(p, pose_file="a.mkv", mask_file="b.mkv", ref_file="r.png", refmask_file="m.png", prev_file="p.mkv")
    classes = [n["class_type"] for n in g.values()]
    assert "ColorTransfer" in classes and classes.count("LoraLoaderModelOnly") == 2
    sc = next(n for n in g.values() if n["class_type"] == "WanSCAILToVideo")["inputs"]
    assert sc["replacement_mode"] is True and sc["previous_frame_count"] == 5 and "previous_frames" in sc


def _comfy_object_info():
    try:
        return json.load(urllib.request.urlopen("http://127.0.0.1:8188/object_info", timeout=10))
    except Exception:
        return None


@pytest.mark.skipif(_comfy_object_info() is None, reason="ComfyUI not running")
def test_prompts_use_valid_nodes_and_inputs():
    info = _comfy_object_info()
    p = wb.GenParams(prompt="x", relight_lora_strength=0.5, tiled_vae=True)
    graphs = [wb.track_prompt(video_file="v.mkv", ref_file="r.png"),
              wb.track_prompt(video_file="v.mkv", ref_file="r.png", ref_alpha_mask=True),
              wb.segment_prompt(p, pose_file="a", mask_file="b", ref_file="c", refmask_file="d", prev_file="e")]
    for g in graphs:
        for nid, n in g.items():
            assert n["class_type"] in info, n["class_type"]
            spec = info[n["class_type"]]["input"]
            allowed = set(spec.get("required", {})) | set(spec.get("optional", {}))
            for k in n["inputs"]:
                assert k.split(".")[0] in allowed, f"{n['class_type']}.{k}"
            for k in spec.get("required", {}):
                assert k in n["inputs"] or any(x.startswith(k + ".") for x in n["inputs"]), f"{n['class_type']} missing {k}"
            for v in n["inputs"].values():
                if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                    assert v[0] in g, f"dangling link {v}"
