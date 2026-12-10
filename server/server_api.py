#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大肥鱼评论识别 · HTTP 服务端。

端点
----
POST /v1/score   批量打分，body:
                 {"comments": [{"id","text","video_title","parent_text",
                                "parent_uname","level", ...}],
                  "use_level": bool, "apply_veto": bool}
                 响应 {"results": [{"id","p_fish","model"}], "warnings": [...]}
GET  /health     模型加载状态（不鉴权，供容器 healthcheck）

鉴权：X-API-Key 头，密钥来自环境变量 FISH_API_KEY（可指向文件）。
嵌入：服务端内调 new-api /embeddings，批 32、批间 200ms；key 来自 FISH_EMB_KEY。
模型：806 = fusion（无账号等级），807 = fusion + acc_level（use_level=true）。

只输出概率，不做判鱼/折叠建议。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # fish-detector/
sys.path.insert(0, str(ROOT))

import joblib  # noqa: E402

VERSION = "1.0.0"
DEFAULTS = {
    "api_base": "http://new-api:3000/v1",
    "embedding_model": "embeddinggemma-2:latest",
    "embedding_batch_size": 32,
    "embedding_batch_delay_ms": 200,
    "embedding_timeout_s": 60,
    "embedding_retries": 2,
    "embedding_cache_size": 4096,
    "model_806": "model/fusion806.joblib",
    "model_807": "model/fusion.joblib",
    "veto_rules_path": "model/veto_rules.json",
    "max_comments": 500,
    "max_body_chars": 600,
    "host": "0.0.0.0",
    "port": 8790,
}

ROW_FIELDS = {
    "id": None, "text": "", "uname": "", "sign": "", "level": 0, "verify": None,
    "vip": 0, "isReply": False, "like": 0, "ctime": 0, "video_title": "",
    "parent_text": "", "parent_uname": "", "src": "", "hint": {},
}


# ---------------------------------------------------------------------------
# 配置 / 密钥
# ---------------------------------------------------------------------------
def _resolve_secret(value: str | None) -> str | None:
    """环境变量既可直接是密钥，也可指向文件（docker secret）。"""
    if not value:
        return None
    p = Path(value)
    try:
        if p.is_file():
            txt = p.read_text(encoding="utf-8").strip()
            return txt or None
    except OSError:
        pass
    return value.strip() or None


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    cfg_path = Path(os.environ.get("FISH_CONFIG", HERE / "config.json"))
    if not cfg_path.exists():
        alt = HERE / "config.example.json"
        if alt.exists():
            cfg_path = alt
    if cfg_path.exists():
        cfg.update(json.loads(cfg_path.read_text(encoding="utf-8")))
        cfg["_config_path"] = str(cfg_path)
    else:
        cfg["_config_path"] = None

    env_map = {
        "FISH_API_BASE": ("api_base", str),
        "FISH_EMB_MODEL": ("embedding_model", str),
        "FISH_HOST": ("host", str),
        "FISH_PORT": ("port", int),
        "FISH_MODEL_806": ("model_806", str),
        "FISH_MODEL_807": ("model_807", str),
        "FISH_MAX_COMMENTS": ("max_comments", int),
    }
    for env, (key, cast) in env_map.items():
        if os.environ.get(env):
            cfg[key] = cast(os.environ[env])

    # 模型路径一律相对「包根目录」（Docker 里 /app，本地是 fish-detector/）
    base = ROOT
    for key in ("model_806", "model_807", "veto_rules_path"):
        p = Path(cfg[key])
        cfg["_" + key] = str(p if p.is_absolute() else (base / p).resolve())

    cfg["_emb_key"] = _resolve_secret(os.environ.get("FISH_EMB_KEY"))
    cfg["_api_key"] = _resolve_secret(os.environ.get("FISH_API_KEY"))
    return cfg


# ---------------------------------------------------------------------------
# 嵌入
# ---------------------------------------------------------------------------
class EmbeddingError(RuntimeError):
    pass


class EmbeddingClient:
    """new-api /embeddings 客户端：批 32、批间 200ms、重试、LRU 缓存。"""

    def __init__(self, cfg: dict):
        self.api_base = str(cfg["api_base"]).rstrip("/")
        self.model = cfg["embedding_model"]
        self.batch_size = max(1, int(cfg["embedding_batch_size"]))
        self.delay_s = max(0.0, float(cfg["embedding_batch_delay_ms"]) / 1000.0)
        self.timeout_s = int(cfg["embedding_timeout_s"])
        self.retries = max(0, int(cfg["embedding_retries"]))
        self.key = cfg.get("_emb_key")
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._cache_max = max(0, int(cfg.get("embedding_cache_size", 4096)))
        self._lock = threading.Lock()
        if not self.key:
            raise SystemExit("缺少嵌入 key：设置 FISH_EMB_KEY（可直接是 key 或 key 文件路径）")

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
    def _post(self, texts: list[str]) -> list[list[float]]:
        url = self.api_base + "/embeddings"
        payload = json.dumps({"model": self.model, "input": texts}).encode("utf-8")
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                req = urllib.request.Request(
                    url, data=payload,
                    headers={"Content-Type": "application/json",
                             "Authorization": "Bearer " + self.key},
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    data = json.load(resp)
                items = sorted(data["data"], key=lambda x: x["index"])
                if len(items) != len(texts):
                    raise RuntimeError(f"返回条数 {len(items)} != 请求 {len(texts)}")
                return [it["embedding"] for it in items]
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt < self.retries:
                    time.sleep(0.5 * (attempt + 1))
        raise EmbeddingError(f"embedding 请求失败（重试 {self.retries} 次）：{last_err}")

    # -- public ------------------------------------------------------------
    def embed(self, texts: list[str]) -> np.ndarray:
        """返回 L2 归一化后的 (n, 768) float64。"""
        vecs: list[np.ndarray | None] = [None] * len(texts)
        todo: list[int] = []
        for i, t in enumerate(texts):
            v = self._cache_get(self._cache_key(t))
            if v is None:
                todo.append(i)
            else:
                vecs[i] = v

        for start in range(0, len(todo), self.batch_size):
            idxs = todo[start:start + self.batch_size]
            batch = [texts[i] for i in idxs]
            out = self._post(batch)
            arr = np.asarray(out, dtype=np.float64)
            arr = l2_normalize(arr)
            for j, i in enumerate(idxs):
                vecs[i] = arr[j]
                self._cache_put(self._cache_key(texts[i]), arr[j])
            if start + self.batch_size < len(todo):
                time.sleep(self.delay_s)

        missing = [i for i, v in enumerate(vecs) if v is None]
        if missing:
            raise EmbeddingError(f"内部错误：{len(missing)} 条未拿到向量")
        return np.vstack(vecs)  # type: ignore[arg-type]

    def probe(self) -> dict:
        t0 = time.time()
        self.embed(["health"])
        return {"ok": True, "latency_ms": round((time.time() - t0) * 1000, 1)}


def l2_normalize(arr: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------
class ModelBundle:
    """统一 806 / 807 两种 bundle（sklearn scaler 或裸数组）。"""

    def __init__(self, path: str, tag: str):
        b = joblib.load(path)
        self.tag = tag
        self.path = path
        self.dim = int(b["dim"])
        self.tone_names = list(b["tone_names"])
        self.extra_names = list(b.get("extra_names") or [])
        self.names = self.tone_names + self.extra_names
        self.max_body_chars = int(b.get("max_body_chars", 600))
        self.clf = b["clf"]
        self.head = b.get("head", "lgb")
        if self.head != "lgb":
            raise SystemExit(f"只支持 lgb 头，{path} 是 {self.head}")
        if "scaler_e_mean" in b:            # fish-detector 包内的裸数组格式
            self.e_mean = np.asarray(b["scaler_e_mean"], dtype=np.float64)
            self.e_scale = np.asarray(b["scaler_e_scale"], dtype=np.float64)
            self.t_mean = np.asarray(b["scaler_t_mean"], dtype=np.float64)
            self.t_scale = np.asarray(b["scaler_t_scale"], dtype=np.float64)
        else:                               # sklearn StandardScaler 格式
            self.e_mean, self.e_scale = self._scaler_arrays(b["scaler_e"])
            self.t_mean, self.t_scale = self._scaler_arrays(b["scaler_t"])
        if self.e_mean.size != 768 or self.t_mean.size != self.dim - 768:
            raise SystemExit(f"scaler 维度不符：{self.e_mean.size}/{self.t_mean.size} vs {self.dim}")
        self.metrics = b.get("metrics", {})
        self.threshold = b.get("threshold_recommended")

    @staticmethod
    def _scaler_arrays(sc):
        if hasattr(sc, "mean_") and hasattr(sc, "scale_"):
            return (np.asarray(sc.mean_, dtype=np.float64),
                    np.asarray(sc.scale_, dtype=np.float64))
        return (np.asarray(sc["mean"], dtype=np.float64),
                np.asarray(sc["scale"], dtype=np.float64))

    def transform_e(self, E: np.ndarray) -> np.ndarray:
        return (E - self.e_mean) / self.e_scale

    def transform_t(self, T: np.ndarray) -> np.ndarray:
        return (T - self.t_mean) / self.t_scale

    def predict(self, E: np.ndarray, T: np.ndarray) -> np.ndarray:
        if T.shape[1] != len(self.names):
            raise RuntimeError(f"{self.tag}: tone 维度 {T.shape[1]} != {len(self.names)}")
        X = np.hstack([self.transform_t(T), self.transform_e(E)])
        if X.shape[1] != self.dim:
            raise RuntimeError(f"{self.tag}: 输入维度 {X.shape[1]} != {self.dim}")
        return np.asarray(self.clf.predict(X), dtype=np.float64)


def normalize_row(row: dict) -> dict:
    out = dict(ROW_FIELDS)
    if isinstance(row, dict):
        out.update(row)
    for k in ("text", "uname", "video_title", "parent_text", "parent_uname", "sign"):
        out[k] = str(out.get(k) or "")
    if not isinstance(out.get("hint"), dict):
        out["hint"] = {}
    # 原始请求里 level 是否缺失（normalize 后已填默认 0，必须提前记）
    out["_level_missing"] = not (isinstance(row, dict) and row.get("level") not in (None, ""))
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
        self.m806 = ModelBundle(cfg["_model_806"], "806")
        self.m807 = ModelBundle(cfg["_model_807"], "807")
        self.load_s = round(time.time() - t0, 2)
        self.emb = EmbeddingClient(cfg)
        self.veto = {}
        veto_path = cfg.get("_veto_rules_path")
        if veto_path and Path(veto_path).exists():
            self.veto = json.loads(Path(veto_path).read_text(encoding="utf-8"))
        self._probe_cache = {"ts": 0.0, "data": None}
        self._probe_lock = threading.Lock()
        self._tone_mod = None
        self._n_requests = 0
        self._req_lock = threading.Lock()
        self._predict_lock = threading.Lock()   # LightGBM Booster 推理串行化，避免并发不确定性

    # -- tone --------------------------------------------------------------
    def _tone(self, rows: list[dict], names: list[str]) -> np.ndarray:
        if self._tone_mod is None:
            import tone_features as TF  # 延迟导入，只有用到才需要
            self._tone_mod = TF
        TF = self._tone_mod
        feats = [TF.extract(r) for r in rows]
        missing = [n for n in names if n not in feats[0]]
        if missing:
            raise RuntimeError(f"tone 特征缺失：{missing[:5]}")
        return np.asarray([[f[n] for n in names] for f in feats], dtype=np.float64)

    def _tone_for(self, bundle: ModelBundle, rows: list[dict]) -> np.ndarray:
        T = self._tone(rows, bundle.tone_names)
        if bundle.extra_names:
            # 请求字段名 → 特征名（acc_level 来自 level）
            src = {"acc_level": "level"}
            extra = np.asarray([[float(row.get(src.get(name, name)) or 0)
                                 for name in bundle.extra_names] for row in rows],
                               dtype=np.float64)
            T = np.hstack([T, extra])
        return T

    # -- score -------------------------------------------------------------
    def score(self, rows: list[dict], use_level: bool, apply_veto: bool = False) -> dict:
        bundle = self.m807 if use_level else self.m806
        warnings: list[str] = []
        if use_level:
            missing = [r for r in rows if r.get("_level_missing")]
            if missing:
                warnings.append(
                    f"{len(missing)}/{len(rows)} 条缺少 level，已按 0 处理（807 模型的 acc_level 特征）")

        texts = [render_text(r, bundle.max_body_chars) for r in rows]
        t0 = time.time()
        E = self.emb.embed(texts)
        t_emb = time.time() - t0
        T = self._tone_for(bundle, rows)
        with self._predict_lock:
            p = bundle.predict(E, T)
        if apply_veto:
            p = self.apply_veto(p, rows)
        return {
            "results": [{"id": r.get("id"), "p_fish": round(float(x), 6), "model": bundle.tag}
                        for r, x in zip(rows, p)],
            "warnings": warnings,
            "_timing": {"embed_ms": round(t_emb * 1000, 1),
                        "total_ms": round((time.time() - t0) * 1000, 1)},
        }

    def apply_veto(self, p: np.ndarray, rows: list[dict]) -> np.ndarray:
        veto = self.veto
        if not veto.get("enabled") or not veto.get("selected_rule"):
            return p
        rule = veto.get("rules", {}).get(veto["selected_rule"])
        if not rule or not rule.get("enabled", True):
            return p
        TF = self._tone_mod
        if TF is None:
            import tone_features as TF  # type: ignore
            self._tone_mod = TF
        trigger = float(rule["trigger_p"])
        level_min = int(rule.get("acc_level_min", 0))
        name_len_min = int(rule.get("name_len_min", 0))
        name_all_zero = list(rule.get("name_all_zero", []))
        mult = float(rule.get("veto_multiplier", 1.0))
        out = p.copy()
        for i, row in enumerate(rows):
            if out[i] < trigger:
                continue
            f = TF.extract(row)
            if int(f.get("acc_level", 0)) < level_min:
                continue
            if int(f.get("name_len", 0)) < name_len_min:
                continue
            if any(int(f.get(k, 0)) != 0 for k in name_all_zero):
                continue
            out[i] = out[i] * mult
        return out

    def health(self, deep: bool = False) -> dict:
        data = {
            "status": "ok",
            "version": VERSION,
            "uptime_s": round(time.time() - self.started, 1),
            "models": {
                "806": {"loaded": True, "dim": self.m806.dim, "path": self.m806.path,
                        "tone_features": len(self.m806.names), "threshold": self.m806.threshold},
                "807": {"loaded": True, "dim": self.m807.dim, "path": self.m807.path,
                        "tone_features": len(self.m807.names), "threshold": self.m807.threshold},
            },
            "load_s": self.load_s,
            "embedding": {"api_base": self.emb.api_base, "model": self.emb.model,
                          "batch_size": self.emb.batch_size,
                          "batch_delay_ms": int(self.emb.delay_s * 1000),
                          "cache_entries": len(self.emb._cache)},
            "veto": {"loaded": bool(self.veto), "selected": self.veto.get("selected_rule")},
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
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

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

        use_level = bool(body.get("use_level", False))
        apply_veto = bool(body.get("apply_veto", False))
        try:
            t0 = time.time()
            out = SERVICE.score(rows, use_level=use_level, apply_veto=apply_veto)  # type: ignore[union-attr]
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
    CFG = load_config()
    if not CFG.get("_api_key"):
        raise SystemExit("缺少服务密钥：设置 FISH_API_KEY（可直接是 key 或 key 文件路径）")
    SERVICE = FishService(CFG)
    host, port = CFG["host"], int(CFG["port"])
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    print(f"fish-detector server {VERSION} listening on {host}:{port}", flush=True)
    print(f"  config      : {CFG.get('_config_path')}", flush=True)
    print(f"  806 model   : {CFG['_model_806']}", flush=True)
    print(f"  807 model   : {CFG['_model_807']}", flush=True)
    print(f"  embedding   : {CFG['api_base']} / {CFG['embedding_model']}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
