#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内嵌包验收：本地 ONNX + numpy 树 vs lightgbm + new-api 线路。

- 从 corpus 抽 200 条已标注行（fish 100 / human 100，固定 seed）；
- 参考线路：new-api 嵌入 + lightgbm Booster.predict（806 / 807 各一套）；
- 内嵌线路：fish_embedded.Scorer（本地 ONNX int8 + numpy 树）；
- 逐条比较 p_fish，门槛 0.02；同时报告嵌入余弦、耗时、体积。

用法：
  FISH_EMBEDDED_MODEL_DIR=embedded/.cache \
  python embedded/scripts/verify.py --ml-dir ../ml --n 200
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EMB = HERE.parent
ROOT = EMB.parent
DEFAULT_ML = ROOT.parent / "ml"

FIELDS = ("id", "text", "uname", "sign", "level", "verify", "vip", "isReply",
          "like", "ctime", "video_title", "parent_text", "parent_uname", "hint")


def sample_rows(rows: list[dict], y: np.ndarray, n: int, seed: int):
    rng = np.random.default_rng(seed)
    fish = np.where(y == 1)[0]
    human = np.where(y == 0)[0]
    n_fish = min(len(fish), n // 2)
    n_human = min(len(human), n - n_fish)
    pick = np.concatenate([rng.choice(fish, n_fish, replace=False),
                           rng.choice(human, n_human, replace=False)])
    pick.sort()
    return [rows[i] for i in pick], y[pick]


def reference(rows: list[dict], ml: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回 (p806, p807, E_api)。E_api 为 L2 归一化后的 768 维。"""
    import joblib
    import embed_train as ET
    import features as F

    b806 = joblib.load(ml / "model.fusion.joblib")
    b807 = joblib.load(ml / "model.acclv.joblib")
    conv = ET.CONV_BY_ID["gemma_bare"]
    texts = ET.render_texts(rows, conv)
    E, _ = ET.embed_texts(texts, b806["emb_model"], "infer_embedded_verify")
    feats = [F.extract(r) for r in rows]

    T6 = np.asarray([[f[n] for n in b806["tone_names"]] for f in feats], dtype=np.float64)
    X6 = np.hstack([b806["scaler_t"].transform(T6), b806["scaler_e"].transform(E)])
    p806 = np.asarray(b806["clf"].predict(X6), dtype=np.float64)

    T7 = np.hstack([T6, np.asarray([f["acc_level"] for f in feats],
                                   dtype=np.float64)[:, None]])
    X7 = np.hstack([b807["scaler_t"].transform(T7), b807["scaler_e"].transform(E)])
    p807 = np.asarray(b807["clf"].predict(X7), dtype=np.float64)
    return p806, p807, np.asarray(E, dtype=np.float64)


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ml-dir", default=str(DEFAULT_ML))
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--tol", type=float, default=0.02)
    ap.add_argument("--variant", default="int8", choices=["int8", "q4"])
    ap.add_argument("--out", default=str(EMB / "verify_embedded.json"))
    args = ap.parse_args()

    ml = Path(args.ml_dir).resolve()
    sys.path.insert(0, str(ml))
    import embed_train as ET

    rows_all = ET.load_corpus(ET.CORPUS)
    labels = ET.load_labels(ET.LABELS)
    rows, y, _ = ET.build_dataset(rows_all, labels)
    sample, ys = sample_rows(rows, y, args.n, args.seed)
    comments = [{k: r.get(k) for k in FIELDS} for r in sample]
    print(f"语料 {len(rows_all)} 行 / 可用 {len(rows)} 条；抽样 {len(sample)} "
          f"(fish {int(ys.sum())} / human {int((1-ys).sum())}) seed={args.seed}")

    print("[1/3] 参考线路：new-api 嵌入 + lightgbm ...")
    t0 = time.time()
    p806, p807, E_api = reference(sample, ml)
    ref_s = time.time() - t0
    print(f"      完成 {ref_s:.1f}s")

    print("[2/3] 内嵌包：本地 ONNX + numpy 树 ...")
    from fish_embedded import Scorer
    t0 = time.time()
    scorer = Scorer(variant=args.variant)
    init_s = time.time() - t0
    t0 = time.time()
    scorer.warmup()
    warm_s = time.time() - t0
    print(f"      init {init_s:.2f}s, warmup {warm_s:.2f}s -> {scorer.load_s}")

    t0 = time.time()
    out806 = scorer.score(comments, use_level=False)
    t806 = time.time() - t0
    t0 = time.time()
    out807 = scorer.score(comments, use_level=True)
    t807 = time.time() - t0

    t0 = time.time()
    for c in comments[:20]:
        scorer.score([c], use_level=True)
    single_ms = (time.time() - t0) / 20 * 1000

    # 单条冷启动（第一条，不计 warmup）
    p806_e = np.asarray([r["p_fish"] for r in out806["results"]])
    p807_e = np.asarray([r["p_fish"] for r in out807["results"]])

    print("[3/3] 对比 ...")
    E_loc = scorer.embedder.embed([(r.get("text") or "").strip()[:600] for r in sample])
    cos = (E_loc * E_api).sum(axis=1)

    def cmp(name: str, ref: np.ndarray, got: np.ndarray) -> dict:
        d = np.abs(ref - got)
        worst = np.argsort(-d)[:5]
        res = {
            "n": int(len(d)), "max_abs_diff": float(d.max()),
            "mean_abs_diff": float(d.mean()), "p95_abs_diff": float(np.percentile(d, 95)),
            "n_over_tol": int((d > args.tol).sum()), "tol": args.tol,
            "pass": bool(d.max() < args.tol),
            "worst": [{"i": int(i), "ref": round(float(ref[i]), 6),
                       "embedded": round(float(got[i]), 6),
                       "diff": round(float(d[i]), 6)} for i in worst],
        }
        print(f"  {name}: max|Δ|={res['max_abs_diff']:.5f} mean={res['mean_abs_diff']:.5f} "
              f">{args.tol}: {res['n_over_tol']}  {'PASS' if res['pass'] else 'FAIL'}")
        return res

    r806 = cmp("806", p806, p806_e)
    r807 = cmp("807", p807, p807_e)

    assets = EMB / "fish_embedded" / "assets"
    model_dir = scorer.embedder.dir
    from fish_embedded.embedder import variant_files
    model_bytes = sum((model_dir / n).stat().st_size
                      for n in variant_files(args.variant) if (model_dir / n).exists())
    size = {
        "assets_mb": round(dir_size(assets) / 1e6, 2),
        "model_mb": round(model_bytes / 1e6, 2),
        "model_dir": str(model_dir),
        "assets_dir": str(assets),
    }
    timing = {
        "init_s": round(init_s, 3),
        "warmup_s": round(warm_s, 3),
        "embedder_load_s": scorer.load_s["embedder_s"],
        "batch_200_s_806": round(t806, 3),
        "batch_200_s_807": round(t807, 3),
        "per_item_ms_807": round(t807 / len(sample) * 1000, 2),
        "single_avg_ms_807": round(single_ms, 2),
        "reference_newapi_s": round(ref_s, 1),
    }
    emb_stats = {"mean_cos": float(cos.mean()), "min_cos": float(cos.min()),
                 "max_abs_diff": float(np.abs(E_loc - E_api).max())}

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "variant": args.variant,
        "sample": {"n": len(sample), "fish": int(ys.sum()),
                   "human": int((1 - ys).sum()), "seed": args.seed},
        "model_806": r806, "model_807": r807,
        "embedding": emb_stats,
        "timing": timing,
        "size": size,
        "pass": r806["pass"] and r807["pass"],
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n嵌入对齐: mean_cos={emb_stats['mean_cos']:.6f} "
          f"min_cos={emb_stats['min_cos']:.6f} max|Δ|={emb_stats['max_abs_diff']:.5f}")
    print(f"体积: 资产 {size['assets_mb']} MB + 模型 {size['model_mb']} MB = "
          f"{size['assets_mb']+size['model_mb']:.1f} MB")
    print(f"耗时: 加载 {timing['init_s']+timing['warmup_s']:.2f}s, "
          f"200 条 {t807:.2f}s ({timing['per_item_ms_807']} ms/条), 单条 {timing['single_avg_ms_807']} ms")
    print(f"总体: {'PASS' if report['pass'] else 'FAIL'}  -> {args.out}")
    if not report["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
