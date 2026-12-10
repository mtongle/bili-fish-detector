#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""树推理对齐验收：numpy TreeEnsemble vs lightgbm Booster.predict。

用两批输入各跑一遍：
  - real：ml/emb_cache/full__gemma_bare.npy 的真实评论向量（前 500 条）
  - random：标准正态随机矩阵
要求逐条最大绝对差 < 1e-6。

用法：
  python embedded/scripts/verify_trees.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EMB = HERE.parent
ROOT = EMB.parent
DEFAULT_ML = ROOT.parent / "ml"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ml-dir", default=str(DEFAULT_ML))
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--out", default=str(EMB / "verify_trees.json"))
    args = ap.parse_args()
    ml = Path(args.ml_dir).resolve()
    sys.path.insert(0, str(EMB))

    import joblib
    from fish_embedded.trees import TreeEnsemble

    ref = joblib.load(ml / "model.semantic_lgb.joblib")
    booster = ref["booster"]
    ens = TreeEnsemble.from_json(EMB / "fish_embedded" / "assets" / "semantic_lgb.json")
    assert ens.n_features == int(ref["dim"]) == 768

    cache = ml / "emb_cache" / "full__gemma_bare.npy"
    E = np.load(cache) if cache.exists() else np.zeros((0, 768))
    E = np.asarray(E[:args.n], dtype=np.float64)
    rng = np.random.default_rng(1)
    X_rand = rng.normal(size=(args.n, 768)).astype(np.float64)
    print(f"真实向量 {E.shape}（来自 {cache.name}）+ 随机 {X_rand.shape}")

    results = {}
    for name, X in (("real", E), ("random", X_rand)):
        if len(X) == 0:
            continue
        t0 = time.time()
        p_ens = ens.predict(X)
        t_np = time.time() - t0
        p_lgb = booster.predict(X)
        d = float(np.abs(p_ens - p_lgb).max())
        results[name] = {
            "n": int(len(X)), "max_abs_diff": d, "pass": d < 1e-6,
            "numpy_ms": round(t_np * 1000, 1),
        }
        print(f"  {name}: n={len(X)} max|Δ|={d:.3e} "
              f"numpy={t_np*1000:.1f}ms  {'PASS' if d < 1e-6 else 'FAIL'}")

    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": "semantic_lgb",
        "trees": ens.n_trees, "max_depth": ens.max_depth, "nodes": int(len(ens.feature)),
        "cases": results,
        "pass": all(r["pass"] for r in results.values()) and bool(results),
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    print(f"总体: {'PASS' if out['pass'] else 'FAIL'} -> {args.out}")
    if not out["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
