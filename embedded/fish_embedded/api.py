# -*- coding: utf-8 -*-
"""内嵌包主入口：与 server `/v1/score` 相同的输入输出协议。

    from fish_embedded import Scorer
    s = Scorer()
    s.score([{"id": "1", "text": "本鲸来啦（摇尾巴）", "level": 2}], use_level=True)
    # {"results": [{"id": "1", "p_fish": 0.965243, "model": "807"}], "warnings": []}
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .embedder import OnnxEmbedder
from .features import extract as extract_features
from .trees import TreeEnsemble

ASSETS = Path(__file__).resolve().parent / "assets"

ROW_FIELDS = {
    "id": None, "text": "", "uname": "", "sign": "", "level": 0, "verify": None,
    "vip": 0, "isReply": False, "like": 0, "ctime": 0, "video_title": "",
    "parent_text": "", "parent_uname": "", "src": "", "hint": {},
}

# 请求字段名 -> 特征名
EXTRA_SOURCES = {"acc_level": "level"}


def normalize_row(row: dict) -> dict:
    out = dict(ROW_FIELDS)
    if isinstance(row, dict):
        out.update(row)
    for k in ("text", "uname", "video_title", "parent_text", "parent_uname", "sign"):
        out[k] = str(out.get(k) or "")
    if not isinstance(out.get("hint"), dict):
        out["hint"] = {}
    out["_level_missing"] = not (isinstance(row, dict) and row.get("level") not in (None, ""))
    return out


class _Model:
    def __init__(self, tag: str, assets: Path, scalers):
        self.tag = tag
        self.meta = json.loads((assets / f"meta_{tag}.json").read_text(encoding="utf-8"))
        self.trees = TreeEnsemble.from_json(assets / f"trees_{tag}.json")
        self.tone_names = list(self.meta["tone_names"])
        self.extra_names = list(self.meta.get("extra_names") or [])
        self.names = self.tone_names + self.extra_names
        self.e_mean = scalers[f"e_mean_{tag}"]
        self.e_scale = scalers[f"e_scale_{tag}"]
        self.t_mean = scalers[f"t_mean_{tag}"]
        self.t_scale = scalers[f"t_scale_{tag}"]
        self.max_body_chars = int(self.meta.get("max_body_chars", 600))
        if self.trees.n_features != self.meta["dim"]:
            raise ValueError(f"{tag}: 树维度 {self.trees.n_features} != meta {self.meta['dim']}")

    def predict(self, E: np.ndarray, T: np.ndarray) -> np.ndarray:
        if T.shape[1] != len(self.names):
            raise ValueError(f"{self.tag}: 特征维度 {T.shape[1]} != {len(self.names)}")
        X = np.hstack([(T - self.t_mean) / self.t_scale,
                       (E - self.e_mean) / self.e_scale])
        return self.trees.predict(X)


class Scorer:
    """离线打分器。默认 806；`use_level=True` 切 807（需要 level 字段）。"""

    def __init__(self, model_dir: str | Path | None = None, *,
                 assets_dir: str | Path | None = None,
                 variant: str = "int8",
                 threads: int | None = None,
                 batch_size: int = 32,
                 allow_download: bool = True,
                 veto: bool = True):
        assets = Path(assets_dir) if assets_dir else ASSETS
        t0 = time.time()
        scalers = np.load(assets / "scalers.npz")
        self.models = {tag: _Model(tag, assets, scalers) for tag in ("806", "807")}
        self.load_assets_s = time.time() - t0
        self._model_dir = model_dir
        self._variant = variant
        self._threads = threads
        self._batch_size = batch_size
        self._allow_download = allow_download
        self._embedder: OnnxEmbedder | None = None
        self._embedder_load_s = 0.0
        self.veto = {}
        veto_path = assets / "veto_rules.json"
        if veto and veto_path.exists():
            self.veto = json.loads(veto_path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    @property
    def embedder(self) -> OnnxEmbedder:
        if self._embedder is None:
            t0 = time.time()
            self._embedder = OnnxEmbedder(
                self._model_dir, variant=self._variant, threads=self._threads,
                batch_size=self._batch_size,
                allow_download=self._allow_download)
            self._embedder_load_s = time.time() - t0
        return self._embedder

    @property
    def load_s(self) -> dict:
        return {"assets_s": round(self.load_assets_s, 3),
                "embedder_s": round(self._embedder_load_s, 3),
                "total_s": round(self.load_assets_s + self._embedder_load_s, 3)}

    def warmup(self) -> None:
        """加载 ONNX 并跑一条，避免首条请求吃冷启动。"""
        self.embedder.embed_one("warmup")

    # ------------------------------------------------------------------
    def score(self, comments: list[dict], use_level: bool = False,
              apply_veto: bool | None = None, timing: bool = False) -> dict:
        if not comments:
            return {"results": [], "warnings": []}
        rows = [normalize_row(c) for c in comments]
        for i, r in enumerate(rows):
            if r.get("id") is None:
                r["id"] = f"idx-{i}"
        model = self.models["807" if use_level else "806"]
        warnings: list[str] = []
        if use_level:
            missing = [r for r in rows if r.get("_level_missing")]
            if missing:
                warnings.append(
                    f"{len(missing)}/{len(rows)} 条缺少 level，已按 0 处理"
                    "（807 模型的 acc_level 特征）")

        t0 = time.time()
        texts = [(r.get("text") or "").strip()[: model.max_body_chars] for r in rows]
        E = self.embedder.embed(texts)
        t_emb = time.time() - t0
        T = self._tone(model, rows)
        p = model.predict(E, T)
        if apply_veto is None:
            apply_veto = False
        if apply_veto:
            p = self._apply_veto(p, rows)

        out = {
            "results": [{"id": r.get("id"), "p_fish": round(float(x), 6), "model": model.tag}
                        for r, x in zip(rows, p)],
            "warnings": warnings,
        }
        if timing:
            out["_timing"] = {"embed_ms": round(t_emb * 1000, 1),
                              "total_ms": round((time.time() - t0) * 1000, 1)}
        return out

    def score_text(self, text: str, level: int | None = None,
                   use_level: bool = False, **fields) -> float:
        row = {"id": "single", "text": text, **fields}
        if level is not None:
            row["level"] = level
        return self.score([row], use_level=use_level)["results"][0]["p_fish"]

    # ------------------------------------------------------------------
    def _tone(self, model: _Model, rows: list[dict]) -> np.ndarray:
        feats = [extract_features(r) for r in rows]
        missing = [n for n in model.names if n not in feats[0]]
        if missing:
            raise RuntimeError(f"tone 特征缺失：{missing[:5]}")
        T = np.asarray([[f[n] for n in model.tone_names] for f in feats], dtype=np.float64)
        if model.extra_names:
            extra = np.asarray(
                [[float(r.get(EXTRA_SOURCES.get(n, n)) or 0) for n in model.extra_names]
                 for r in rows], dtype=np.float64)
            T = np.hstack([T, extra])
        return T

    def _apply_veto(self, p: np.ndarray, rows: list[dict]) -> np.ndarray:
        veto = self.veto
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
            f = extract_features(row)
            if int(f.get("acc_level", 0)) < level_min:
                continue
            if int(f.get("name_len", 0)) < name_len_min:
                continue
            if any(int(f.get(k, 0)) != 0 for k in name_all_zero):
                continue
            out[i] = out[i] * mult
        return out
