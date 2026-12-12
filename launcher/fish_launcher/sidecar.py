from __future__ import annotations

import hmac
import json
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .entry import install_embedded_import_path
from .providers import resolve_key


def make_handler(embedder, *, key: str, model: str):
    embed_lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def send_json(self, code, data):
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                self.send_json(200, {"status": "ok", "model": model, "dimensions": 768,
                                     "backend": "CPUExecutionProvider", "model_loaded": True})
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/embeddings":
                self.send_json(404, {"error": "not found"})
                return
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + key):
                self.send_json(401, {"error": "Invalid local client key"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8 * 1024 * 1024:
                    raise ValueError("Request body must be 1..8388608 bytes")
                body = json.loads(self.rfile.read(length))
                if body.get("model", model) != model:
                    raise ValueError("Unknown model; no substitutions are supported")
                texts = body.get("input")
                if isinstance(texts, str):
                    texts = [texts]
                if not isinstance(texts, list) or not texts or not all(isinstance(text, str) for text in texts):
                    raise ValueError("input must be a string or a nonempty list of strings")
                with embed_lock:
                    vectors = embedder.embed(texts)
                data = [{"object": "embedding", "index": index, "embedding": vector.tolist()}
                        for index, vector in enumerate(vectors)]
                self.send_json(200, {"object": "list", "model": model, "data": data,
                                     "usage": {"prompt_tokens": 0, "total_tokens": 0}})
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception:
                import traceback
                traceback.print_exc()
                self.send_json(500, {"error": "Embedded inference failed; see launcher/server logs."})
    return Handler


def serve_embedder() -> int:
    install_embedded_import_path()
    from fish_embedded.embedder import OnnxEmbedder
    key = resolve_key(os.environ.get("FISH_EMB_KEY"))
    if not key:
        raise SystemExit("Missing local sidecar client key")
    variant = os.environ.get("FISH_EMBEDDED_VARIANT", "int8")
    if variant != "int8":
        raise SystemExit(f"Unsupported embedded variant {variant!r}; int8 is required")
    embedder = OnnxEmbedder(model_dir=os.environ["FISH_EMBEDDED_MODEL_DIR"],
                            variant=variant, allow_download=False)
    handler = make_handler(embedder, key=key, model=os.environ["FISH_EMB_MODEL"])
    httpd = ThreadingHTTPServer(("127.0.0.1", int(os.environ["FISH_EMBEDDED_PORT"])), handler)
    httpd.daemon_threads = True
    def stop(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    print(f"Embedded int8 sidecar listening on 127.0.0.1:{httpd.server_port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
