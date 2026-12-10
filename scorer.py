#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
大肥鱼评论打分器（独立部署包）。

输入：单条评论 JSON，或 JSONL 批量（字段同 corpus 行）。
输出：{"id": ..., "p_fish": ...}，只输出概率，不做判鱼/折叠/放行建议。

内部：gemma_bare 768 维向量 + tone 38 维特征 → fusion std+LGB → p；
可选账号 veto 规则（model/veto_rules.json）触发时把 p 乘以系数。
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
sys.path.insert(0, str(HERE))

import joblib  # noqa: E402
import tone_features as TF  # noqa: E402

DEFAULTS = {
    "id": None,
    "text": "",
    "uname": "",
    "sign": "",
    "level": 0,
    "verify": None,
    "vip": 0,
    "isReply": False,
    "like": 0,
    "ctime": 0,
    "video_title": "",
    "parent_text": "",
    "parent_uname": "",
    "src": "",
    "hint": {},
}


# --------------------------------------------------------------------------
# 配置 / key
# --------------------------------------------------------------------------
def load_config(path: str) -> dict:
    p = Path(path).resolve()
    cfg = json.loads(p.read_text(encoding="utf-8"))
    base = p.parent
    cfg["_model_path"] = str((base / cfg["model_path"]).resolve())
    cfg["_veto_path"] = str((base / cfg["veto_rules_path"]).resolve())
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
    out = dict(DEFAULTS)
    if isinstance(row, dict):
        out.update(row)
    out["text"] = str(out.get("text") or "")
    out["uname"] = str(out.get("uname") or "")
    out["video_title"] = str(out.get("video_title") or "")
    out["parent_text"] = str(out.get("parent_text") or "")
    out["parent_uname"] = str(out.get("parent_uname") or "")
    if not isinstance(out.get("hint"), dict):
        out["hint"] = {}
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
# 打分
# --------------------------------------------------------------------------
def render_text(row: dict, bundle: dict) -> str:
    conv = bundle.get("emb_convention", "gemma_bare")
    if conv != "gemma_bare":
        raise SystemExit(f"本包只支持 gemma_bare 约定，bundle 是 {conv}")
    return row["text"][: int(bundle.get("max_body_chars", 600))]


def tone_vector(row: dict, names: list[str], extra_names: tuple[str, ...] = ()) -> np.ndarray:
    feats = TF.extract(row)
    all_names = list(names) + list(extra_names)
    missing = [n for n in all_names if n not in feats]
    if missing:
        raise RuntimeError(f"tone 特征缺失：{missing[:5]}")
    return np.asarray([feats[n] for n in all_names], dtype=np.float64)


def apply_veto(p: np.ndarray, rows: list[dict], veto: dict) -> np.ndarray:
    if not veto.get("enabled") or not veto.get("selected_rule"):
        return p
    rule = veto.get("rules", {}).get(veto["selected_rule"])
    if not rule or not rule.get("enabled", True):
        return p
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


def predict(rows: list[dict], cfg: dict, bundle: dict, veto: dict) -> np.ndarray:
    texts = [render_text(r, bundle) for r in rows]
    model = cfg.get("embedding_model") or bundle["emb_model"]
    bs = max(1, int(cfg.get("embedding_batch_size", 32)))
    timeout = int(cfg.get("timeout_s", 120))
    chunks: list[list[float]] = []
    for i in range(0, len(texts), bs):
        chunks.extend(post_embeddings(cfg["api_base"], model, texts[i:i + bs], timeout))
        if i + bs < len(texts):
            time.sleep(0.2)
    E = l2_normalize(np.asarray(chunks, dtype=np.float64))

    T = np.asarray([tone_vector(r, bundle["tone_names"],
                                bundle.get("extra_names", ())) for r in rows],
                   dtype=np.float64)
    Et = (E - np.asarray(bundle["scaler_e_mean"], dtype=np.float64)) / \
         np.asarray(bundle["scaler_e_scale"], dtype=np.float64)
    Tt = (T - np.asarray(bundle["scaler_t_mean"], dtype=np.float64)) / \
         np.asarray(bundle["scaler_t_scale"], dtype=np.float64)
    X = np.hstack([Tt, Et])
    if X.shape[1] != int(bundle["dim"]):
        raise RuntimeError(f"输入维度 {X.shape[1]} != bundle {bundle['dim']}")
    if bundle.get("head") != "lgb":
        raise SystemExit(f"本包只支持 LGB 头，bundle 是 {bundle.get('head')}")
    p = np.asarray(bundle["clf"].predict(X), dtype=np.float64)
    return apply_veto(p, rows, veto)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="大肥鱼评论打分器（只输出 p_fish）")
    ap.add_argument("--input", default="-", help="评论 JSON / JSONL 路径；- 表示 stdin")
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--pretty", action="store_true", help="单条/数组输出时缩进")
    args = ap.parse_args()

    cfg = load_config(args.config)
    bundle = joblib.load(cfg["_model_path"])
    veto = json.loads(Path(cfg["_veto_path"]).read_text(encoding="utf-8"))

    if args.input == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(args.input).read_text(encoding="utf-8")
    rows, mode = parse_input(raw)
    p = predict(rows, cfg, bundle, veto)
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
