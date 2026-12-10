# -*- coding: utf-8 -*-
"""LightGBM 树的纯 numpy 推理（不依赖 lightgbm）。

资产格式 `fish-lgb-trees-v1`：每棵树前序展平为
    [feature, threshold, left, right, default_left, value]
叶节点 feature = -1。推理 = sigmoid(所有树叶子值之和)。

向量化：一次把 (n_samples, n_trees) 个节点指针铺开，按 max_depth 迭代，
每层做一次 gather/compare/where；200 条 × 300 棵树约 30ms。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


class TreeEnsemble:
    def __init__(self, feature: np.ndarray, threshold: np.ndarray, left: np.ndarray,
                 right: np.ndarray, default_left: np.ndarray, value: np.ndarray,
                 roots: np.ndarray, n_features: int, max_depth: int,
                 n_trees: int, sigmoid: float = 1.0):
        self.feature = feature
        self.threshold = threshold
        self.left = left
        self.right = right
        self.default_left = default_left.astype(bool)
        self.value = value
        self.roots = roots
        self.n_features = int(n_features)
        self.max_depth = int(max_depth)
        self.n_trees = int(n_trees)
        self.sigmoid = float(sigmoid)

    # ------------------------------------------------------------------
    @classmethod
    def from_dict(cls, d: dict) -> "TreeEnsemble":
        if d.get("format") != "fish-lgb-trees-v1":
            raise ValueError(f"未知树格式：{d.get('format')}")
        if d.get("objective") != "binary":
            raise ValueError(f"只支持 binary objective：{d.get('objective')}")

        feat: list[int] = []
        thr: list[float] = []
        lft: list[int] = []
        rgt: list[int] = []
        dfl: list[int] = []
        val: list[float] = []
        roots: list[int] = []
        for tree in d["trees"]:
            off = len(feat)
            roots.append(off)
            for node in tree["nodes"]:
                f, t, l, r, dl, v = node
                feat.append(int(f))
                thr.append(float(t))
                lft.append(off + int(l))
                rgt.append(off + int(r))
                dfl.append(int(dl))
                val.append(float(v))
        return cls(
            feature=np.asarray(feat, dtype=np.int32),
            threshold=np.asarray(thr, dtype=np.float64),
            left=np.asarray(lft, dtype=np.int32),
            right=np.asarray(rgt, dtype=np.int32),
            default_left=np.asarray(dfl, dtype=np.int8),
            value=np.asarray(val, dtype=np.float64),
            roots=np.asarray(roots, dtype=np.int32),
            n_features=int(d["n_features"]),
            max_depth=int(d["max_depth"]),
            n_trees=int(d["n_trees"]),
            sigmoid=float(d.get("sigmoid", 1.0)),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "TreeEnsemble":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    # ------------------------------------------------------------------
    def raw_margin(self, X: np.ndarray) -> np.ndarray:
        X = np.ascontiguousarray(X, dtype=np.float64)
        if X.ndim != 2 or X.shape[1] != self.n_features:
            raise ValueError(f"输入应为 (n, {self.n_features})，实际 {X.shape}")
        n = X.shape[0]
        if n == 0:
            return np.zeros(0, dtype=np.float64)
        nodes = np.tile(self.roots, (n, 1))          # (n, n_trees)
        for _ in range(self.max_depth):
            f = self.feature[nodes]
            leaf = f < 0
            if bool(leaf.all()):
                break
            fi = np.where(leaf, 0, f)
            x = np.take_along_axis(X, fi, axis=1)     # (n, n_trees)
            go_left = (x <= self.threshold[nodes]) | \
                      (np.isnan(x) & self.default_left[nodes])
            nxt = np.where(go_left, self.left[nodes], self.right[nodes])
            nodes = np.where(leaf, nodes, nxt)
        return self.value[nodes].sum(axis=1)

    def predict(self, X: np.ndarray) -> np.ndarray:
        z = self.raw_margin(X)
        if self.sigmoid == 1.0:
            return 1.0 / (1.0 + np.exp(-z))
        return 1.0 / (1.0 + np.exp(-self.sigmoid * z))
