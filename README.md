# SCAIL Local: SCAIL-2 character replacement on Apple Silicon

**Live demo (real results, no install):** https://scail-local.vercel.app — browse jobs generated on an M5 Pro, then install it to make your own.

This is a fully local alternative to Wan 2.2 Animate Replace. You upload a video and a picture of a character. It replaces the selected person, full body, with that character and keeps the motion, camera, background and audio. It uses **SCAIL-2 14B** (GGUF Q5_K_M) running in **ComfyUI on MPS**, with native SAM3 tracking and SCAIL-2 conditioning nodes. A small FastAPI + React app sits on top. There are no cloud APIs.

```bash
./scripts/start.sh          # starts ComfyUI + app, prints the URLs
# App:     http://127.0.0.1:8000
# ComfyUI: http://127.0.0.1:8188   (workflow "SCAIL-2_Replace_Mac" is in the workflow browser)
./scripts/stop.sh
```

## Machine this was built and tested on

| | |
|---|---|
| Mac | MacBook Pro Mac17,8, **Apple M5 Pro** (18 CPU cores, **20 GPU cores**, Metal 4) |
| Memory / disk | **48 GB** unified memory, 429 GB free at install |
| OS | macOS 27.0.1 (arm64) |
| Python / torch | 3.12.13 (uv venv inside ComfyUI) / torch 2.15.0, MPS available |
| ComfyUI | **v0.46.3** (stable tag, native SCAIL-2 nodes from PR #14373) at `~/Repos/ComfyUI` (new install; none existed) |
| Custom nodes | only `city96/ComfyUI-GGUF` @ `6ea2651` |

## How it works

```
source video ─ffmpeg─▶ src.mkv (autorotated, scaled+cropped to 9:16, constant fps, lossless FFV1)
                       │
reference img ─────────┼──▶ ComfyUI "track" prompt (once per job):
                       │      SAM3_VideoTrack(text="person to replace") + SAM3_VideoTrack(ref)
                       │      ─▶ SCAIL2ColoredMask(replacement_mode) ─▶ mask PNGs  ─▶ mask preview MP4
                       ▼
for k in segments (81 frames, overlap 5, offset 76·(k-1)):   ← official Base/Extend arithmetic
   ComfyUI "segment" prompt = official subgraph node-for-node:
     UnetLoaderGGUF ▶ DPO LoRA ▶ [relight LoRA] ▶ LightX2V LoRA ▶ ModelSamplingSD3(5)
     umt5 ▶ CLIPTextEncode, clip_vision_h ▶ CLIPVisionEncode, Wan VAE
     WanSCAILToVideo(pose chunk, mask chunk, ref, ref mask, previous 5 frames) ▶ SamplerCustom(euler/simple)
     ▶ VAEDecode ▶ (Extend: drop 5 overlap frames, ColorTransfer reinhard_lab vs last prev frame) ▶ PNGs
   segments/segNNN/.done  ← checkpoint; resumes skip finished segments
stitch PNGs ▶ [optional background composite] ▶ H.264 yuv420p + AAC (original audio) ▶ [optional FFmpeg post]
```

* **Models** (`scripts/download_models.py`, resumable; filenames come from the official workflow metadata). **All 8 files are verified** by size and sha256 against the Hugging Face LFS hashes; the results are in `config/models.lock.json`:

  | file | dir | size |
  |---|---|---|
  | `SCAIL-2-Q5_K_M.gguf` (realrebelai/SCAIL-2_GGUF) | unet | 11.4 GB |
  | `umt5_xxl_fp8_e4m3fn_scaled.safetensors` | text_encoders | 6.7 GB |
  | `clip_vision_h.safetensors` | clip_vision | 1.3 GB |
  | `Wan2_1_VAE_bf16.safetensors` | vae | 0.25 GB |
  | `lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors` | loras | 0.74 GB |
  | `wan2.1_SCAIL_2_DPO_lora_bf16.safetensors` | loras | 1.23 GB |
  | `wan2.1_SCAIL_2_relight_lora_bf16.safetensors` (optional, off by default) | loras | 1.23 GB |
  | `sam3.1_multiplex_fp16.safetensors` | checkpoints | 1.75 GB |

  Total ≈ 24.6 GB. The 30.5 GB fp16 diffusion model was **not** downloaded. The fp8/int8/nvfp4 variants were not downloaded either.
* **GGUF check**: the Q5_K_M file keeps `patch_embedding_mask` (28-ch) and `patch_embedding_pose` as F32 tensors. The tensor mix is F32 819, Q5_K 360, Q6_K 120, F16 8. ComfyUI loads it as `WAN21_SCAIL2`, so SCAIL-2 architecture detection works.

## Using the app

1. Drop in a **source video** (MP4/MOV/MKV/WebM) and a **reference character** (PNG/JPG/WebP). Transparent PNGs work: the alpha channel becomes the reference mask. This was verified with an RGBA reference whose transparent pixels held junk colour.
2. Write the **prompt**. It describes the *final* video: the character's look plus the original scene. Set **Person to replace** to a SAM3 text query such as "the man wearing a black ski jacket". Set **Reference subject**, e.g. "cartoon character".
3. Click **Preview mask**. SAM3 tracks the subject, and you see the source with the tracked person tinted blue, plus the reference mask. If it picked the wrong person, change the text, or use *Advanced → Person indices* (left-to-right order) and *Max tracked people*, then **Re-track**.
4. Pick **Draft / Balanced / High Quality** and click **Generate**. The status reflects real ComfyUI events: queued → preparing → tracking → generating segment k/n, step i/N → decoding → post-processing → completed/failed. The app also shows elapsed time and system RAM/swap. Only one job runs at a time; others queue.
5. Outputs: original vs generated players, side-by-side comparison, an original-audio toggle, **Download MP4** (H.264 high/yuv420p + AAC 192k, faststart), the generation settings, history, **Regenerate (new seed)** (reuses the cached masks), **Cancel** and **Resume**. Resume works after a cancel, a failure or a backend restart, and finished segments are kept.

Advanced settings cover negative prompt, size, frames per segment, overlap, seed, steps, CFG, pose strength/start/end, distill/DPO/relight LoRA strengths, SAM3 threshold, max people, person indices, mask dilation, detection interval, trim start/duration, max fps, aspect (9:16 crop or keep source orientation), crop/letterbox, turbo, replacement mode, segment colour-match, tiled VAE, background restore, keep audio, deflicker, interpolation and upscale.

CLI equivalent: `~/Repos/ComfyUI/.venv/bin/python scripts/smoke_test.py --preset draft --frames 33 --segments 3 --video in.mp4 --ref char.png --prompt "..." --subject "the man in the red jacket"`

## Presets

All sizes are multiples of 32. All frame counts are 4n+1. Values that are specific to the architecture follow the official workflow: shift 5, euler/simple, LightX2V at 0.8, DPO at 1.0, overlap 5, CFG 1 in turbo.

| preset | size | frames/segment | steps | notes |
|---|---|---|---|---|
| Draft (iterate) | 320×576 | 33 | 6 (official turbo) | ~2.5 min per segment (28 new frames) |
| **Balanced (recommended on this Mac)** | 480×832 | 81 | 6 (official turbo) | ~16 min per 81-frame segment (76 new frames) |
| High Quality | 704×1280 | **33** | 6 (official turbo), tiled VAE, deflicker | ~16.5 min per segment (28 new frames) |

**Why High Quality uses 33-frame segments.** At 704×1280, an 81-frame segment has about 92k DiT tokens. That is roughly 2.3× anything measured here, and its SDPA attention memory on MPS is unverified. A 33-frame HQ segment (about 40k tokens) is the same size as Balanced at 81 frames. It was measured at a 45.9 GB system peak with no swap growth. psutil counts 51.5 GB (48 GiB) in total, so about 5.5 GB was left. The quant is **Q5_K_M**, in line with the 48 GB guidance. Q6_K would add about 1.5 GB and was not tested. Q8_0 would add about 5.4 GB and use up most of that margin. All presets use the official 6 turbo steps. More steps were not given a quality comparison, so they are not the default; you can raise Steps in Advanced.

`scripts/check_hardware.py` writes `config/hardware.json` and sets `recommended` from *measured* runs (`logs/benchmarks.jsonl`). It picks the largest preset that meets three conditions: a run at that exact size and frame count stayed under +4 GB of swap; every smaller preset passed as well; and the run cost at most 7 minutes of generation per second of output. On this Mac that is **Balanced**. High Quality is memory-safe but costs about 12 minutes per output second. While a job runs, the backend also watches macOS memory pressure (`kern.memorystatus_vm_pressure_level`). If pressure stays critical for about 15 seconds, it stops the job cleanly, and the job can be resumed. This guard is covered by a unit test with simulated pressure (`tests/test_memory_guard.py`), but real critical pressure never occurred during testing.

## Benchmarks (measured on this Mac, M5 Pro 48 GB, Q5_K_M, SDPA attention)

| run | preset | size | frames/seg × segs | steps | output | wall time (gen only) | per output second | peak system RAM | swap Δ | notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | draft | 320×576 | 17 × 1 | 6 | 17 f / 0.71 s | 3.0 min | 4.3 min | 46.0 GB | +10.3 GB | first run; default sub-quadratic attention; SAM3 still resident |
| 2 | draft | 320×576 | 17 × 1 | 6 | 17 f / 0.71 s | 2.3 min | 3.2 min | 44.0 GB | +1.7 GB | same job, SDPA attention, cached masks |
| 3 | draft | 320×576 | 33 × 3 | 6 | 89 f / 3.71 s | 7.8 min | 2.1 min | 43.8 GB | +0.6 GB | **Test 3**: segmented, overlap 5, audio muxed |
| 4 | balanced | 480×832 | 81 × 1 | 8 | 81 f / 3.38 s | 21.1 min | 6.3 min | n/a | n/a | first Balanced run at 8 steps; memory monitor lost |
| 5 | high | 704×1280 | 17 × 1 | 10 | 17 f / 0.71 s | 12.4 min | 17.5 min | 43.9 GB | +0.0 GB | High Quality feasibility, 17 frames |
| 6 | high | 704×1280 | 33 × 1 | 6 | 33 f / 1.38 s | 16.5 min | 12.0 min | 45.9 GB | +0.1 GB | **High Quality preset** |
| 7 | balanced | 480×832 | 81 × 1 | 6 | 81 f / 3.38 s | 16.0 min | 4.7 min | 46.0 GB | +1.7 GB | **Balanced preset**, monitored |

Per-step times: Draft 17f ≈ 18 s (SDPA), Draft 33f ≈ 24 s, Balanced 81f ≈ 150 s, HQ 17f ≈ 68 s, HQ 33f ≈ 155 s. Model load plus first-segment setup adds about 30–90 s. SAM3 tracking runs at about 1–1.5 s per frame (169 frames took 4 min at 320×576). The quant is always SCAIL-2 Q5_K_M with LightX2V turbo at CFG 1. The UI job (Test 4: Draft, 31 frames, background composite) finished in 3 min 18 s end to end.

Peak memory is measured as system-wide used memory (`total − available`). The swap figures are absolute values, because other apps were open during testing. ComfyUI's RSS undercounts Metal allocations, so it is shown only as a lower bound.

## Compatibility changes (all Mac-specific changes, nothing else patched)

1. **UNETLoader → UnetLoaderGGUF** (city96/ComfyUI-GGUF) in both Base and Extend. This was the only custom node added.
2. **SAM3 runs once per job** in a separate prompt instead of once per segment. It uses the same native `SAM3_VideoTrack` → `SCAIL2ColoredMask` chain, and the coloured mask video is sliced per segment. Identity colours stay consistent across segments, and the preview the user approves is exactly the mask that gets used. SAM3 is unloaded (`/free`) before the 14B model loads.
3. **Inputs are pre-scaled and pre-sliced with FFmpeg** into lossless FFV1/bgr0 chunks. ComfyUI never holds the full-resolution video as float32. The previous-segment anchor frames are also passed losslessly, never as H.264.
4. **`--use-pytorch-cross-attention`** (PyTorch SDPA on MPS) is the default. At Draft/17 frames it measured 18 s/step against 23 s/step for ComfyUI's default sub-quadratic attention. The comparison is *confounded*, though: during the sub-quadratic run SAM3 was still resident and swap grew 11.7 → 22 GB. Treat the gain as "SDPA is at least not slower, and probably faster." Pass `COMFY_ARGS=""` to `start.sh` to go back to the default.
5. **No MPS fallback and no FP8 patches.** `PYTORCH_ENABLE_MPS_FALLBACK` is not set, and no unsupported MPS op came up. The official `umt5_xxl_fp8_e4m3fn_scaled` text encoder works: ComfyUI runs it on the CPU in fp16, and encoding takes about 8 s. The AppleSilicon-FP8 plugin was not needed and was not installed.
6. Main prompt values were resolved at build time instead of through Primitive/Switch/MathExpression nodes (`backend/workflow_builder.py`). The LightX2V/DPO wiring, the BasicScheduler-without-shift quirk, ColorTransfer and the offsets all match the template.
7. The relight LoRA is optional and defaults to 0. It is not part of the official graph. It was run once at 0.5 (Draft, transparent reference) with clean output, but its strength has not been tuned. The ComfyUI log, which ran continuously through every test including the relight run, contains no `lora key not loaded` warnings.

## Optional stages

* **Background restore** (`composite_background`): SAM3 also runs on the *generated* video. The original background is restored outside the union of the grown source mask and the generated-character mask, with a feathered alpha and a temporal max. Because of that union, a character with different proportions is never clipped. The first attempt used only the source mask and visibly clipped the larger character, which is why the design changed.
* **Post** (FFmpeg-native, no extra ML dependencies): deflicker, `minterpolate` motion-compensated interpolation, Lanczos upscale, deshake, `eq` colour, and `afftdn` audio denoise. RIFE and Real-ESRGAN are not installed. ComfyUI ships `frame_interpolation` and `upscale_models` folders, so a RIFE- or ESRGAN-type `.pth` can be added later through the native ComfyUI nodes, but none were tested on MPS here.

## Known limitations

* **Speed.** 14B video diffusion on a 20-core GPU is slow. Measured generation time per second of 24 fps output: Draft about 2.1 min, Balanced about 4.7 min, High Quality about 12 min. Extend segments cost about 10% more per new frame, because 5 of their frames are overlap. SAM3 tracking adds about 1–1.5 s per frame. Use Draft to iterate and Balanced for finals. High Quality only helps with high-resolution sources: the 864×496 sample upscaled to 704×1280 gains a sharper character but keeps a soft background.
* **Memory headroom.** Balanced and High Quality both peaked at about 46 GB system-wide with normal apps open (browser, a VM, chat apps). The model alone is about 12 GB of GGUF weights, plus about 6.4 GB for the text encoder on the CPU and the activations. Close large apps (local LLMs, VMs) before long renders.
* **Subject selection** was tested on a synthetic two-person clip. "the person on the left" and "the person on the right" (with `max_objects=1`) each picked the correct dancer, and `max_objects=2` with `object_indices=1` picked the second from the left. SAM3 is permissive when there is only one candidate: "a giraffe wearing a top hat" still matched the lone dancer. Always check the mask preview. SAM3 tracking on MPS runs at about 1–1.5 s per frame. The track prompt holds the whole clip as float32 frames at inference resolution, about 1.2 GB per 10 s at Balanced and 2.6 GB at High Quality, plus SAM3 itself. Keep clips under about 60 s per job.
* **Artifacts seen.** Hair, especially buns, sometimes shows a fine net-like texture. Fast limbs smear slightly at Draft resolution.
* **Character scale follows the reference.** In the sample, the generated character is taller and wider than the source dancer. The background composite handles this, but contact with objects can look off.
* **Segment seams.** Each Extend anchors on the last 5 frames and is colour-matched. In the 3-segment test, the mean frame difference across a seam was 9.9 and 7.4, against 10.9 and 8.2 between frames inside a segment. Slow lighting drift over many segments is still possible.
* **Scene cuts** are detected at prepare time with FFmpeg's scene score (threshold 0.35). On a spliced test clip it found the cut at exactly frame 24, and it found no false cuts on the continuous sample. Each shot then starts a fresh Base segment, so nothing is anchored across a cut. Each segment's pose and mask chunk stops at the end of its shot and is padded with that shot's last frame, and each shot's padded tail is trimmed so audio stays in sync. This was tested end to end: 2 shots → 2 Base segments → exactly 48 output frames. Turn it off with "Split at scene cuts".
* Frames per segment above 81 are untested. The model was trained on 81-frame chunks.

## Project layout

```
backend/    main.py (FastAPI) · job_manager.py (SQLite + single worker) · pipeline.py (stages, resume)
            workflow_builder.py (API prompts) · comfy_client.py (REST+WS) · video_processor.py (FFmpeg)
frontend/   React + TS + Vite (built to frontend/dist, served by the backend)
workflows/  official_original(.json/_int8) · scail2_replace_mac.json (UI) · scail2_replace_api.json (API)
scripts/    install.sh · start.sh · stop.sh · download_models.py · check_hardware.py · smoke_test.py · make_workflows.py
config/     presets.json · hardware.json (generated) · models.lock.json (generated)
outputs/jobs/<id>/   inputs, src.mkv, track/, segments/, output.mp4, comparison.mp4, state.json, workflows/*.json
```

ComfyUI stays a separate checkout at `~/Repos/ComfyUI`, with weights in its `models/`, the venv at `~/Repos/ComfyUI/.venv` and the tested pins in `requirements.lock.txt`. Tests: `~/Repos/ComfyUI/.venv/bin/python -m pytest tests -q`. The suite covers offsets, scene-cut plans, constraints, the memory guard, and builder output validated against the live `/object_info`. `tests/make_test_assets.sh` recreates the synthetic two-person, two-shot and RGBA inputs.

## Fallbacks (not needed)

SCAIL-2 ran end-to-end on MPS, so no fallback was installed. If a future update breaks it, these are the candidates, in order: Wan 2.2 Animate 14B GGUF in the same ComfyUI, `dtellz/spielberg` (MLX Wan Animate), and `lpalbou/mlx-gen` (Wan VACE 1.3B). All three do reference-guided replacement.

## License

The code in this repository is released under the [MIT License](LICENSE).

That covers only this project's own code: the backend, frontend, scripts, tests and workflow JSON. The pieces it downloads or talks to keep their own licenses. ComfyUI is GPL-3.0 and runs as a separate process in its own checkout. ComfyUI-GGUF, the SCAIL-2, Wan 2.1, umt5, CLIP vision, LoRA and SAM3 weights, and the sample clip and character from Comfy-Org/workflow_templates each have their own terms. Check each model card before any commercial use.

Contributions are welcome: open an issue or a pull request.
