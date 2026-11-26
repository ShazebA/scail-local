#!/usr/bin/env python3
"""Resumable downloader for the SCAIL-2 Mac pipeline models.

Filenames/URLs come from the official Comfy-Org workflow metadata
(video_wan21_scail2_character_replacement.json), except the diffusion model,
which is swapped for a community GGUF quant (realrebelai/SCAIL-2_GGUF).

Usage:  python scripts/download_models.py [--comfy ~/Repos/ComfyUI] [--quant Q5_K_M] [--optional]
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, urllib.request
from pathlib import Path

HF = "https://huggingface.co"
REQUIRED = [
    # (subdir, filename, url)
    ("vae", "Wan2_1_VAE_bf16.safetensors", f"{HF}/Kijai/WanVideo_comfy/resolve/main/Wan2_1_VAE_bf16.safetensors"),
    ("text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", f"{HF}/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    ("clip_vision", "clip_vision_h.safetensors", f"{HF}/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files/clip_vision/clip_vision_h.safetensors"),
    ("loras", "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors", f"{HF}/Kijai/WanVideo_comfy/resolve/main/Lightx2v/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"),
    ("loras", "wan2.1_SCAIL_2_DPO_lora_bf16.safetensors", f"{HF}/Comfy-Org/SCAIL-2/resolve/main/loras/wan2.1_SCAIL_2_DPO_lora_bf16.safetensors"),
    ("checkpoints", "sam3.1_multiplex_fp16.safetensors", f"{HF}/Comfy-Org/sam3.1/resolve/main/checkpoints/sam3.1_multiplex_fp16.safetensors"),
]
OPTIONAL = [
    ("loras", "wan2.1_SCAIL_2_relight_lora_bf16.safetensors", f"{HF}/Comfy-Org/SCAIL-2/resolve/main/loras/wan2.1_SCAIL_2_relight_lora_bf16.safetensors"),
]


def gguf(quant):
    return ("unet", f"SCAIL-2-{quant}.gguf", f"{HF}/realrebelai/SCAIL-2_GGUF/resolve/main/SCAIL-2-{quant}.gguf")


def remote_meta(url):
    """Return (size, sha256-or-None) from HF headers (LFS files expose X-Linked-Etag = sha256)."""
    opener = urllib.request.build_opener(NoRedirect)
    for _ in range(5):  # follow repo-rename redirects (relative Location), stop at the CDN hop
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "scail-local"})
        try:
            h = opener.open(req).headers
        except urllib.error.HTTPError as e:
            h = e.headers
        loc = h.get("Location", "")
        if h.get("X-Linked-Size") or not loc.startswith("/"):
            break
        url = HF + loc
    size = h.get("X-Linked-Size") or h.get("Content-Length")
    etag = (h.get("X-Linked-Etag") or "").strip('"')
    return int(size) if size else None, (etag if len(etag) == 64 else None)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def sha256(path, chunk=16 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def fetch(models_dir, sub, name, url, verify):
    dest = Path(models_dir) / sub / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    size, digest = remote_meta(url)
    if dest.exists() and size and dest.stat().st_size == size:
        status = "present"
    else:
        part = dest.with_suffix(dest.suffix + ".part")
        print(f"[get] {sub}/{name} ({(size or 0)/1e9:.2f} GB)", flush=True)
        # curl -C - resumes partial downloads
        subprocess.run(["curl", "-L", "--fail", "--retry", "5", "-C", "-", "-o", str(part), url], check=True)
        part.rename(dest)
        status = "downloaded"
    ok = True
    if size and dest.stat().st_size != size:
        ok = False
    if verify and digest:
        ok = ok and sha256(dest) == digest
    print(f"[{status}] {sub}/{name}  size_ok={dest.stat().st_size == size}  sha256={'ok' if (verify and digest and ok) else ('skipped' if not verify else 'FAIL' if digest else 'n/a')}", flush=True)
    return {"file": f"{sub}/{name}", "bytes": dest.stat().st_size, "sha256": digest, "ok": ok}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--comfy", default=os.path.expanduser("~/Repos/ComfyUI"))
    ap.add_argument("--quant", default="Q5_K_M")
    ap.add_argument("--optional", action="store_true", help="also fetch relight LoRA")
    ap.add_argument("--verify", action="store_true", help="sha256-verify against HF LFS etag")
    ap.add_argument("--only", default="", help="substring filter on filenames (parallel downloads)")
    ap.add_argument("--no-lock", action="store_true")
    a = ap.parse_args()
    models = Path(a.comfy) / "models"
    todo = REQUIRED + [gguf(a.quant)] + (OPTIONAL if a.optional else [])
    if a.only:
        todo = [t for t in todo if a.only in t[1]]
    need = 0
    for sub, name, url in todo:
        size, _ = remote_meta(url)
        p = models / sub / name
        have = p.stat().st_size if p.exists() else 0
        need += max(0, (size or 0) - have)
    free = shutil.disk_usage(models).free
    print(f"Need {need/1e9:.1f} GB, free {free/1e9:.1f} GB")
    if need > free - 20e9:
        sys.exit("Not enough free disk (keeping 20 GB headroom).")
    results = [fetch(models, *t, a.verify) for t in todo]
    if a.no_lock:
        return
    out = Path(__file__).resolve().parent.parent / "config" / "models.lock.json"
    out.write_text(json.dumps({"quant": a.quant, "files": results}, indent=2))
    if not all(r["ok"] for r in results):
        sys.exit("Some files failed verification.")
    print("All models ready.")


if __name__ == "__main__":
    main()
