#!/usr/bin/env bash
# Stop the backend and the ComfyUI instance started by start.sh (matched by port + input dir).
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
pkill -f "uvicorn main:app --host 127.0.0.1 --port ${APP_PORT:-8000}" && echo "backend stopped"
pkill -f "main.py --listen 127.0.0.1 --port ${COMFY_PORT:-8188} --input-directory $ROOT/temp/comfy_input" && echo "ComfyUI stopped"
true
