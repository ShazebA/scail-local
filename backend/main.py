"""FastAPI backend for the local SCAIL-2 character replacement app.
Binds to 127.0.0.1 only. ComfyUI is the (only) inference engine."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import psutil
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from comfy_client import ComfyClient
from job_manager import JobManager

ROOT = Path(__file__).resolve().parents[1]
COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188")
client = ComfyClient(COMFY_URL, input_dir=ROOT / "temp/comfy_input", output_dir=ROOT / "temp/comfy_output")
jobs = JobManager(ROOT, client)
app = FastAPI(title="SCAIL-2 Local")

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
SERVABLE = {"source", "reference", "ref.png", "refmask.png", "mask_preview.mp4", "output.mp4",
            "output_silent.mp4", "output_raw.mp4", "comparison.mp4"}


def presets():
    return json.loads((ROOT / "config/presets.json").read_text())


@app.get("/api/health")
def health():
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    hw = ROOT / "config/hardware.json"
    return {"comfy": client.alive(), "comfy_url": COMFY_URL,
            "memory": {"total_gb": round(vm.total / 1e9, 1), "used_gb": round((vm.total - vm.available) / 1e9, 1),
                       "percent": vm.percent, "swap_used_gb": round(sw.used / 1e9, 1)},
            "hardware": json.loads(hw.read_text()) if hw.exists() else None,
            "current_job": jobs.current, "queued": list(jobs.q.queue)}


@app.get("/api/presets")
def get_presets():
    return presets()


@app.get("/api/jobs")
def list_jobs():
    return jobs.list()


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404)
    return j


def _save_upload(up: UploadFile, dst_dir: Path, stem: str, allowed: set[str]) -> str:
    ext = Path(up.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(400, f"Unsupported file type {ext}; allowed: {sorted(allowed)}")
    name = stem + ext
    with open(dst_dir / name, "wb") as f:
        shutil.copyfileobj(up.file, f, 16 << 20)
    return name


def _merge_settings(preset: str, overrides: dict) -> dict:
    p = presets()["presets"].get(preset)
    if not p:
        raise HTTPException(400, f"unknown preset {preset}")
    s = dict(p["settings"])
    s.update({k: v for k, v in overrides.items() if v is not None and v != ""})
    s["preset"] = preset
    if not s.get("prompt"):
        raise HTTPException(400, "prompt is required")
    return s


@app.post("/api/jobs")
async def create_job(video: UploadFile = File(...), reference: UploadFile = File(...),
                     settings: str = Form("{}"), preset: str = Form("draft"), mode: str = Form("mask")):
    """mode=mask -> stop after SAM3 tracking (mask preview); mode=full -> run everything."""
    s = _merge_settings(preset, json.loads(settings))
    for up, allowed in ((video, VIDEO_EXT), (reference, IMAGE_EXT)):
        if Path(up.filename or "").suffix.lower() not in allowed:
            raise HTTPException(400, f"Unsupported file type {Path(up.filename or '').suffix}; allowed: {sorted(allowed)}")
    if mode not in ("mask", "full"):
        raise HTTPException(400, "mode must be 'mask' or 'full'")
    jid = jobs.create(s, mode)
    jd = jobs.jobs_dir / jid
    s["source_name"] = _save_upload(video, jd, "source", VIDEO_EXT)
    s["ref_name"] = _save_upload(reference, jd, "reference", IMAGE_EXT)
    jobs.enqueue(jid, mode=mode, settings=s)
    return {"id": jid}


@app.post("/api/jobs/{jid}/generate")
async def generate(jid: str, body: dict | None = None):
    """Continue a job (after mask preview, a cancel, a failure or a restart). Optional new
    settings; changes that affect tracking re-run SAM3, others reuse the cached mask, and
    unchanged generation settings reuse completed segments."""
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404)
    if j["status"] in ("queued", "preparing", "tracking", "generating", "decoding", "postprocessing"):
        raise HTTPException(409, "job is already running")
    s = dict(j["settings"])
    body = body or {}
    if body.get("preset") and body["preset"] != s.get("preset"):
        keep = {k: s[k] for k in ("prompt", "negative_prompt", "subject", "ref_subject", "source_name", "ref_name") if k in s}
        s = _merge_settings(body["preset"], keep)
    s.update({k: v for k, v in (body.get("settings") or {}).items()})
    mode = body.get("mode", "full")
    jobs.enqueue(jid, mode=mode, settings=s)
    return {"id": jid}


@app.post("/api/jobs/{jid}/regenerate")
async def regenerate(jid: str, body: dict | None = None):
    """New job reusing this job's inputs (new seed / settings)."""
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404)
    s = dict(j["settings"])
    s.update((body or {}).get("settings") or {})
    nid = jobs.create(s, "full", parent=jid)
    src, dst = jobs.jobs_dir / jid, jobs.jobs_dir / nid
    for f in (s["source_name"], s["ref_name"]):
        shutil.copyfile(src / f, dst / f)
    # reuse the parent's prepared video + SAM3 masks (keys are re-validated by the pipeline)
    for f in ("src.mkv", "audio.m4a", "ref.png", "refmask.png", "mask.mkv", "mask_preview.mp4"):
        if (src / f).exists():
            shutil.copyfile(src / f, dst / f)
    for d in ("track", "track_dilated"):
        if (src / d).exists():
            shutil.copytree(src / d, dst / d)
    if (src / "state.json").exists():
        st = json.loads((src / "state.json").read_text())
        keep = {k: st[k] for k in ("prep_key", "width", "height", "fps", "total_frames", "source_info", "has_audio",
                                   "ref_alpha", "track_key", "mask_coverage", "mask_frames", "mask_empty_frames", "scene_cuts") if k in st}
        (dst / "state.json").write_text(json.dumps(keep, indent=2))
    jobs.enqueue(nid, mode="full", settings=s)
    return {"id": nid}


@app.post("/api/jobs/{jid}/cancel")
def cancel(jid: str):
    if not jobs.cancel(jid):
        raise HTTPException(404)
    return {"ok": True}


@app.get("/api/jobs/{jid}/file/{name}")
def job_file(jid: str, name: str, download: bool = False):
    jd = (jobs.jobs_dir / jid).resolve()
    if name in ("source", "reference"):
        j = jobs.get(jid)
        if not j:
            raise HTTPException(404)
        name = j["settings"].get("source_name" if name == "source" else "ref_name", "")
    elif name not in SERVABLE:
        raise HTTPException(404)
    p = (jd / name).resolve()
    if jd not in p.parents or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, filename=f"scail_{jid}_{name}" if download else None,
                        content_disposition_type="attachment" if download else "inline")


dist = ROOT / "frontend" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
else:
    @app.get("/")
    def no_ui():
        return JSONResponse({"error": "frontend not built: cd frontend && npm install && npm run build"})
