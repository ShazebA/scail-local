#!/usr/bin/env bash
# Start ComfyUI (inference) + FastAPI backend (serves the built UI). Localhost only.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMFY="${COMFY_DIR:-$HOME/Repos/ComfyUI}"
PY="$COMFY/.venv/bin/python"
COMFY_PORT="${COMFY_PORT:-8188}"
APP_PORT="${APP_PORT:-8000}"
mkdir -p "$ROOT/logs" "$ROOT/temp/comfy_input" "$ROOT/temp/comfy_output" "$ROOT/outputs"

[ -x "$PY" ] || { echo "ComfyUI venv not found at $COMFY/.venv - run ./scripts/install.sh"; exit 1; }
if [ ! -d "$ROOT/frontend/dist" ]; then
  echo "Building frontend..."; (cd "$ROOT/frontend" && npm install --no-audit --no-fund >/dev/null && npm run build >/dev/null)
fi

up() { curl -s -o /dev/null "http://127.0.0.1:$1/$2"; }

if up "$COMFY_PORT" system_stats; then
  echo "ComfyUI already running on :$COMFY_PORT"
else
  echo "Starting ComfyUI (log: logs/comfyui.log)..."
  # PYTORCH_ENABLE_MPS_FALLBACK is intentionally NOT set: no unsupported MPS ops were hit.
  (cd "$COMFY"; exec nohup "$PY" main.py --listen 127.0.0.1 --port "$COMFY_PORT" \
      --input-directory "$ROOT/temp/comfy_input" --output-directory "$ROOT/temp/comfy_output" \
      --disable-auto-launch ${COMFY_ARGS:---use-pytorch-cross-attention} > "$ROOT/logs/comfyui.log" 2>&1 < /dev/null &)
  for i in $(seq 1 120); do up "$COMFY_PORT" system_stats && break; sleep 1; done
  up "$COMFY_PORT" system_stats || { echo "ComfyUI failed to start - see logs/comfyui.log"; exit 1; }
fi

if up "$APP_PORT" api/health; then
  echo "Backend already running on :$APP_PORT"
else
  echo "Starting backend (log: logs/backend.log)..."
  (cd "$ROOT/backend"; COMFY_URL="http://127.0.0.1:$COMFY_PORT" exec nohup "$PY" -m uvicorn main:app \
      --host 127.0.0.1 --port "$APP_PORT" > "$ROOT/logs/backend.log" 2>&1 < /dev/null &)
  for i in $(seq 1 30); do up "$APP_PORT" api/health && break; sleep 1; done
  up "$APP_PORT" api/health || { echo "Backend failed to start - see logs/backend.log"; exit 1; }
fi

echo ""
echo "  App (UI):  http://127.0.0.1:$APP_PORT"
echo "  ComfyUI:   http://127.0.0.1:$COMFY_PORT"
echo ""
echo "Stop with: ./scripts/stop.sh"
