"""FFmpeg helpers: probing, normalisation, lossless segment chunks, stitching, audio mux,
optional compositing / post-processing."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
LOSSLESS = ["-c:v", "ffv1", "-level", "3", "-pix_fmt", "bgr0"]  # exact RGB, PyAV-decodable


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(map(str, cmd))}\n{r.stderr[-2000:]}")
    return r.stdout


def probe(path) -> dict:
    d = json.loads(run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]))
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    num, den = v.get("avg_frame_rate", v.get("r_frame_rate", "0/1")).split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    rot = int(v.get("tags", {}).get("rotate", rot))
    w, h = int(v["width"]), int(v["height"])
    if abs(rot) in (90, 270):
        w, h = h, w  # display orientation (ffmpeg autorotates on decode)
    dur = float(d["format"].get("duration") or v.get("duration") or 0)
    nb = int(v.get("nb_frames") or 0) or int(round(dur * fps))
    return {"width": w, "height": h, "fps": fps, "duration": dur, "frames": nb, "rotation": rot,
            "has_audio": a is not None, "audio_codec": a and a.get("codec_name"),
            "video_codec": v.get("codec_name")}


def fit_dims(src_w, src_h, target_w, target_h):
    """Keep target if aspect matches orientation; otherwise swap so we never crop away
    most of the frame (e.g. landscape source with a vertical preset)."""
    if (src_w > src_h) != (target_w > target_h) and src_w != src_h:
        return target_h, target_w
    return target_w, target_h


def normalize(src, dst, width, height, fps=None, fit="crop", start=0.0, duration=None):
    """Autorotated, scaled to WxH (center-crop 'crop' or letterbox 'pad'), constant fps,
    lossless FFV1. This is the frame-exact timeline all later stages index into."""
    if fit == "pad":
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=area,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
    else:
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=area,"
              f"crop={width}:{height}")
    if fps:
        vf = f"fps={fps}," + vf
    cmd = [FFMPEG, "-y", "-v", "error"]
    if start:
        cmd += ["-ss", f"{start}"]
    cmd += ["-i", src]
    if duration:
        cmd += ["-t", f"{duration}"]
    cmd += ["-an", "-vf", vf + ",setsar=1", *LOSSLESS, dst]
    run(cmd)
    return probe(dst)


def extract_audio(src, dst, start=0.0, duration=None):
    if not probe(src)["has_audio"]:
        return None
    cmd = [FFMPEG, "-y", "-v", "error"]
    if start:
        cmd += ["-ss", f"{start}"]
    cmd += ["-i", src]
    if duration:
        cmd += ["-t", f"{duration}"]
    cmd += ["-vn", "-c:a", "aac", "-b:a", "192k", dst]
    run(cmd)
    return dst


def detect_scenes(path, fps, threshold=0.35, min_gap_frames=8):
    """Hard cuts via FFmpeg's scene score. Returns sorted frame indices where a new shot starts."""
    r = subprocess.run([FFMPEG, "-v", "info", "-i", str(path), "-vf",
                        f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
                       capture_output=True, text=True)
    cuts = []
    for line in r.stderr.splitlines():
        if "showinfo" in line and "pts_time:" in line:
            t = float(line.split("pts_time:")[1].split()[0])
            f = int(round(t * fps))
            if f >= min_gap_frames and (not cuts or f - cuts[-1] >= min_gap_frames):
                cuts.append(f)
    return cuts


def segment_plan(total_frames, length=81, overlap=5, cuts=()):
    """Official Base/Extend arithmetic, per shot: segment j of a shot starts at
    shot_start + (length-overlap)*j. The first segment of every shot is a Base (no anchor frames,
    so nothing is carried across a hard cut); later ones are Extends that drop `overlap` frames.
    keep_count trims the padded tail of each shot's last segment so audio stays in sync."""
    step = length - overlap
    bounds = [0] + [c for c in sorted(set(cuts)) if 0 < c < total_frames] + [total_frames]
    plan, k = [], 0
    for shot, (a, b) in enumerate(zip(bounds[:-1], bounds[1:])):
        n = b - a
        count = 1 if n <= length else 1 + math.ceil((n - length) / step)
        for j in range(count):
            k += 1
            start = a + step * j
            keep_from = 0 if j == 0 else overlap
            plan.append({"index": k, "start": start, "end": b, "length": length, "keep_from": keep_from,
                         "base": j == 0, "shot": shot,
                         "keep_count": min(length - keep_from, b - (start + keep_from))})
    return plan


def slice_frames(src_lossless, dst, start, length, fps, end=None):
    """Frame-exact slice [start, min(start+length, end)) from a lossless file, padded by cloning
    the last frame so the chunk is always `length` (a 4n+1 count) frames. `end` = shot end, so a
    chunk never contains frames from the next shot."""
    stop = start + length if end is None else min(start + length, end)
    vf = (f"trim=start_frame={start}:end_frame={stop},setpts=PTS-STARTPTS,"
          f"tpad=stop_mode=clone:stop={length}")
    run([FFMPEG, "-y", "-v", "error", "-i", src_lossless, "-vf", vf, "-frames:v", str(length),
         "-r", f"{fps}", *LOSSLESS, dst])
    return dst


def frames_to_lossless(frames: list[Path], dst, fps):
    lst = Path(dst).with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(f).resolve()}'\nduration {1/fps:.6f}\n" for f in frames))
    run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-r", f"{fps}",
         "-frames:v", str(len(frames)), *LOSSLESS, dst])
    lst.unlink(missing_ok=True)
    return dst


def dilate_masks(frame_paths, out_dir, pixels: int, replace_mode=True):
    """Grow the coloured identity regions by `pixels` (max-filter). Background is white in
    replacement mode, black in animation mode. Returns new list of paths."""
    if pixels <= 0:
        return frame_paths
    from scipy import ndimage
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    res = []
    bg = 255 if replace_mode else 0
    for p in frame_paths:
        a = np.array(Image.open(p).convert("RGB"))
        fg = np.any(a != bg, axis=-1)
        grown = ndimage.binary_dilation(fg, iterations=pixels)
        # nearest-colour fill for newly grown pixels
        idx = ndimage.distance_transform_edt(~fg, return_distances=False, return_indices=True)
        filled = a[idx[0], idx[1]]
        outa = np.where(grown[..., None], filled, bg).astype(np.uint8)
        q = out_dir / Path(p).name
        Image.fromarray(outa).save(q)
        res.append(q)
    return res


def mask_overlay_preview(source_lossless, mask_frames, dst, fps, replace_mode=True):
    """H.264 preview: source with the tracked subject tinted, for the user to check selection."""
    tmp = Path(dst).with_suffix(".mask.mkv")
    frames_to_lossless(mask_frames, tmp, fps)
    key = "white" if replace_mode else "black"
    run([FFMPEG, "-y", "-v", "error", "-i", source_lossless, "-i", tmp, "-filter_complex",
         f"[1:v]colorkey={key}:0.1:0.0,format=rgba,colorchannelmixer=aa=0.55[m];[0:v][m]overlay=shortest=1,format=yuv420p",
         "-c:v", "libx264", "-crf", "20", "-movflags", "+faststart", dst])
    tmp.unlink(missing_ok=True)
    return dst


def stitch(frame_paths, dst, fps, audio=None, total_frames=None, crf=17, preset="medium"):
    """Assemble PNG frames into social-ready H.264/AAC MP4 (yuv420p, faststart)."""
    frames = list(frame_paths)[: total_frames or None]
    lst = Path(dst).with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(f).resolve()}'\nduration {1/fps:.6f}\n" for f in frames))
    cmd = [FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst]
    if audio:
        cmd += ["-i", audio]
    cmd += ["-r", f"{fps}", "-frames:v", str(len(frames)), "-c:v", "libx264", "-preset", preset,
            "-crf", str(crf), "-pix_fmt", "yuv420p", "-profile:v", "high", "-movflags", "+faststart"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    cmd += [dst]
    run(cmd)
    lst.unlink(missing_ok=True)
    return dst


def composite_background(gen_frames, src_lossless, mask_frames, out_dir, feather=6, grow=12,
                         replace_mode=True, temporal=1, gen_mask_frames=None):
    """Optional Stage F. Keep generated pixels inside a *grown* union of (source subject mask)
    and everything that differs strongly from the source near the subject; restore original
    background elsewhere. Growing the mask avoids clipping a character whose proportions
    differ from the source person. Feathered + temporally smoothed alpha."""
    from scipy import ndimage
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src_dir = out_dir / "_src"
    src_dir.mkdir(exist_ok=True)
    run([FFMPEG, "-y", "-v", "error", "-i", src_lossless, src_dir / "%06d.png"])
    srcs = sorted(src_dir.glob("*.png"))
    bg = 255 if replace_mode else 0
    gens, srcs_a, alphas = [], [], []
    for i, g in enumerate(gen_frames):
        ga = np.array(Image.open(g).convert("RGB")).astype(np.float32)
        sa = np.array(Image.open(srcs[min(i, len(srcs) - 1)]).convert("RGB").resize(ga.shape[1::-1])).astype(np.float32)
        m = np.array(Image.open(mask_frames[min(i, len(mask_frames) - 1)]).convert("RGB").resize(ga.shape[1::-1], Image.NEAREST))
        src_fg = ndimage.binary_dilation(np.any(m != bg, axis=-1), iterations=grow)
        if gen_mask_frames:
            # Preferred: SAM3 mask of the *generated* character, so a character with
            # different proportions is never clipped.
            gm = np.array(Image.open(gen_mask_frames[min(i, len(gen_mask_frames) - 1)]).convert("RGB").resize(ga.shape[1::-1], Image.NEAREST))
            gen_fg = ndimage.binary_dilation(np.any(gm != bg, axis=-1), iterations=grow)
            gens.append(ga); srcs_a.append(sa); alphas.append((src_fg | gen_fg).astype(np.float32))
            continue
        # The replacement character may be bigger/wider than the source person: also keep
        # every region that changed noticeably and is connected to the subject. Threshold is
        # adaptive to the global drift of the regenerated background.
        diff = np.abs(ga - sa).mean(-1)
        far = ~ndimage.binary_dilation(src_fg, iterations=grow * 3)
        base = np.median(diff[far]) if far.any() else 0.0
        changed = ndimage.binary_opening(diff > base + 28, iterations=2)
        changed = ndimage.binary_closing(changed, iterations=3)
        lab, _ = ndimage.label(changed | src_fg)
        keep = np.isin(lab, np.unique(lab[src_fg])) & (lab > 0)
        keep = ndimage.binary_fill_holes(ndimage.binary_dilation(keep, iterations=max(2, grow // 3)))
        gens.append(ga); srcs_a.append(sa); alphas.append(keep.astype(np.float32))
    res = []
    for i, ga in enumerate(gens):
        lo, hi = max(0, i - temporal), min(len(alphas), i + temporal + 1)
        a = np.max(np.stack(alphas[lo:hi]), axis=0)  # temporal max = no popping at edges
        a = ndimage.gaussian_filter(a, feather)[..., None]
        sa = srcs_a[i]
        o = ga * a + sa * (1 - a)
        q = out_dir / f"{i:06d}.png"
        Image.fromarray(o.clip(0, 255).astype(np.uint8)).save(q)
        res.append(q)
    shutil.rmtree(src_dir, ignore_errors=True)
    return res


def postprocess(src, dst, *, interpolate_fps=None, deflicker=False, upscale=None,
                stabilize=False, color=None, audio_restore=False):
    """Optional Stage G using FFmpeg-native filters (no extra ML deps):
    minterpolate (motion-compensated interpolation), deflicker, lanczos upscale,
    vidstab-free deshake, eq colour tweaks, afftdn audio denoise."""
    vf = []
    if stabilize:
        vf.append("deshake")
    if deflicker:
        vf.append("deflicker=size=5:mode=pm")
    if color:
        vf.append(f"eq=contrast={color.get('contrast',1)}:saturation={color.get('saturation',1)}:"
                  f"brightness={color.get('brightness',0)}:gamma={color.get('gamma',1)}")
    if interpolate_fps:
        vf.append(f"minterpolate=fps={interpolate_fps}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
    if upscale:
        vf.append(f"scale=iw*{upscale}:ih*{upscale}:flags=lanczos")
    cmd = [FFMPEG, "-y", "-v", "error", "-i", src]
    if vf:
        cmd += ["-vf", ",".join(vf + ["format=yuv420p"])]
    cmd += ["-c:v", "libx264", "-crf", "17", "-preset", "medium", "-movflags", "+faststart"]
    cmd += (["-af", "afftdn", "-c:a", "aac", "-b:a", "192k"] if audio_restore else ["-c:a", "copy"])
    cmd += [dst]
    run(cmd)
    return dst
