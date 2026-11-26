#!/usr/bin/env bash
# Recreate the synthetic test inputs (gitignored). Needs the official sample assets
# (scripts/install.sh downloads them) and the ComfyUI venv for Pillow.
set -euo pipefail
A="$(cd "$(dirname "$0")" && pwd)/assets"
PY="${PY:-$HOME/Repos/ComfyUI/.venv/bin/python}"
SRC="$A/driving_outdoor_dance.mp4"; REF="$A/reference_streetwear_character.png"
# two people side by side (left = original, right = mirrored + desaturated) -> subject selection tests
ffmpeg -v error -y -t 1.5 -i "$SRC" -filter_complex \
  "[0:v]crop=432:496:216:0,split[a][b];[b]hflip,eq=brightness=0.06:saturation=0.6[m];[a][m]hstack" \
  -an -c:v libx264 -crf 16 "$A/two_people.mp4"
# two shots with a hard cut at frame 24 -> scene-cut tests
ffmpeg -v error -y -i "$SRC" -filter_complex \
  "[0:v]trim=0:1,setpts=PTS-STARTPTS[a];[0:v]trim=4:5,setpts=PTS-STARTPTS,vflip,hue=h=90[b];[a][b]concat=n=2:v=1[v]" \
  -map "[v]" -c:v libx264 -crf 16 -pix_fmt yuv420p "$A/two_shots.mp4"
# transparent reference: alpha = character silhouette (from SAM3 via a mask-only job is ideal;
# here a luminance key on the near-white studio background), junk magenta under alpha
"$PY" - "$REF" "$A/reference_rgba.png" <<'PY'
import sys, numpy as np
from PIL import Image
im = Image.open(sys.argv[1]).convert("RGB"); a = np.array(im).astype(int)
bg = (a.min(-1) > 215)  # studio background is near-white
x = np.dstack([a, np.where(bg, 0, 255)]).astype(np.uint8); x[bg, :3] = [255, 0, 255]
Image.fromarray(x, "RGBA").save(sys.argv[2])
PY
echo "wrote two_people.mp4 two_shots.mp4 reference_rgba.png in $A"
