#!/usr/bin/env bash
# Idempotent installer. Reuses an existing ComfyUI checkout/venv; never touches system Python.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMFY="${COMFY_DIR:-$HOME/Repos/ComfyUI}"
COMFY_TAG="${COMFY_TAG:-v0.46.3}"          # stable tag with native SCAIL-2 + SAM3 nodes (PR #14373)
GGUF_REV="${GGUF_REV:-6ea2651}"            # city96/ComfyUI-GGUF commit tested

[ "$(uname -m)" = "arm64" ] || { echo "Apple Silicon (arm64) required"; exit 1; }
command -v brew >/dev/null || { echo "Homebrew required: https://brew.sh"; exit 1; }
command -v ffmpeg >/dev/null || brew install ffmpeg
command -v uv >/dev/null || brew install uv
command -v node >/dev/null || brew install node

if [ ! -d "$COMFY/.git" ]; then
  git clone https://github.com/Comfy-Org/ComfyUI.git "$COMFY"
fi
(cd "$COMFY" && git fetch --depth 1 origin tag "$COMFY_TAG" && git checkout -q "$COMFY_TAG")

if [ ! -d "$COMFY/custom_nodes/ComfyUI-GGUF" ]; then
  git clone https://github.com/city96/ComfyUI-GGUF.git "$COMFY/custom_nodes/ComfyUI-GGUF"
fi
(cd "$COMFY/custom_nodes/ComfyUI-GGUF" && git fetch -q origin && git checkout -q "$GGUF_REV")

[ -x "$COMFY/.venv/bin/python" ] || uv venv --python 3.12 "$COMFY/.venv"
PY="$COMFY/.venv/bin/python"
# Pinned, tested versions (see backend/requirements.txt / requirements.lock.txt)
if [ -f "$ROOT/requirements.lock.txt" ]; then
  uv pip install --python "$PY" -r "$ROOT/requirements.lock.txt"
else
  uv pip install --python "$PY" torch torchvision torchaudio
  uv pip install --python "$PY" -r "$COMFY/requirements.txt" -r "$COMFY/custom_nodes/ComfyUI-GGUF/requirements.txt" \
      -r "$ROOT/backend/requirements.txt"
fi
"$PY" -c "import torch; assert torch.backends.mps.is_available(), 'MPS not available'; print('torch', torch.__version__, 'MPS ok')"

(cd "$ROOT/frontend" && npm install --no-audit --no-fund && npm run build)
# official sample inputs used by scripts/smoke_test.py (from Comfy-Org/workflow_templates)
mkdir -p "$ROOT/tests/assets"
for f in driving_outdoor_dance.mp4 reference_streetwear_character.png; do
  [ -f "$ROOT/tests/assets/$f" ] || curl -sL --fail -o "$ROOT/tests/assets/$f" \
    "https://raw.githubusercontent.com/Comfy-Org/workflow_templates/main/input/$f"
done
python3 "$ROOT/scripts/download_models.py" --comfy "$COMFY" --quant "${QUANT:-Q5_K_M}" --optional --verify
"$PY" "$ROOT/scripts/check_hardware.py"
echo "Install complete. Start with ./scripts/start.sh"
