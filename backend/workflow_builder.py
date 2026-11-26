"""Build ComfyUI API prompts for SCAIL-2 character replacement.

The segment prompt mirrors the official Comfy-Org template
`video_wan21_scail2_character_replacement.json` ("Character Replacement (SCAIL-2 Base/Extend)"
subgraphs) node-for-node. Primitive/Switch/MathExpression nodes are resolved in Python:

  distill on : UNET -> DPO LoRA -> lightx2v LoRA(0.8) ; steps 6,  cfg 1
  distill off: UNET -> DPO LoRA                       ; steps 40, cfg 5
  ModelSamplingSD3(shift=5) feeds SamplerCustom; BasicScheduler(simple, denoise 1) gets the
  LoRA'd model *without* ModelSamplingSD3 (exactly as in the template).
  Extend: drop first `previous_frame_count` decoded frames, ColorTransfer(reinhard_lab,
  per_frame, 1.0) against the last previous frame.

Mac-specific changes (documented in README "Compatibility changes"):
  * UNETLoader -> UnetLoaderGGUF (city96/ComfyUI-GGUF) when a .gguf diffusion model is selected.
  * SAM3 tracking runs once per job in a separate "track" prompt; the colored mask video is
    saved losslessly and sliced per segment (identical node chain, but identities stay
    consistent across segments and the user can preview the mask before generation).
  * Inputs are pre-scaled/cropped/sliced by ffmpeg into lossless FFV1 chunks so ComfyUI never
    holds the full-resolution source video in float32.
  * Optional VAEDecodeTiled and optional relight LoRA (off by default; not in the template).
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class Models:
    unet: str = "SCAIL-2-Q5_K_M.gguf"
    distill_lora: str = "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"
    dpo_lora: str = "wan2.1_SCAIL_2_DPO_lora_bf16.safetensors"
    relight_lora: str = "wan2.1_SCAIL_2_relight_lora_bf16.safetensors"
    text_encoder: str = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
    vae: str = "Wan2_1_VAE_bf16.safetensors"
    clip_vision: str = "clip_vision_h.safetensors"
    sam: str = "sam3.1_multiplex_fp16.safetensors"


@dataclass
class GenParams:
    prompt: str
    negative_prompt: str = ""
    width: int = 320
    height: int = 576
    length: int = 81                 # frames per segment (4n+1)
    previous_frame_count: int = 5    # overlap
    replace_mode: bool = True
    seed: int = 1
    turbo: bool = True               # lightx2v distill preset
    steps: int | None = None         # None -> official preset (6 turbo / 40 standard)
    cfg: float | None = None         # None -> official preset (1 turbo / 5 standard)
    shift: float = 5.0
    pose_strength: float = 1.0
    pose_start: float = 0.0
    pose_end: float = 1.0
    distill_lora_strength: float = 0.8
    dpo_lora_strength: float = 1.0
    relight_lora_strength: float = 0.0
    color_match: bool = True         # official Extend ColorTransfer step
    tiled_vae: bool = False
    models: Models = field(default_factory=Models)

    def resolved(self):
        steps = self.steps if self.steps else (6 if self.turbo else 40)
        cfg = self.cfg if self.cfg is not None else (1.0 if self.turbo else 5.0)
        return steps, cfg

    def to_dict(self):
        return asdict(self)


def snap32(v: int) -> int:
    return max(32, (int(v) // 32) * 32)


def snap_frames(n: int) -> int:
    return max(1, ((int(n) - 1) // 4) * 4 + 1)


class _G:
    def __init__(self):
        self.nodes, self.i = {}, 0

    def add(self, cls, **inputs):
        self.i += 1
        k = str(self.i)
        self.nodes[k] = {"class_type": cls, "inputs": inputs}
        return k


def track_prompt(*, video_file, ref_file, video_object="human", image_object="human",
                 threshold=0.5, max_objects=1, detect_interval=1, object_indices="",
                 sort_by="left_to_right", replace_mode=True, ref_alpha_mask=False,
                 out_prefix="scail/track", models: Models = Models()):
    """SAM3 track of the (pre-scaled) driving video + reference -> SCAIL-2 colored masks."""
    g = _G()
    vid = g.add("LoadVideo", file=video_file)
    comp = g.add("GetVideoComponents", video=[vid, 0])
    ref = g.add("LoadImage", image=ref_file)
    sam = g.add("CheckpointLoaderSimple", ckpt_name=models.sam)
    vtxt = g.add("CLIPTextEncode", clip=[sam, 1], text=video_object)
    vtrk = g.add("SAM3_VideoTrack", images=[comp, 0], model=[sam, 0], conditioning=[vtxt, 0],
                 detection_threshold=threshold, max_objects=max_objects, detect_interval=detect_interval)
    if ref_alpha_mask:
        # LoadImage's MASK is 1-alpha; invert to get the character silhouette.
        ref_mask = [g.add("InvertMask", mask=[ref, 1]), 0]
    else:
        itxt = g.add("CLIPTextEncode", clip=[sam, 1], text=image_object)
        ref_mask = [g.add("SAM3_VideoTrack", images=[ref, 0], model=[sam, 0], conditioning=[itxt, 0],
                          detection_threshold=threshold, max_objects=1, detect_interval=1), 0]
    cm = g.add("SCAIL2ColoredMask", driving_track_data=[vtrk, 0], ref_track_data=ref_mask,
               object_indices=object_indices, sort_by=sort_by, replacement_mode=replace_mode)
    g.add("SaveImage", images=[cm, 0], filename_prefix=f"{out_prefix}/mask")
    g.add("SaveImage", images=[cm, 1], filename_prefix=f"{out_prefix}/refmask")
    return g.nodes


def segment_prompt(p: GenParams, *, pose_file, mask_file, ref_file, refmask_file,
                   prev_file=None, out_prefix="scail/seg"):
    """One SCAIL-2 segment. prev_file=None -> Base subgraph, else Extend subgraph."""
    m = p.models
    steps, cfg = p.resolved()
    W, H = snap32(p.width), snap32(p.height)
    g = _G()
    # --- inputs ---
    pose = g.add("GetVideoComponents", video=[g.add("LoadVideo", file=pose_file), 0])
    pose_sl = g.add("ImageFromBatch", image=[pose, 0], batch_index=0, length=p.length)
    pose_rs = g.add("ResizeImageMaskNode", input=[pose_sl, 0], **{
        "resize_type": "scale dimensions", "resize_type.width": W, "resize_type.height": H,
        "resize_type.crop": "center"}, scale_method="area")
    size = g.add("GetImageSize", image=[pose_rs, 0])
    mask = g.add("GetVideoComponents", video=[g.add("LoadVideo", file=mask_file), 0])
    mask_sl = g.add("ImageFromBatch", image=[mask, 0], batch_index=0, length=p.length)
    ref = g.add("LoadImage", image=ref_file)
    refmask = g.add("LoadImage", image=refmask_file)
    # --- models ---
    if m.unet.endswith(".gguf"):
        unet = g.add("UnetLoaderGGUF", unet_name=m.unet)
    else:
        unet = g.add("UNETLoader", unet_name=m.unet, weight_dtype="default")
    model = g.add("LoraLoaderModelOnly", model=[unet, 0], lora_name=m.dpo_lora, strength_model=p.dpo_lora_strength)
    if p.relight_lora_strength > 0:
        model = g.add("LoraLoaderModelOnly", model=[model, 0], lora_name=m.relight_lora,
                      strength_model=p.relight_lora_strength)
    if p.turbo:
        model = g.add("LoraLoaderModelOnly", model=[model, 0], lora_name=m.distill_lora,
                      strength_model=p.distill_lora_strength)
    msd3 = g.add("ModelSamplingSD3", model=[model, 0], shift=p.shift)
    clip = g.add("CLIPLoader", clip_name=m.text_encoder, type="wan", device="default")
    pos = g.add("CLIPTextEncode", clip=[clip, 0], text=p.prompt)
    neg = g.add("CLIPTextEncode", clip=[clip, 0], text=p.negative_prompt)
    cv = g.add("CLIPVisionEncode", clip_vision=[g.add("CLIPVisionLoader", clip_name=m.clip_vision), 0],
               image=[ref, 0], crop="none")
    vae = g.add("VAELoader", vae_name=m.vae)
    prev = None
    if prev_file:
        prev = g.add("GetVideoComponents", video=[g.add("LoadVideo", file=prev_file), 0])
    scail_in = dict(positive=[pos, 0], negative=[neg, 0], vae=[vae, 0],
                    width=[size, 0], height=[size, 1], length=[size, 2], batch_size=1,
                    pose_video=[pose_rs, 0], pose_video_mask=[mask_sl, 0],
                    reference_image=[ref, 0], reference_image_mask=[refmask, 0],
                    clip_vision_output=[cv, 0], replacement_mode=p.replace_mode,
                    pose_strength=p.pose_strength, pose_start=p.pose_start, pose_end=p.pose_end,
                    video_frame_offset=0, previous_frame_count=p.previous_frame_count)
    if prev:
        scail_in["previous_frames"] = [prev, 0]
    sc = g.add("WanSCAILToVideo", **scail_in)
    sched = g.add("BasicScheduler", model=[model, 0], scheduler="simple", steps=steps, denoise=1.0)
    samp = g.add("SamplerCustom", model=[msd3, 0], add_noise=True, noise_seed=p.seed, cfg=cfg,
                 positive=[sc, 0], negative=[sc, 1], sampler=[g.add("KSamplerSelect", sampler_name="euler"), 0],
                 sigmas=[sched, 0], latent_image=[sc, 2])
    if p.tiled_vae:
        dec = g.add("VAEDecodeTiled", samples=[samp, 1], vae=[vae, 0], tile_size=256, overlap=64,
                    temporal_size=32, temporal_overlap=8)
    else:
        dec = g.add("VAEDecode", samples=[samp, 1], vae=[vae, 0])
    out = [dec, 0]
    if prev:
        trimmed = g.add("ImageFromBatch", image=out, batch_index=p.previous_frame_count, length=4096)
        out = [trimmed, 0]
        if p.color_match:
            last = g.add("ImageFromBatch", image=[prev, 0], batch_index=-1, length=1)
            out = [g.add("ColorTransfer", image_target=out, image_ref=[last, 0], method="reinhard_lab",
                         source_stats="per_frame", strength=1.0), 0]
    g.add("SaveImage", images=out, filename_prefix=out_prefix)
    return g.nodes
