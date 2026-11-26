"""End-to-end SCAIL-2 replacement job: prepare -> track -> segments (Base/Extend, resumable)
-> stitch + audio -> optional composite / post-processing.

Every stage writes into the job directory, so an interrupted job resumes from the last
completed segment (segments/segNNN/.done markers)."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

import video_processor as vp
import workflow_builder as wb
from comfy_client import ComfyClient, Cancelled


class Job:
    def __init__(self, job_dir: Path, settings: dict, client: ComfyClient,
                 emit: Callable[[dict], None] = lambda e: None, cancelled: Callable[[], bool] = lambda: False):
        self.dir = Path(job_dir)
        self.s = settings
        self.c = client
        self.emit = emit
        self.cancelled = cancelled
        self.id = self.dir.name
        self.state_path = self.dir / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}

    # ------------------------------------------------------------------ utils
    def save_state(self, **kw):
        self.state.update(kw)
        self.state_path.write_text(json.dumps(self.state, indent=2))

    def status(self, stage, **kw):
        self.emit({"stage": stage, **kw})

    def check_cancel(self):
        if self.cancelled():
            raise Cancelled("cancelled")

    def _gen_params(self) -> wb.GenParams:
        s = self.s
        m = wb.Models(unet=s.get("unet", wb.Models.unet))
        return wb.GenParams(
            prompt=s["prompt"], negative_prompt=s.get("negative_prompt", ""),
            width=self.state["width"], height=self.state["height"], length=s["frames"],
            previous_frame_count=s.get("overlap", 5), replace_mode=s.get("replace_mode", True),
            seed=int(s.get("seed", 1)), turbo=s.get("turbo", True), steps=s.get("steps"),
            cfg=s.get("cfg"), shift=s.get("shift", 5.0), pose_strength=s.get("pose_strength", 1.0),
            pose_start=s.get("pose_start", 0.0), pose_end=s.get("pose_end", 1.0),
            distill_lora_strength=s.get("distill_lora_strength", 0.8),
            dpo_lora_strength=s.get("dpo_lora_strength", 1.0),
            relight_lora_strength=s.get("relight_lora_strength", 0.0),
            color_match=s.get("color_match", True), tiled_vae=s.get("tiled_vae", False), models=m)

    # --------------------------------------------------------------- stages
    def prepare(self):
        s = self.s
        src = self.dir / self.state.get("source_name", s["source_name"])
        info = vp.probe(src)
        W, H = wb.snap32(s["width"]), wb.snap32(s["height"])
        if s.get("aspect", "9:16") == "source":
            W, H = vp.fit_dims(info["width"], info["height"], W, H)
        fps = s.get("fps") or min(info["fps"] or 24, s.get("max_fps", 30))
        duration = s.get("duration")
        if s.get("max_segments"):  # only prepare/track what will be generated
            need = s["frames"] + (s["frames"] - s.get("overlap", 5)) * (s["max_segments"] - 1)
            duration = min(duration or 1e9, need / fps)
        key = json.dumps([W, H, fps, s.get("fit", "crop"), s.get("start", 0), duration])
        if self.state.get("prep_key") != key or not (self.dir / "src.mkv").exists():
            self.status("preparing", message="Normalising video (orientation, scale, fps)")
            ninfo = vp.normalize(src, self.dir / "src.mkv", W, H, fps=fps, fit=s.get("fit", "crop"),
                                 start=s.get("start", 0), duration=duration)
            audio = vp.extract_audio(src, self.dir / "audio.m4a", s.get("start", 0), duration)
            cuts = vp.detect_scenes(self.dir / "src.mkv", fps, s.get("scene_threshold", 0.35))
            self.save_state(prep_key=key, width=W, height=H, fps=fps, total_frames=ninfo["frames"],
                            source_info=info, has_audio=bool(audio), track_key=None, scene_cuts=cuts)
        self._prepare_reference()

    def _prepare_reference(self):
        ref_src = self.dir / self.state.get("ref_name", self.s["ref_name"])
        im = Image.open(ref_src)
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        if has_alpha:
            im = im.convert("RGBA")
            alpha = np.array(im)[..., 3]
            has_alpha = alpha.min() < 250  # really transparent somewhere
        if has_alpha:
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            bg.alpha_composite(im)
            rgb = bg.convert("RGB")
            # keep alpha in a PNG so LoadImage yields MASK (=1-alpha); builder inverts it
            out = Image.merge("RGBA", (*rgb.split(), im.split()[3]))
        else:
            out = im.convert("RGB")
        out.save(self.dir / "ref.png")
        self.save_state(ref_alpha=bool(has_alpha and self.s.get("use_ref_alpha", True)))

    def track(self):
        s = self.s
        tk = hashlib.sha1(json.dumps([self.state["prep_key"], s.get("subject", "human"),
                                      s.get("ref_subject", "human"), s.get("threshold", 0.5),
                                      s.get("max_objects", 1), s.get("object_indices", ""),
                                      s.get("sort_by", "left_to_right"), s.get("replace_mode", True),
                                      self.state.get("ref_alpha"), s.get("detect_interval", 1),
                                      s.get("mask_dilate", 0)]).encode()).hexdigest()[:12]
        tdir = self.dir / "track"
        if self.state.get("track_key") == tk and (self.dir / "mask.mkv").exists():
            return
        self.status("tracking", message="SAM3 tracking subject")
        self.check_cancel()
        vin = self.c.put_input(self.dir / "src.mkv", f"{self.id}_src.mkv")
        rin = self.c.put_input(self.dir / "ref.png", f"{self.id}_ref.png")
        prefix = f"jobs/{self.id}/track_{tk}"
        p = wb.track_prompt(video_file=vin, ref_file=rin, video_object=s.get("subject", "human"),
                            image_object=s.get("ref_subject", "human"), threshold=s.get("threshold", 0.5),
                            max_objects=s.get("max_objects", 1), detect_interval=s.get("detect_interval", 1),
                            object_indices=s.get("object_indices", ""), sort_by=s.get("sort_by", "left_to_right"),
                            replace_mode=s.get("replace_mode", True), ref_alpha_mask=self.state.get("ref_alpha", False),
                            out_prefix=prefix)
        h = self.c.run(p, on_event=lambda e: self.status("tracking", node=e.get("class")), cancel_flag=self.cancelled)
        files = self.c.output_images(h)
        masks = sorted(f for f in files if f.name.startswith("mask_"))
        refm = [f for f in files if f.name.startswith("refmask_")]
        if not masks or not refm:
            raise RuntimeError("SAM3 produced no masks")
        shutil.rmtree(tdir, ignore_errors=True)
        tdir.mkdir(parents=True)
        moved = []
        for i, f in enumerate(masks):
            q = tdir / f"{i:06d}.png"
            shutil.move(f, q)
            moved.append(q)
        shutil.move(refm[0], self.dir / "refmask.png")
        # how much of the frame did we actually track? (empty mask => wrong subject text)
        cover = [float(np.any(np.array(Image.open(q).convert("RGB")) != (255 if s.get("replace_mode", True) else 0), axis=-1).mean()) for q in moved[:: max(1, len(moved) // 20)]]
        if s.get("mask_dilate", 0):
            moved = vp.dilate_masks(moved, self.dir / "track_dilated", s["mask_dilate"], s.get("replace_mode", True))
        vp.frames_to_lossless(moved, self.dir / "mask.mkv", self.state["fps"])
        vp.mask_overlay_preview(self.dir / "src.mkv", moved, self.dir / "mask_preview.mp4", self.state["fps"],
                                s.get("replace_mode", True))
        self.save_state(track_key=tk, mask_coverage=cover, mask_frames=len(moved),
                        mask_empty_frames=int(sum(c == 0 for c in cover)))
        if cover and all(c == 0 for c in cover):
            self.save_state(track_key=None)
            raise RuntimeError(f"SAM3 found no subject matching '{s.get('subject', 'human')}' in the video. "
                               "Try a simpler description (e.g. 'person') or lower the detect threshold.")
        # A new mask invalidates generated segments
        shutil.rmtree(self.dir / "segments", ignore_errors=True)
        try:  # SAM3 isn't needed again; give its unified memory back before the 14B model loads
            self.c.free(unload=True)
        except Exception:
            pass

    def segments(self):
        p = self._gen_params()
        cuts = self.state.get("scene_cuts", []) if self.s.get("split_shots", True) else []
        gen_key = hashlib.sha1(json.dumps([p.to_dict(), self.state["track_key"], cuts, self.s.get("max_segments")],
                                          sort_keys=True, default=str).encode()).hexdigest()[:12]
        sdir = self.dir / "segments"
        if self.state.get("gen_key") != gen_key:
            shutil.rmtree(sdir, ignore_errors=True)
        sdir.mkdir(exist_ok=True)
        self.save_state(gen_key=gen_key)
        total = self.state["total_frames"]
        if self.s.get("max_segments"):
            total = min(total, p.length + (p.length - p.previous_frame_count) * (self.s["max_segments"] - 1))
        plan = vp.segment_plan(total, p.length, p.previous_frame_count, cuts=cuts)
        self.save_state(plan=plan, output_frames=total)
        fps = self.state["fps"]
        rin = self.c.put_input(self.dir / "ref.png", f"{self.id}_ref.png")
        rmin = self.c.put_input(self.dir / "refmask.png", f"{self.id}_refmask.png")
        seg_times = self.state.get("segment_times", {})
        for seg in plan:
            k = seg["index"]
            d = sdir / f"seg{k:03d}"
            if (d / ".done").exists():
                continue
            self.check_cancel()
            self.status("generating", segment=k, segments=len(plan), message=f"Segment {k}/{len(plan)}: preparing chunk")
            tmp = self.dir / "tmp"
            tmp.mkdir(exist_ok=True)
            pose = vp.slice_frames(self.dir / "src.mkv", tmp / "pose.mkv", seg["start"], p.length, fps, seg.get("end"))
            mask = vp.slice_frames(self.dir / "mask.mkv", tmp / "mask.mkv", seg["start"], p.length, fps, seg.get("end"))
            pin = self.c.put_input(pose, f"{self.id}_pose_{k:03d}.mkv")
            min_ = self.c.put_input(mask, f"{self.id}_mask_{k:03d}.mkv")
            prev_in = None
            if not seg.get("base", k == 1):
                prev_frames = self._all_frames()[-p.previous_frame_count:]
                vp.frames_to_lossless(prev_frames, tmp / "prev.mkv", fps)
                prev_in = self.c.put_input(tmp / "prev.mkv", f"{self.id}_prev_{k:03d}.mkv")
            prefix = f"jobs/{self.id}/seg{k:03d}"
            prompt = wb.segment_prompt(p, pose_file=pin, mask_file=min_, ref_file=rin, refmask_file=rmin,
                                       prev_file=prev_in, out_prefix=prefix)
            (self.dir / "workflows").mkdir(exist_ok=True)
            (self.dir / "workflows" / f"seg{k:03d}_api.json").write_text(json.dumps(prompt, indent=1))
            t0 = time.time()

            def on_ev(e, k=k, n=len(plan)):
                cls = e.get("class")
                if e["type"] == "progress" and cls == "SamplerCustom":
                    self.status("generating", segment=k, segments=n, step=e["value"], steps=e["max"],
                                message=f"Segment {k}/{n}: sampling step {e['value']}/{e['max']}")
                elif e["type"] == "executing" and cls in ("VAEDecode", "VAEDecodeTiled"):
                    self.status("decoding", segment=k, segments=n, message=f"Segment {k}/{n}: decoding video")
                elif e["type"] == "executing":
                    self.status("generating", segment=k, segments=n, node=cls,
                                message=f"Segment {k}/{n}: {cls}")
            h = self.c.run(prompt, on_event=on_ev, cancel_flag=self.cancelled)
            files = sorted(self.c.output_images(h))
            if not files:
                raise RuntimeError(f"segment {k} produced no frames")
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            for i, f in enumerate(files):
                shutil.move(f, d / f"{i:06d}.png")
            (d / ".done").write_text(json.dumps({"frames": len(files), "secs": time.time() - t0}))
            seg_times[str(k)] = round(time.time() - t0, 1)
            self.save_state(segment_times=seg_times)
            for f in (pin, min_, prev_in):
                if f:
                    (self.c.input_dir / f).unlink(missing_ok=True)

    def _all_frames(self):
        keep = {p["index"]: p.get("keep_count") for p in self.state.get("plan", [])}
        out = []
        for d in sorted((self.dir / "segments").glob("seg*")):
            if (d / ".done").exists():
                out += sorted(d.glob("*.png"))[: keep.get(int(d.name[3:])) or None]
        return out

    def _track_generated(self, frames):
        """SAM3 on the generated video (same native nodes) to get the new character's silhouette."""
        self.status("postprocessing", message="Tracking generated character for compositing")
        gm = self.dir / "gen_track"
        key = f"{self.state.get('gen_key')}:{len(frames)}"
        if self.state.get("gen_track_key") == key and gm.exists():
            return sorted(gm.glob("*.png"))
        vp.frames_to_lossless(frames, self.dir / "tmp" / "gen.mkv", self.state["fps"])
        vin = self.c.put_input(self.dir / "tmp" / "gen.mkv", f"{self.id}_gen.mkv")
        rin = self.c.put_input(self.dir / "ref.png", f"{self.id}_ref.png")
        p = wb.track_prompt(video_file=vin, ref_file=rin, video_object=self.s.get("ref_subject") or "person",
                            image_object=self.s.get("ref_subject") or "person", threshold=0.4, max_objects=1,
                            replace_mode=self.s.get("replace_mode", True), ref_alpha_mask=self.state.get("ref_alpha", False),
                            out_prefix=f"jobs/{self.id}/gentrack")
        h = self.c.run(p, cancel_flag=self.cancelled)
        files = sorted(f for f in self.c.output_images(h) if f.name.startswith("mask_"))
        shutil.rmtree(gm, ignore_errors=True)
        gm.mkdir()
        out = []
        for i, f in enumerate(files):
            q = gm / f"{i:06d}.png"
            shutil.move(f, q)
            out.append(q)
        for f in self.c.output_images(h):
            Path(f).unlink(missing_ok=True)
        self.save_state(gen_track_key=key)
        return out

    def finish(self):
        self.status("postprocessing", message="Assembling MP4")
        fps = self.state["fps"]
        frames = self._all_frames()
        n = min(len(frames), self.state.get("output_frames", self.state["total_frames"]))
        audio = self.dir / "audio.m4a" if self.state.get("has_audio") and self.s.get("keep_audio", True) else None
        if self.s.get("composite_background"):
            self.status("postprocessing", message="Compositing original background")
            masks = sorted((self.dir / ("track_dilated" if (self.dir / "track_dilated").exists() else "track")).glob("*.png"))
            gen_masks = self._track_generated(frames[:n])
            frames = vp.composite_background(frames[:n], self.dir / "src.mkv", masks, self.dir / "composited",
                                             feather=self.s.get("feather", 6), grow=self.s.get("composite_grow", 8),
                                             replace_mode=self.s.get("replace_mode", True), gen_mask_frames=gen_masks)
        raw = self.dir / "output_raw.mp4"
        vp.stitch(frames, raw, fps, audio=audio, total_frames=n)
        final = raw
        post = self.s.get("post", {}) or {}
        if any(post.values()):
            self.status("postprocessing", message="Post-processing (FFmpeg filters)")
            final = vp.postprocess(raw, self.dir / "output.mp4", interpolate_fps=post.get("interpolate_fps"),
                                   deflicker=post.get("deflicker"), upscale=post.get("upscale"),
                                   stabilize=post.get("stabilize"), color=post.get("color"),
                                   audio_restore=post.get("audio_restore"))
        else:
            shutil.copyfile(raw, self.dir / "output.mp4")
            final = self.dir / "output.mp4"
        # silent variant for the "original audio" toggle
        if audio:
            vp.run([vp.FFMPEG, "-y", "-v", "error", "-i", final, "-an", "-c:v", "copy", self.dir / "output_silent.mp4"])
        # side-by-side comparison
        fi = vp.probe(final)
        fw, fh = fi["width"], fi["height"]
        vp.run([vp.FFMPEG, "-y", "-v", "error", "-i", self.dir / "src.mkv", "-i", final, "-filter_complex",
                f"[0:v]fps={fi['fps']},scale={fw}:{fh}:flags=lanczos,setsar=1[a];[1:v]setsar=1[b];"
                "[a][b]hstack=shortest=1,format=yuv420p", "-an",
                "-c:v", "libx264", "-crf", "20", "-movflags", "+faststart", self.dir / "comparison.mp4"])
        self.save_state(output=str(final), output_info=vp.probe(final))
        return final

    def run(self, mask_only=False):
        self.prepare()
        self.track()
        if mask_only:
            return None
        self.segments()
        return self.finish()
