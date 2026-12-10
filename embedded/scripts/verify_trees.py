#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""树推理对齐验收：numpy TreeEnsemble vs lightgbm Booster.predict。

用真实特征矩阵（new-api 嵌入 + tone 特征，随机抽 500 条标注语料）和随机矩阵各跑一遍，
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


def real_blocks(ml: Path, n: int):
    """返回 (E, T38, acc)：E 为 L2 归一化嵌入，T38 为 38 维 tone，acc 为账号等级。"""
    import embed_train as ET
    import features as F

    rows = ET.load_corpus(ET.CORPUS)
    labels = ET.load_labels(ET.LABELS)
    used, y, _ = ET.build_dataset(rows, labels)
    rng = np.random.default_rng(0)
    idx = rng.choice(len(used), min(n, len(used)), replace=False)
    sample = [used[i] for i in idx]
    conv = ET.CONV_BY_ID["gemma_bare"]
    E, _ = ET.embed_texts(ET.render_texts(sample, conv), "embeddinggemma-2:latest",
                          "infer_tree_verify")
    feats = [F.extract(r) for r in sample]
    tone_names = list(F.feature_names_for_groups(F.TONE_GROUPS))
    T = np.asarray([[f[name] for name in tone_names] for f in feats], dtype=np.float64)
    acc = np.asarray([f["acc_level"] for f in feats], dtype=np.float64)
    return np.asarray(E, dtype=np.float64), T, acc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ml-dir", default=str(DEFAULT_ML))
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--out", default=str(EMB / "verify_trees.json"))
    args = ap.parse_args()
    ml = Path(args.ml_dir).resolve()
    sys.path.insert(0, str(ml))
    sys.path.insert(0, str(EMB))

    import joblib
    from fish_embedded.trees import TreeEnsemble

    print(f"构造真实输入（{args.n} 条，new-api 嵌入）...")
    E, T38, acc = real_blocks(ml, args.n)
    print(f"  E {E.shape}, T {T38.shape}")

    results = {}
    rng = np.random.default_rng(1)
    for tag, path in (("806", ROOT / "model" / "fusion806.joblib"),
                      ("807", ROOT / "model" / "fusion.joblib")):
        bundle = joblib.load(path)
        booster = bundle["clf"]
        ens = TreeEnsemble.from_json(EMB / "fish_embedded" / "assets" / f"trees_{tag}.json")
        if "scaler_e_mean" in bundle:
            e_mean = np.asarray(bundle["scaler_e_mean"]); e_scale = np.asarray(bundle["scaler_e_scale"])
            t_mean = np.asarray(bundle["scaler_t_mean"]); t_scale = np.asarray(bundle["scaler_t_scale"])
        else:
            e_mean = bundle["scaler_e"].mean_; e_scale = bundle["scaler_e"].scale_
            t_mean = bundle["scaler_t"].mean_; t_scale = bundle["scaler_t"].scale_
        T = T38 if not bundle.get("extra_names") else np.hstack([T38, acc[:, None]])
        X_real = np.hstack([(T - t_mean) / t_scale, (E - e_mean) / e_scale])
        X_rand = rng.normal(size=(args.n, ens.n_features)).astype(np.float64)

        t0 = time.time(); p_ens_real = ens.predict(X_real); t_ens = time.time() - t0
        p_lgb_real = booster.predict(X_real)
        t0 = time.time(); p_ens_rand = ens.predict(X_rand); t_rand = time.time() - t0
        p_lgb_rand = booster.predict(X_rand)

        d_real = float(np.abs(p_ens_real - p_lgb_real).max())
        d_rand = float(np.abs(p_ens_rand - p_lgb_rand).max())
        results[tag] = {
            "n": int(args.n),
            "max_abs_diff_real": d_real,
            "max_abs_diff_random": d_rand,
            "max_abs_diff": max(d_real, d_rand),
            "pass": max(d_real, d_rand) < 1e-6,
            "trees": ens.n_trees,
            "max_depth": ens.max_depth,
            "nodes": int(len(ens.feature)),
            "numpy_ms_per_n": round(t_ens * 1000, 1),
            "numpy_ms_per_n_random": round(t_rand * 1000, 1),
        }
        print(f"{tag}: trees={ens.n_trees} depth={ens.max_depth} nodes={len(ens.feature)} "
              f"max|Δ|real={d_real:.3e} random={d_rand:.3e} "
              f"numpy={t_ens*1000:.1f}ms/{args.n}  {'PASS' if results[tag]['pass'] else 'FAIL'}")

    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "models": results,
           "pass": all(r["pass"] for r in results.values())}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"总体: {'PASS' if out['pass'] else 'FAIL'} -> {args.out}")
    if not out["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
