import sys, time, shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import video_processor as vp, workflow_builder as wb
from comfy_client import ComfyClient
c = ComfyClient(input_dir=ROOT/"temp/comfy_input", output_dir=ROOT/"temp/comfy_output")
A = ROOT/"tests/assets"; T = ROOT/"temp/smoke"; T.mkdir(parents=True, exist_ok=True)
W, H, N = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
info = vp.normalize(A/"driving_outdoor_dance.mp4", T/"src.mkv", W, H)
print("normalized", info)
vp.slice_frames(T/"src.mkv", T/"chunk.mkv", 0, N, info["fps"])
c.put_input(T/"chunk.mkv", "smoke_chunk.mkv"); c.put_input(A/"reference_streetwear_character.png", "smoke_ref.png")
p = wb.track_prompt(video_file="smoke_chunk.mkv", ref_file="smoke_ref.png", out_prefix="smoke/track")
t=time.time(); h = c.run(p, on_event=lambda e: print("  ev", e) if e["type"]=="executing" else None)
outs = c.output_images(h); print("track secs", round(time.time()-t,1), len(outs), outs[:2], outs[-1])
