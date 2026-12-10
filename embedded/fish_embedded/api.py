# -*- coding: utf-8 -*-
"""内嵌包主入口：与 server `/v1/score` 相同的输入输出协议。

    from fish_embedded import Scorer
    s = Scorer()
    s.score([{"id": "1", "text": "本鲸来啦（摇尾巴）"}])
    # {"results": [{"id": "1", "p_fish": 0.965243, "model": "semantic_lgb"}], "warnings": []}

模型：gemma_bare 768 维评论向量（本地 ONNX）→ LightGBM 树（纯 numpy）。
无 tone / acc_level / 昵称 / bagu / veto。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .embedder import OnnxEmbedder
from .trees import TreeEnsemble

ASSETS = Path(__file__).resolve().parent / "assets"
BUNDLE_NAME = "semantic_lgb.json"

ROW_FIELDS = {
    "id": None, "text": "", "uname": "", "sign": "", "level": 0, "verify": None,
    "vip": 0, "isReply": False, "like": 0, "ctime": 0, "video_title": "",
    "parent_text": "", "parent_uname": "", "src": "", "hint": {},
}


def normalize_row(row: dict) -> dict:
    out = dict(ROW_FIELDS)
    if isinstance(row, dict):
        out.update(row)
    for k in ("text", "uname", "video_title", "parent_text", "parent_uname", "sign"):
        out[k] = str(out.get(k) or "")
    if not isinstance(out.get("hint"), dict):
        out["hint"] = {}
    return out


class Scorer:
    """离线打分器（单模型：纯语义 LGB）。"""

    def __init__(self, model_dir: str | Path | None = None, *,
                 assets_dir: str | Path | None = None,
                 variant: str = "int8",
                 threads: int | None = None,
                 batch_size: int = 32,
                 allow_download: bool = True):
        assets = Path(assets_dir) if assets_dir else ASSETS
        t0 = time.time()
        bundle = json.loads((assets / BUNDLE_NAME).read_text(encoding="utf-8"))
        self.trees = TreeEnsemble.from_dict(bundle)
        self.meta = dict(bundle.get("meta") or {})
        self.thresholds = dict(bundle.get("thresholds") or {})
        self.metrics = dict(bundle.get("metrics") or {})
        self.max_body_chars = int(self.meta.get("max_body_chars", 600))
        if self.trees.n_features != int(self.meta.get("dim", self.trees.n_features)):
            raise ValueError(f"树维度 {self.trees.n_features} != meta dim {self.meta.get('dim')}")
        self.tag = "semantic_lgb"
        self.load_assets_s = time.time() - t0

        self._model_dir = model_dir
        self._variant = variant
        self._threads = threads
        self._batch_size = batch_size
        self._allow_download = allow_download
        self._embedder: OnnxEmbedder | None = None
        self._embedder_load_s = 0.0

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
    def score(self, comments: list[dict], timing: bool = False) -> dict:
        if not comments:
            return {"results": [], "warnings": []}
        rows = [normalize_row(c) for c in comments]
        for i, r in enumerate(rows):
            if r.get("id") is None:
                r["id"] = f"idx-{i}"

        t0 = time.time()
        texts = [(r.get("text") or "").strip()[: self.max_body_chars] for r in rows]
        E = self.embedder.embed(texts)
        t_emb = time.time() - t0
        p = self.trees.predict(E)

        out = {
            "results": [{"id": r.get("id"), "p_fish": round(float(x), 6), "model": self.tag}
                        for r, x in zip(rows, p)],
            "warnings": [],
        }
        if timing:
            out["_timing"] = {"embed_ms": round(t_emb * 1000, 1),
                              "total_ms": round((time.time() - t0) * 1000, 1)}
        return out

    def score_text(self, text: str, **fields) -> float:
        row = {"id": "single", "text": text, **fields}
        return self.score([row])["results"][0]["p_fish"]
