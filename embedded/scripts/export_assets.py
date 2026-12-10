#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把纯语义生产 bundle 同步进内嵌包，并做树推理对齐校验。

源（canonical）：fish-detector/model/semantic_lgb.json
  —— 由 ml/train_semantic_prod.py 生成（树 JSON + 特征元数据 + 阈值元数据）
参考：ml/model.semantic_lgb.joblib（lightgbm booster，只用于验收，不随包分发）
产物：embedded/fish_embedded/assets/semantic_lgb.json（逐字节副本）

用法：
  python embedded/scripts/export_assets.py
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EMB = HERE.parent
ROOT = EMB.parent
ASSETS = EMB / "fish_embedded" / "assets"
CANONICAL = ROOT / "model" / "semantic_lgb.json"
REF_BUNDLE = ROOT.parent / "ml" / "model.semantic_lgb.joblib"

sys.path.insert(0, str(EMB))
from fish_embedded.trees import TreeEnsemble  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_trees(booster, n_features: int) -> dict:
    """把 lightgbm Booster dump 成 fish-lgb-trees-v1（前序展平，节点内 left/right 为树内下标）。

    节点 = [feature, threshold, left, right, default_left, value]；叶子 feature=-1。
    推理 = sigmoid(叶值求和)，与 trees.TreeEnsemble 完全对应。
    """
    dump = booster.dump_model()
    trees = []
    max_depth = 0
    for t in dump["tree_info"]:
        nodes: list[list] = []
        depth_max = [0]

        def walk(node: dict, depth: int) -> int:
            idx = len(nodes)
            nodes.append([])  # 占位，保持前序
            is_leaf = "leaf_value" in node and "split_index" not in node
            if is_leaf:
                nodes[idx] = [-1, 0.0, 0, 0, 1, float(node["leaf_value"])]
                depth_max[0] = max(depth_max[0], depth)
                return idx
            left = walk(node["left_child"], depth + 1)
            right = walk(node["right_child"], depth + 1)
            nodes[idx] = [int(node["split_feature"]), float(node["threshold"]),
                          left, right, 1 if node.get("default_left") else 0, 0.0]
            return idx

        walk(t["tree_structure"], 0)
        trees.append({"root": 0, "nodes": nodes})
        max_depth = max(max_depth, depth_max[0])
    return {
        "format": "fish-lgb-trees-v1",
        "objective": "binary",
        "sigmoid": 1.0,
        "n_features": int(n_features),
        "n_trees": len(trees),
        "max_depth": int(max_depth),
        "trees": trees,
    }


def main() -> None:
    if not CANONICAL.exists():
        raise SystemExit(f"缺少部署 bundle：{CANONICAL}（先跑 ml/train_semantic_prod.py）")
    bundle = json.loads(CANONICAL.read_text(encoding="utf-8"))
    ens = TreeEnsemble.from_dict(bundle)
    meta = bundle.get("meta") or {}
    if ens.n_features != 768:
        raise SystemExit(f"树维度 {ens.n_features} != 768")
    if int(meta.get("dim", 0)) != 768:
        raise SystemExit(f"meta dim {meta.get('dim')} != 768")
    print(f"bundle: {CANONICAL.name} {CANONICAL.stat().st_size/1e6:.2f} MB, "
          f"trees={ens.n_trees} depth={ens.max_depth} nodes={len(ens.feature)}")

    # 与 lightgbm booster 对齐（随机输入即可验证树导出的数值一致性）
    if REF_BUNDLE.exists():
        import joblib

        booster = joblib.load(REF_BUNDLE)["booster"]
        rng = np.random.default_rng(0)
        X = rng.normal(size=(128, 768)).astype(np.float64)
        d = float(np.abs(ens.predict(X) - booster.predict(X)).max())
        print(f"对齐 lightgbm：max|Δ| {d:.3e} {'PASS' if d < 1e-6 else 'FAIL'}")
        if d >= 1e-6:
            raise SystemExit("树导出与 lightgbm 不一致")
    else:
        print(f"警告：缺少参考 booster {REF_BUNDLE}，跳过 lightgbm 对齐")

    ASSETS.mkdir(parents=True, exist_ok=True)
    dst = ASSETS / "semantic_lgb.json"
    shutil.copyfile(CANONICAL, dst)
    print(f"已同步 {dst.relative_to(ROOT)}  sha256={sha256(dst)[:16]}…")


if __name__ == "__main__":
    main()
