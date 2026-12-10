#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大肥鱼评论打分器（独立部署包 · 纯语义模型）。

输入：单条评论 JSON，或 JSONL 批量（至少需要 text 字段）。
输出：{"id": ..., "p_fish": ...}，只输出概率，不做判鱼/折叠/放行建议。

内部：gemma_bare 768 维评论向量（new-api /embeddings）→ LightGBM 树（纯 numpy）→ p。
默认生产头 `model/semantic_lgb.json`（LGB 31/300）；可选 `--head svc` 使用
校准 SVC C=2 高精度头 `model/semantic_svc.joblib`（需 scikit-learn）。
无 tone / acc_level / 昵称 / bagu / veto。

API key 从环境变量 FISH_EMB_KEY 或 ~/.emb-api-key 读取，绝不写进包内。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent

# 树推理复用 embedded 包的实现；未安装 fish_embedded 时用包内 embedded/ 目录。
try:
    from fish_embedded.trees import TreeEnsemble
except ImportError:  # pragma: no cover - 开发态仓库布局
    sys.path.insert(0, str(HERE / "embedded"))
    from fish_embedded.trees import TreeEnsemble


# --------------------------------------------------------------------------
# 配置 / key
# --------------------------------------------------------------------------
def load_config(path: str) -> dict:
    p = Path(path).resolve()
    cfg = json.loads(p.read_text(encoding="utf-8"))
    base = p.parent
    cfg["_model_path"] = str((base / cfg["model_path"]).resolve())
    if cfg.get("svc_model_path"):
        cfg["_svc_model_path"] = str((base / cfg["svc_model_path"]).resolve())
    return cfg


def read_api_key() -> str:
    key = (os.environ.get("FISH_EMB_KEY") or "").strip()
    if key:
        return key
    home_key = Path.home() / ".emb-api-key"
    if home_key.exists():
        key = home_key.read_text(encoding="utf-8").strip()
        if key:
            return key
    raise SystemExit(
        "缺少 API key：请设置环境变量 FISH_EMB_KEY，或把 key 写入 ~/.emb-api-key"
        "（chmod 600）。key 不会写进本包。"
    )


# --------------------------------------------------------------------------
# 输入
# --------------------------------------------------------------------------
def normalize_row(row: dict) -> dict:
    out = {"id": None, "text": ""}
    if isinstance(row, dict):
        out.update(row)
    out["text"] = str(out.get("text") or "")
    return out


def parse_input(text: str) -> tuple[list[dict], str]:
    """返回 (rows, mode)，mode ∈ {'single','array','jsonl'}。"""
    text = text.strip()
    if not text:
        raise SystemExit("输入为空")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        rows = []
        for ln in text.splitlines():
            ln = ln.strip()
            if ln:
                rows.append(json.loads(ln))
        return [normalize_row(r) for r in rows], "jsonl"
    if isinstance(obj, dict):
        return [normalize_row(obj)], "single"
    if isinstance(obj, list):
        return [normalize_row(r) for r in obj], "array"
    raise SystemExit("输入必须是 JSON 对象、JSON 数组或 JSONL")


# --------------------------------------------------------------------------
# 嵌入
# --------------------------------------------------------------------------
def post_embeddings(api_base: str, model: str, texts: list[str],
                    timeout: int = 120, retries: int = 1) -> list[list[float]]:
    url = api_base.rstrip("/") + "/embeddings"
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    key = read_api_key()
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url, data=payload,
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + key},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
            items = sorted(data["data"], key=lambda x: x["index"])
            if len(items) != len(texts):
                raise RuntimeError(f"返回条数 {len(items)} != 请求 {len(texts)}")
            return [it["embedding"] for it in items]
        except Exception as exc:  # noqa: BLE001 - 网络错误统一重试一次
            last_err = exc
            if attempt < retries:
                time.sleep(1.0)
    raise RuntimeError(f"embedding 请求失败（已重试 {retries} 次）：{last_err}")


def l2_normalize(arr: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


# --------------------------------------------------------------------------
# 模型头
# --------------------------------------------------------------------------
class LgbHead:
    """纯语义 LGB：bundle = 树 JSON + 特征/阈值元数据。"""

    def __init__(self, path: str):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.trees = TreeEnsemble.from_dict(d)
        self.meta = dict(d.get("meta") or {})
        self.thresholds = dict(d.get("thresholds") or {})
        if self.trees.n_features != 768:
            raise SystemExit(f"树维度 {self.trees.n_features} != 768")
        self.max_body_chars = int(self.meta.get("max_body_chars", 600))
        self.tag = "semantic_lgb"

    def predict(self, E: np.ndarray) -> np.ndarray:
        return self.trees.predict(E)


class SvcHead:
    """校准 SVC C=2 备份头（可选，需要 scikit-learn + joblib）。"""

    def __init__(self, path: str):
        import joblib

        b = joblib.load(path)
        if b.get("dim") != 768:
            raise SystemExit(f"SVC bundle 维度 {b.get('dim')} != 768")
        self.clf = b["clf"]
        self.meta = {"emb_model": b.get("emb_model") or "",
                     "max_body_chars": int(b.get("max_body_chars", 600))}
        self.thresholds = {}
        self.max_body_chars = int(self.meta["max_body_chars"])
        self.tag = "semantic_svc"

    def predict(self, E: np.ndarray) -> np.ndarray:
        return np.asarray(self.clf.predict_proba(E)[:, 1], dtype=np.float64)


def load_head(cfg: dict, head: str):
    if head == "svc":
        if not cfg.get("_svc_model_path"):
            raise SystemExit("config 缺少 svc_model_path")
        return SvcHead(cfg["_svc_model_path"])
    if head != "lgb":
        raise SystemExit(f"未知 head：{head}（可选 lgb / svc）")
    return LgbHead(cfg["_model_path"])


# --------------------------------------------------------------------------
# 打分
# --------------------------------------------------------------------------
def predict(rows: list[dict], cfg: dict, head) -> np.ndarray:
    texts = [(r.get("text") or "").strip()[: head.max_body_chars] for r in rows]
    model = cfg.get("embedding_model") or head.meta.get("emb_model")
    bs = max(1, int(cfg.get("embedding_batch_size", 32)))
    timeout = int(cfg.get("timeout_s", 120))
    chunks: list[list[float]] = []
    for i in range(0, len(texts), bs):
        chunks.extend(post_embeddings(cfg["api_base"], model, texts[i:i + bs], timeout))
        if i + bs < len(texts):
            time.sleep(0.2)
    E = l2_normalize(np.asarray(chunks, dtype=np.float64))
    return np.asarray(head.predict(E), dtype=np.float64)


def main() -> None:
    ap = argparse.ArgumentParser(description="大肥鱼评论打分器（纯语义，只输出 p_fish）")
    ap.add_argument("--input", default="-", help="评论 JSON / JSONL 路径；- 表示 stdin")
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--head", default=None, choices=["lgb", "svc"],
                    help="lgb=纯语义 LGB（默认）；svc=校准 SVC 高精度头")
    ap.add_argument("--pretty", action="store_true", help="单条/数组输出时缩进")
    args = ap.parse_args()

    cfg = load_config(args.config)
    head = load_head(cfg, args.head or cfg.get("head", "lgb"))

    if args.input == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.input).read_text(encoding="utf-8")
    rows, mode = parse_input(raw)
    p = predict(rows, cfg, head)
    out = [{"id": r.get("id"), "p_fish": round(float(x), 6)}
           for r, x in zip(rows, p)]

    if mode == "single":
        print(json.dumps(out[0], ensure_ascii=False,
                         indent=2 if args.pretty else None))
    elif mode == "array":
        print(json.dumps(out, ensure_ascii=False,
                         indent=2 if args.pretty else None))
    else:
        for o in out:
            print(json.dumps(o, ensure_ascii=False))


if __name__ == "__main__":
    main()
