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
