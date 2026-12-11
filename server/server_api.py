#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大肥鱼评论识别 · HTTP 服务端（纯语义单模型）。

端点
----
POST /v1/score   批量打分，body:
                 {"comments": [{"id", "text", ...}, ...]}
                 响应 {"results": [{"id", "p_fish", "model"}], "warnings": []}
GET  /health     模型加载状态（不鉴权，供容器 healthcheck）

模型：`model/semantic_lgb.json`（gemma_bare 768 维向量 → LGB 31/300，纯 numpy 树）。
无 use_level / apply_veto / tone / 昵称 / 等级特征；旧参数会返回 400。

鉴权：X-API-Key 头，密钥来自环境变量 FISH_API_KEY（可指向文件）。
嵌入：服务端调用 OpenAI-compatible /embeddings；provider 由配置显式选择。

只输出概率，不做判鱼/折叠建议。
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import signal
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # fish-detector/
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "embedded"))

from fish_embedded.trees import TreeEnsemble  # noqa: E402  # pyright: ignore[reportMissingImports]

VERSION = "2.0.0"
CLASSIFIER_EMBEDDING_MODEL = "embeddinggemma-2:latest"
CLASSIFIER_EMBEDDING_CONVENTION = "gemma_bare"
CLASSIFIER_EMBEDDING_DIM = 768
CLASSIFIER_MAX_BODY_CHARS = 600
DEFAULTS = {
    "embedding_provider": "openai",
    "api_base": "http://new-api:3000/v1",
    "embedding_model": CLASSIFIER_EMBEDDING_MODEL,
    "embedding_batch_size": 32,
    "embedding_batch_delay_ms": 200,
    "embedding_timeout_s": 60,
    "embedding_retries": 2,
    "embedding_cache_size": 4096,
    "model_path": "model/semantic_lgb.json",
    "max_comments": 500,
    "max_body_chars": 600,
    "host": "0.0.0.0",
    "port": 8790,
}

ROW_FIELDS = {"id": None, "text": ""}


# ---------------------------------------------------------------------------
# 配置 / 密钥
# ---------------------------------------------------------------------------
def _resolve_secret(value: str | None, name: str) -> str | None:
    """环境变量既可直接是密钥，也可指向文件（docker secret）。"""
    if not value:
        return None
    p = Path(value).expanduser()
    try:
        if p.is_file() or value.startswith(("/", "~/", "./", "../")):
            txt = p.read_text(encoding="utf-8").strip()
            return txt or None
    except (OSError, UnicodeError) as exc:
        raise ConfigurationError(f"{name} key file cannot be read ({type(exc).__name__})") from None
    return value.strip() or None


class ConfigurationError(ValueError):
    """A startup configuration value is missing or invalid."""


def _validate_config(cfg: dict) -> None:
    provider = cfg.get("embedding_provider")
    if provider not in ("openai", "ollama"):
        raise ConfigurationError("embedding_provider must be 'openai' or 'ollama'")

    api_base = cfg.get("api_base")
    if not isinstance(api_base, str) or not api_base.strip():
        raise ConfigurationError("api_base must be a non-empty HTTP(S) URL")
    api_base = api_base.strip()
    try:
        parsed = urlsplit(api_base)
        # Accessing .port also validates malformed port numbers.
        parsed_port = parsed.port
    except ValueError:
        raise ConfigurationError("api_base must be a valid HTTP(S) URL") from None
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname
            or any(ch.isspace() for ch in api_base)
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        raise ConfigurationError(
            "api_base must be an HTTP(S) URL without credentials, query, or fragment")
    if parsed_port == 0:
        raise ConfigurationError("api_base port must be between 1 and 65535")
    if provider == "ollama" and not parsed.path.endswith("/v1"):
        raise ConfigurationError("ollama api_base must explicitly end with /v1")
    cfg["api_base"] = api_base

    model = cfg.get("embedding_model")
    if not isinstance(model, str) or not model.strip():
        raise ConfigurationError("embedding_model must be a non-empty model tag")
    if provider == "ollama" and model != CLASSIFIER_EMBEDDING_MODEL:
        raise ConfigurationError(
            f"ollama requires embedding_model={CLASSIFIER_EMBEDDING_MODEL!r} for this classifier")

    model_path = cfg.get("_model_path")
    if not model_path or not Path(model_path).is_file():
        raise ConfigurationError("model_path must point to an existing classifier bundle file")

    if not cfg.get("_api_key"):
        raise ConfigurationError("missing FISH_API_KEY (service API key)")
    if provider == "openai" and not cfg.get("_emb_key"):
        raise ConfigurationError("missing FISH_EMB_KEY for the openai embedding provider")
    for name, key in (("FISH_API_KEY", "_api_key"), ("FISH_EMB_KEY", "_emb_key")):
        if cfg.get(key) and (not cfg[key].isascii() or any(ord(ch) < 32 or ord(ch) == 127
                                                        for ch in cfg[key])):
            raise ConfigurationError(f"{name} must contain printable ASCII characters")

    for name, minimum in (("embedding_batch_size", 1), ("embedding_timeout_s", 1),
                          ("max_comments", 1)):
        try:
            value = int(cfg[name])
        except (KeyError, TypeError, ValueError):
            raise ConfigurationError(f"{name} must be an integer >= {minimum}") from None
        if value < minimum:
            raise ConfigurationError(f"{name} must be an integer >= {minimum}")
    for name, minimum in (("embedding_retries", 0), ("embedding_cache_size", 0),
                          ("embedding_batch_delay_ms", 0)):
        try:
            value = int(cfg[name])
        except (KeyError, TypeError, ValueError):
            raise ConfigurationError(f"{name} must be an integer >= {minimum}") from None
        if value < minimum:
            raise ConfigurationError(f"{name} must be an integer >= {minimum}")
    if not isinstance(cfg.get("host"), str) or not cfg["host"].strip():
        raise ConfigurationError("host must be a non-empty string")
    try:
        port = int(cfg["port"])
    except (KeyError, TypeError, ValueError):
        raise ConfigurationError("port must be an integer from 1 to 65535") from None
    if not 1 <= port <= 65535:
        raise ConfigurationError("port must be an integer from 1 to 65535")


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    cfg_path = Path(os.environ.get("FISH_CONFIG", HERE / "config.json"))
    if not cfg_path.exists():
        alt = HERE / "config.example.json"
        if alt.exists():
            cfg_path = alt
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ConfigurationError(
                f"cannot read configuration file {cfg_path}: {type(exc).__name__}") from None
        if not isinstance(loaded, dict):
            raise ConfigurationError("configuration file root must be a JSON object")
        cfg.update(loaded)
        cfg["_config_path"] = str(cfg_path)
    else:
        cfg["_config_path"] = None

    env_map = {
        "FISH_EMB_PROVIDER": ("embedding_provider", str),
        "FISH_API_BASE": ("api_base", str),
        "FISH_EMB_MODEL": ("embedding_model", str),
        "FISH_HOST": ("host", str),
        "FISH_PORT": ("port", int),
        "FISH_MODEL_PATH": ("model_path", str),
        "FISH_MAX_COMMENTS": ("max_comments", int),
    }
    for env, (key, cast) in env_map.items():
        if env in os.environ and (env == "FISH_EMB_PROVIDER" or os.environ[env]):
            try:
                cfg[key] = cast(os.environ[env])
            except (TypeError, ValueError):
                raise ConfigurationError(f"{env} has an invalid value") from None

    if not isinstance(cfg.get("model_path"), str) or not cfg["model_path"].strip():
        raise ConfigurationError("model_path must be a non-empty path")
    p = Path(cfg["model_path"]).expanduser()
    cfg["_model_path"] = str(p if p.is_absolute() else (ROOT / p).resolve())

    cfg["_emb_key"] = _resolve_secret(os.environ.get("FISH_EMB_KEY"), "FISH_EMB_KEY")
    cfg["_api_key"] = _resolve_secret(os.environ.get("FISH_API_KEY"), "FISH_API_KEY")
    _validate_config(cfg)
    return cfg


# ---------------------------------------------------------------------------
# 嵌入
# ---------------------------------------------------------------------------
class EmbeddingError(RuntimeError):
    pass


class EmbeddingProtocolError(EmbeddingError):
    pass


class EmbeddingClient:
    """OpenAI-compatible /embeddings client with retries and an LRU cache."""

    def __init__(self, cfg: dict):
        self.api_base = str(cfg["api_base"]).rstrip("/")
        self.provider = cfg["embedding_provider"]
        self.model = cfg["embedding_model"]
        self.batch_size = max(1, int(cfg["embedding_batch_size"]))
        self.delay_s = max(0.0, float(cfg["embedding_batch_delay_ms"]) / 1000.0)
        self.timeout_s = int(cfg["embedding_timeout_s"])
        self.retries = max(0, int(cfg["embedding_retries"]))
        self.key = cfg.get("_emb_key")
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._cache_max = max(0, int(cfg.get("embedding_cache_size", 4096)))
        self._lock = threading.Lock()
        if self.provider == "openai" and not self.key:
            raise ConfigurationError("missing FISH_EMB_KEY for the openai embedding provider")

    # -- cache -------------------------------------------------------------
    def _cache_key(self, text: str) -> str:
        return hashlib.sha1((self.model + "\x00" + text).encode("utf-8")).hexdigest()

    def _cache_get(self, key: str):
        with self._lock:
            v = self._cache.get(key)
            if v is not None:
                self._cache.move_to_end(key)
            return v

    def _cache_put(self, key: str, vec: np.ndarray) -> None:
        if self._cache_max <= 0:
            return
        with self._lock:
            self._cache[key] = vec
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_max:
                self._cache.popitem(last=False)

    # -- http --------------------------------------------------------------
    def _post(self, texts: list[str]) -> np.ndarray:
        url = self.api_base + "/embeddings"
        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                headers = {"Content-Type": "application/json"}
                if self.key:
                    headers["Authorization"] = "Bearer " + self.key
                req = urllib.request.Request(
                    url, data=payload,
                    headers=headers,
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw = resp.read()
                try:
                    data = json.loads(raw)
                    items = data["data"]
                    if not isinstance(items, list) or len(items) != len(texts):
                        raise ValueError("embedding count mismatch")
                    indexed = []
                    seen = set()
                    for item in items:
                        if not isinstance(item, dict):
                            raise ValueError("embedding item is not an object")
                        index = item["index"]
                        if isinstance(index, bool) or not isinstance(index, int):
                            raise ValueError("embedding index is invalid")
                        if index < 0 or index >= len(texts) or index in seen:
                            raise ValueError("embedding index is out of range or duplicated")
                        seen.add(index)
                        indexed.append((index, item["embedding"]))
                    if seen != set(range(len(texts))):
                        raise ValueError("embedding index set is incomplete")
                    indexed.sort(key=lambda item: item[0])
                    vectors = [vector for _, vector in indexed]
                    arr = np.asarray(vectors, dtype=np.float64)
                except (KeyError, TypeError, ValueError, UnicodeError, OverflowError,
                        json.JSONDecodeError):
                    raise EmbeddingProtocolError("embedding upstream returned an invalid response") from None
                if arr.shape != (len(texts), CLASSIFIER_EMBEDDING_DIM):
                    raise EmbeddingProtocolError(
                        f"embedding upstream returned shape {arr.shape}; expected ({len(texts)}, {CLASSIFIER_EMBEDDING_DIM})")
                if not np.isfinite(arr).all():
                    raise EmbeddingProtocolError("embedding upstream returned non-finite values")
                return arr
            except urllib.error.HTTPError as exc:
                last_err = EmbeddingError(f"embedding upstream HTTP error (status {exc.code})")
            except http.client.IncompleteRead:
                last_err = EmbeddingError("embedding upstream response was truncated")
            except http.client.HTTPException:
                last_err = EmbeddingError("embedding upstream HTTP transport error")
            except (socket.timeout, TimeoutError) as exc:
                last_err = EmbeddingError("embedding upstream timed out")
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                    last_err = EmbeddingError("embedding upstream timed out")
                else:
                    last_err = EmbeddingError("embedding upstream network error")
            except (ConnectionError, OSError) as exc:
                if isinstance(exc, (socket.timeout, TimeoutError)):
                    last_err = EmbeddingError("embedding upstream timed out")
                else:
                    last_err = EmbeddingError("embedding upstream network error")
            except EmbeddingProtocolError:
                raise
            except Exception:
                raise EmbeddingProtocolError("embedding upstream returned an invalid response") from None
            if attempt < self.retries:
                time.sleep(0.5 * (attempt + 1))
        raise EmbeddingError(f"{last_err} after {self.retries} retries") from None

    # -- public ------------------------------------------------------------
    def embed(self, texts: list[str], *, use_cache: bool = True) -> np.ndarray:
        """返回 L2 归一化后的 (n, 768) float64。"""
        vecs: list[np.ndarray | None] = [None] * len(texts)
        todo: list[int] = []
        for i, t in enumerate(texts):
            v = self._cache_get(self._cache_key(t)) if use_cache else None
            if v is None:
                todo.append(i)
            else:
                vecs[i] = v

        for start in range(0, len(todo), self.batch_size):
            idxs = todo[start:start + self.batch_size]
            batch = [texts[i] for i in idxs]
            arr = self._post(batch)
            arr = l2_normalize(arr)
            for j, i in enumerate(idxs):
                vecs[i] = arr[j]
                if use_cache:
                    self._cache_put(self._cache_key(texts[i]), arr[j])
            if start + self.batch_size < len(todo):
                time.sleep(self.delay_s)

        missing = [i for i, v in enumerate(vecs) if v is None]
        if missing:
            raise EmbeddingError(f"内部错误：{len(missing)} 条未拿到向量")
        return np.vstack(vecs)  # type: ignore[arg-type]

    def probe(self) -> dict:
        t0 = time.time()
        # A readiness probe must reach the upstream even if "health" is cached.
        self.embed(["health"], use_cache=False)
        return {"ok": True, "latency_ms": round((time.time() - t0) * 1000, 1)}


def l2_normalize(arr: np.ndarray) -> np.ndarray:
    # The classifier bundle requires every input row to be an L2 unit vector.
    if np.any(np.all(arr == 0, axis=1)):
        raise EmbeddingProtocolError("embedding upstream returned a zero vector")
    # Keep normal-range arithmetic unchanged; rescale only overflow/underflow rows.
    with np.errstate(over="ignore", under="ignore"):
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
    unstable = (~np.isfinite(norms[:, 0])
                | (norms[:, 0] < np.sqrt(np.finfo(np.float64).tiny)))
    norms[norms == 0] = 1.0
    result = arr / norms
    if unstable.any():
        rows = arr[unstable]
        scales = np.max(np.abs(rows), axis=1, keepdims=True)
        scales[scales == 0] = 1.0  # Preserve the existing zero-vector contract.
        scaled = rows / scales
        scaled_norms = np.linalg.norm(scaled, axis=1, keepdims=True)
        scaled_norms[scaled_norms == 0] = 1.0
        result[unstable] = scaled / scaled_norms
    return result


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------
class SemanticModel:
    """纯语义 LGB：树 JSON + 元数据，numpy 推理。"""

    def __init__(self, path: str):
        self.path = path
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("bundle root must be an object")
            self.trees = TreeEnsemble.from_dict(d)
            self.meta = dict(d.get("meta") or {})
            self.thresholds = dict(d.get("thresholds") or {})
            self.metrics = dict(d.get("metrics") or {})
            self.dim = self.trees.n_features
            bundle_max_body_chars = int(self.meta.get("max_body_chars", CLASSIFIER_MAX_BODY_CHARS))
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError,
                OverflowError) as exc:
            raise ConfigurationError(
                f"cannot load a valid classifier bundle from {path}: {type(exc).__name__}") from None
        self.embedding_model = self.meta.get("emb_model")
        self.embedding_convention = self.meta.get("emb_convention")
        if self.meta.get("l2") is not True:
            raise ConfigurationError("classifier bundle meta.l2 must be true")
        for field in ("dim", "n_features"):
            if field in self.meta and self.meta[field] != CLASSIFIER_EMBEDDING_DIM:
                raise ConfigurationError(
                    f"classifier bundle meta.{field} must be {CLASSIFIER_EMBEDDING_DIM}")
        if self.dim != CLASSIFIER_EMBEDDING_DIM:
            raise ConfigurationError(
                f"classifier bundle dimension {self.dim} != {CLASSIFIER_EMBEDDING_DIM}")
        if self.embedding_model != CLASSIFIER_EMBEDDING_MODEL:
            raise ConfigurationError("classifier bundle embedding model metadata is not the supported canonical tag")
        if self.embedding_convention != CLASSIFIER_EMBEDDING_CONVENTION:
            raise ConfigurationError("classifier bundle embedding convention is not gemma_bare")
        if bundle_max_body_chars != CLASSIFIER_MAX_BODY_CHARS:
            raise ConfigurationError(
                f"classifier bundle max_body_chars {bundle_max_body_chars} != {CLASSIFIER_MAX_BODY_CHARS}")
        self.max_body_chars = CLASSIFIER_MAX_BODY_CHARS
        self.tag = "semantic_lgb"

    def predict(self, E: np.ndarray) -> np.ndarray:
        if E.ndim != 2 or E.shape[1] != self.dim:
            raise RuntimeError(f"输入维度 {E.shape} != {self.dim}")
        return self.trees.predict(E)


def normalize_row(row: dict) -> dict:
    out = dict(ROW_FIELDS)
    if isinstance(row, dict):
        out.update(row)
    out["text"] = str(out.get("text") or "")
    return out


def render_text(row: dict, max_body_chars: int = 600) -> str:
    # 与训练侧 ET.render(gemma_bare) 一致：strip 后截断 600 字
    return (row.get("text") or "").strip()[:max_body_chars]


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------
class FishService:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.started = time.time()
        t0 = time.time()
        self.model = SemanticModel(cfg["_model_path"])
        self.load_s = round(time.time() - t0, 2)
        if cfg["embedding_provider"] == "ollama" and self.model.embedding_model != cfg["embedding_model"]:
            raise ConfigurationError("ollama embedding_model does not match classifier bundle metadata")
        self.model_matches_bundle = self.model.embedding_model == cfg["embedding_model"]
        self.emb = EmbeddingClient(cfg)
        self._probe_cache = {"ts": 0.0, "data": None}
        self._probe_lock = threading.Lock()
        self._n_requests = 0
        self._req_lock = threading.Lock()
        self._predict_lock = threading.Lock()

    # -- score -------------------------------------------------------------
    def score(self, rows: list[dict]) -> dict:
        texts = [render_text(r, self.model.max_body_chars) for r in rows]
        t0 = time.time()
        E = self.emb.embed(texts)
        t_emb = time.time() - t0
        with self._predict_lock:
            p = self.model.predict(E)
        return {
            "results": [{"id": r.get("id"), "p_fish": round(float(x), 6),
                         "model": self.model.tag}
                        for r, x in zip(rows, p)],
            "warnings": [],
            "_timing": {"embed_ms": round(t_emb * 1000, 1),
                        "total_ms": round((time.time() - t0) * 1000, 1)},
        }

    def health(self, deep: bool = False) -> dict:
        data = {
            "status": "ok",
            "version": VERSION,
            "uptime_s": round(time.time() - self.started, 1),
            "model": {
                "loaded": True, "tag": self.model.tag, "dim": self.model.dim,
                "trees": self.model.trees.n_trees, "max_depth": self.model.trees.max_depth,
                "path": self.model.path,
                "threshold_recommended": self.model.meta.get("threshold_recommended"),
            },
            "load_s": self.load_s,
            "embedding": {"provider": self.emb.provider,
                          "api_base": self.emb.api_base, "model": self.emb.model,
                          "bundle_model": self.model.embedding_model,
                          "model_matches_bundle": self.model_matches_bundle,
                          "feature_convention": self.model.embedding_convention,
                          "batch_size": self.emb.batch_size,
                          "batch_delay_ms": int(self.emb.delay_s * 1000),
                          "cache_entries": len(self.emb._cache)},
            "requests": self._n_requests,
        }
        if deep:
            with self._probe_lock:
                now = time.time()
                if self._probe_cache["data"] is None or now - self._probe_cache["ts"] > 30:
                    try:
                        self._probe_cache = {"ts": now, "data": self.emb.probe()}
                    except Exception as exc:  # noqa: BLE001
                        self._probe_cache = {"ts": now,
                                             "data": {"ok": False, "error": str(exc)}}
                data["embedding_probe"] = self._probe_cache["data"]
                if not self._probe_cache["data"].get("ok"):
                    data["status"] = "degraded"
        return data


SERVICE: FishService | None = None
CFG: dict = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FishDetector/" + VERSION

    # -- helpers -----------------------------------------------------------
    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _err(self, code: int, msg: str) -> None:
        # 出错即关连接：避免未读的请求体被当成下一个请求解析
        self.close_connection = True
        body = json.dumps({"error": msg}, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _auth_ok(self) -> bool:
        want = CFG.get("_api_key")
        if not want:
            self._err(500, "服务端未配置 FISH_API_KEY，拒绝服务")
            return False
        got = self.headers.get("X-API-Key") or ""
        if not hmac.compare_digest(got, want):
            self._err(401, "X-API-Key 无效")
            return False
        return True

    def log_message(self, fmt, *args):  # 精简访问日志
        # Do not write query strings (which may contain credentials) to access logs.
        path = urlsplit(self.path).path
        sys.stderr.write("[%s] %s %s\n" %
                         (time.strftime("%H:%M:%S"), self.command, path))

    # -- routes ------------------------------------------------------------
    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/health":
            deep = "deep=1" in self.path
            try:
                self._send(200, SERVICE.health(deep=deep))  # type: ignore[union-attr]
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"status": "error", "error": str(exc)})
            return
        if path == "/":
            self._send(200, {"name": "fish-detector", "version": VERSION,
                             "model": "semantic_lgb",
                             "endpoints": ["POST /v1/score", "GET /health"]})
            return
        self._err(404, "not found")

    def do_POST(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path != "/v1/score":
            self._err(404, "not found")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._err(400, "Content-Length 非法")
            return
        if length <= 0:
            self._err(400, "请求体为空")
            return
        if length > 8 * 1024 * 1024:
            self._err(413, "请求体超过 8MB")
            return
        # 先读完请求体再鉴权：HTTP/1.1 keep-alive 下提前返回会把剩余字节当成下一个请求
        raw = self.rfile.read(length)
        if not self._auth_ok():
            return
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            self._err(400, "请求体不是合法 JSON")
            return
        if not isinstance(body, dict):
            self._err(400, "请求体必须是 JSON 对象")
            return
        for legacy in ("use_level", "apply_veto"):
            if legacy in body:
                self._err(400, f"{legacy} 已移除：纯语义单模型不接受该参数"
                               f"（等级/veto 特征已下线）")
                return
        comments = body.get("comments")
        if not isinstance(comments, list) or not comments:
            self._err(400, "comments 必须是非空数组")
            return
        if len(comments) > int(CFG["max_comments"]):
            self._err(413, f"comments 超过上限 {CFG['max_comments']}")
            return
        rows = []
        for i, c in enumerate(comments):
            if not isinstance(c, dict):
                self._err(400, f"comments[{i}] 不是对象")
                return
            row = normalize_row(c)
            if row.get("id") is None:
                row["id"] = f"idx-{i}"
            rows.append(row)

        try:
            t0 = time.time()
            out = SERVICE.score(rows)  # type: ignore[union-attr]
            out["_timing"]["server_ms"] = round((time.time() - t0) * 1000, 1)
            with SERVICE._req_lock:  # type: ignore[union-attr]
                SERVICE._n_requests += 1  # type: ignore[union-attr]
            self._send(200, out)
        except EmbeddingError as exc:
            self._err(502, str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._err(500, f"内部错误：{exc}")


def main() -> None:
    global SERVICE, CFG
    try:
        CFG = load_config()
        SERVICE = FishService(CFG)
    except (ConfigurationError, ValueError, OSError) as exc:
        raise SystemExit(f"startup failed: {exc}") from None
    if not SERVICE.model_matches_bundle:
        print(
            "WARNING: configured embedding model "
            f"{CFG['embedding_model']!r} does not match classifier bundle metadata "
            f"{SERVICE.model.embedding_model!r}",
            file=sys.stderr, flush=True)
    host, port = CFG["host"], int(CFG["port"])
    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        raise SystemExit(f"startup failed: cannot bind HTTP server ({type(exc).__name__})") from None
    httpd.daemon_threads = True
    print(f"fish-detector server {VERSION} listening on {host}:{port}", flush=True)
    print(f"  config      : {CFG.get('_config_path')}", flush=True)
    print(f"  model       : {CFG['_model_path']} "
          f"({SERVICE.model.trees.n_trees} trees)", flush=True)
    print(f"  embedding   : {CFG['embedding_provider']} / {CFG['api_base']}", flush=True)

    def stop_server(signum, _frame):
        # shutdown() waits for serve_forever and must run outside its main thread.
        threading.Thread(target=httpd.shutdown, name="server-shutdown", daemon=True).start()

    signal.signal(signal.SIGTERM, stop_server)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
