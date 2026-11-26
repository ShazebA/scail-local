"""Minimal ComfyUI API client (REST + websocket progress). ComfyUI is the only inference engine."""
from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import websocket  # websocket-client


class ComfyError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


class ComfyClient:
    def __init__(self, url="http://127.0.0.1:8188", input_dir=None, output_dir=None):
        self.url = url.rstrip("/")
        self.client_id = uuid.uuid4().hex
        self.input_dir = Path(input_dir) if input_dir else None
        self.output_dir = Path(output_dir) if output_dir else None

    # ---------- REST ----------
    def _req(self, path, data=None, method=None, timeout=30):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(self.url + path, body, {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raise ComfyError(f"{path}: HTTP {e.code} {e.read().decode()[:3000]}") from None

    def alive(self):
        try:
            self._req("/system_stats", timeout=3)
            return True
        except Exception:
            return False

    def system_stats(self):
        return self._req("/system_stats")

    def object_info(self, node=None):
        return self._req(f"/object_info/{node}" if node else "/object_info", timeout=120)

    def queue(self):
        return self._req("/queue")

    def interrupt(self):
        self._req("/interrupt", {}, method="POST")

    def delete_queued(self, prompt_ids):
        self._req("/queue", {"delete": list(prompt_ids)}, method="POST")

    def free(self, unload=True):
        self._req("/free", {"unload_models": unload, "free_memory": True}, method="POST")

    def history(self, pid):
        return self._req(f"/history/{pid}").get(pid)

    def put_input(self, src, name=None):
        """Place a file in ComfyUI's input dir (same machine; avoids re-uploading GBs)."""
        name = name or Path(src).name
        dst = self.input_dir / name
        if Path(src).resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        return name

    def submit(self, prompt):
        r = self._req("/prompt", {"prompt": prompt, "client_id": self.client_id})
        if r.get("node_errors"):
            raise ComfyError(f"node errors: {json.dumps(r['node_errors'])[:3000]}")
        return r["prompt_id"]

    # ---------- run with progress ----------
    def run(self, prompt, on_event=None, cancel_flag=None, timeout=6 * 3600):
        """Submit and block until done. on_event(dict) receives real ComfyUI events:
        {'type':'executing','node':id,'class':..} / {'type':'progress','value','max','node'} /
        {'type':'cached'} . Returns history entry."""
        ws = websocket.WebSocket()
        ws.connect(f"{self.url.replace('http', 'ws')}/ws?clientId={self.client_id}", timeout=10)
        ws.settimeout(2)
        pid = self.submit(prompt)
        t0 = time.time()
        try:
            while True:
                if cancel_flag and cancel_flag():
                    try:
                        self.delete_queued([pid])
                    finally:
                        self.interrupt()
                    raise Cancelled("cancelled")
                if time.time() - t0 > timeout:
                    self.interrupt()
                    raise ComfyError("timeout")
                try:
                    msg = ws.recv()
                except websocket.WebSocketTimeoutException:
                    h = self.history(pid)
                    if h and h.get("status", {}).get("completed") is not None and \
                            h["status"].get("status_str") in ("success", "error"):
                        break
                    continue
                if not isinstance(msg, str):
                    continue
                m = json.loads(msg)
                d = m.get("data", {})
                if d.get("prompt_id") not in (None, pid):
                    continue
                t = m.get("type")
                if t == "executing":
                    node = d.get("node")
                    if node is None:
                        break
                    on_event and on_event({"type": "executing", "node": node,
                                           "class": prompt.get(node, {}).get("class_type")})
                elif t == "progress":
                    on_event and on_event({"type": "progress", "value": d.get("value"),
                                           "max": d.get("max"), "node": d.get("node"),
                                           "class": prompt.get(str(d.get("node")), {}).get("class_type")})
                elif t == "execution_error":
                    raise ComfyError(f"{d.get('node_type')}: {d.get('exception_message')}\n"
                                     f"{''.join(d.get('traceback', [])[-6:])}")
                elif t == "execution_interrupted":
                    raise Cancelled("interrupted")
                elif t == "execution_success":
                    break
        finally:
            ws.close()
        h = None
        for _ in range(20):
            h = self.history(pid)
            if h:
                break
            time.sleep(0.5)
        if not h:
            raise ComfyError("no history for prompt")
        st = h.get("status", {})
        if st.get("status_str") == "error":
            errs = [x for x in st.get("messages", []) if x[0] == "execution_error"]
            raise ComfyError(json.dumps(errs)[:3000])
        return h

    def output_images(self, hist):
        """Absolute paths of all SaveImage outputs, in node/batch order."""
        files = []
        for _, out in hist.get("outputs", {}).items():
            for im in out.get("images", []):
                if im.get("type") != "output":
                    continue
                files.append(self.output_dir / im.get("subfolder", "") / im["filename"])
        return files
