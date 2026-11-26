#!/usr/bin/env python3
"""Regenerate workflows/ deliverables from the official template + workflow_builder."""
import copy, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import workflow_builder as wb

off = json.loads((ROOT / "workflows/official_original.json").read_text())
mac = copy.deepcopy(off)
GGUF = "SCAIL-2-Q5_K_M.gguf"
changes = []
for sg in mac["definitions"]["subgraphs"]:
    for n in sg["nodes"]:
        if n["type"] == "UNETLoader":
            n["type"] = "UnetLoaderGGUF"
            n["widgets_values"] = [GGUF]
            n["properties"] = {"Node name for S&R": "UnetLoaderGGUF", "cnr_id": "ComfyUI-GGUF",
                               "models": [{"name": GGUF, "url": "https://huggingface.co/realrebelai/SCAIL-2_GGUF/resolve/main/" + GGUF, "directory": "unet"}]}
            for i in n.get("inputs", []):
                if i["name"] == "unet_name":
                    i["type"] = "COMBO"
            for o in n.get("outputs", []):
                o["type"] = "MODEL"
            changes.append(f"{sg['name']}: node {n['id']} UNETLoader -> UnetLoaderGGUF({GGUF})")
        if n["type"] == "PrimitiveInt" and n.get("title") == "Int (Width)":
            n["widgets_values"][0] = 480; changes.append(f"{sg['name']}: width 896 -> 480 (9:16)")
        if n["type"] == "PrimitiveInt" and n.get("title") == "Int (Height)":
            n["widgets_values"][0] = 832; changes.append(f"{sg['name']}: height 512 -> 832 (9:16)")
    for i in sg.get("inputs", []):
        if i["name"] == "unet_name":
            i["type"] = "COMBO"
for n in mac["nodes"]:
    if n["type"] == "MarkdownNote" and n["widgets_values"][0].startswith("# SCAIL-2"):
        n["widgets_values"][0] = ("# Mac (Apple Silicon) variant\n\nChanges vs official: " + "; ".join(changes) +
                                  ".\nRequires city96/ComfyUI-GGUF and SCAIL-2-Q5_K_M.gguf in models/unet.\n\n---\n\n" + n["widgets_values"][0])
(ROOT / "workflows/scail2_replace_mac.json").write_text(json.dumps(mac, indent=1))

p = wb.GenParams(prompt="<PROMPT>", width=480, height=832, length=81)
args = dict(pose_file="<pose_chunk.mkv>", mask_file="<mask_chunk.mkv>", ref_file="<ref.png>", refmask_file="<refmask.png>")
(ROOT / "workflows/scail2_replace_api.json").write_text(json.dumps({
    "_doc": "API-format prompts produced by backend/workflow_builder.py. 'track' runs once per job (SAM3 -> SCAIL-2 colored masks), 'base' is segment 1, 'extend' is segment 2+. <...> are placeholders the backend fills.",
    "track": wb.track_prompt(video_file="<source_scaled.mkv>", ref_file="<ref.png>", video_object="<person to replace>", image_object="<reference subject>"),
    "base": wb.segment_prompt(p, **args),
    "extend": wb.segment_prompt(p, prev_file="<previous_5_frames.mkv>", **args)}, indent=1))
print("\n".join(changes))
