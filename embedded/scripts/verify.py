#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内嵌包端到端验收：本地 ONNX + numpy 树 vs lightgbm + new-api 线路。

- 从 corpus 抽 200 条已标注行（fish 100 / human 100，固定 seed）；
- 参考线路：new-api 嵌入 + lightgbm booster.predict（ml/model.semantic_lgb.joblib）；
- 内嵌线路：fish_embedded.Scorer（本地 ONNX int8 + numpy 树）；
- 逐条比较 p_fish，门槛 0.02；同时报告树对齐（<1e-6）、嵌入余弦、耗时、体积。

用法：
  FISH_EMBEDDED_MODEL_DIR=embedded/.cache \
  python embedded/scripts/verify.py --ml-dir ../ml --n 200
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


def reference(rows: list[dict], ml: Path):
    """返回 (p_ref, E_api)；E_api 为 L2 归一化后的 768 维。"""
    import joblib
    import embed_train as ET

    bundle = joblib.load(ml / "model.semantic_lgb.joblib")
    conv = ET.CONV_BY_ID[bundle["emb_convention"]]
    texts = ET.render_texts(rows, conv)
    E, _ = ET.embed_texts(texts, bundle["emb_model"], "infer_embedded_verify")
    E = np.asarray(E, dtype=np.float64)
    p = np.asarray(bundle["booster"].predict(E), dtype=np.float64)
    return p, E, bundle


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
    p_ref, E_api, bundle = reference(sample, ml)
    ref_s = time.time() - t0
    print(f"      完成 {ref_s:.1f}s")

    print("[2/3] 内嵌包：本地 ONNX + numpy 树 ...")
    from fish_embedded import Scorer
    from fish_embedded.trees import TreeEnsemble

    t0 = time.time()
    scorer = Scorer(variant=args.variant)
    init_s = time.time() - t0
    t0 = time.time()
    scorer.warmup()
    warm_s = time.time() - t0
    print(f"      init {init_s:.2f}s, warmup {warm_s:.2f}s -> {scorer.load_s}")

    t0 = time.time()
    out = scorer.score(comments)
    t_batch = time.time() - t0

    t0 = time.time()
    for c in comments[:20]:
        scorer.score([c])
    single_ms = (time.time() - t0) / 20 * 1000

    print("[3/3] 对比 ...")
    p_emb = np.asarray([r["p_fish"] for r in out["results"]], dtype=np.float64)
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

    r_emb = cmp("embedded_vs_ref", p_ref, p_emb)

    # 树推理精确对齐（同一批真实向量）
    assets = EMB / "fish_embedded" / "assets"
    ens = TreeEnsemble.from_json(assets / "semantic_lgb.json")
    d_tree = float(np.abs(ens.predict(E_api) - bundle["booster"].predict(E_api)).max())
    tree_ok = d_tree < 1e-6
    print(f"  树对齐: max|Δ|={d_tree:.3e}  {'PASS' if tree_ok else 'FAIL'}")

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
        "batch_200_s": round(t_batch, 3),
        "per_item_ms": round(t_batch / len(sample) * 1000, 2),
        "single_avg_ms": round(single_ms, 2),
        "reference_newapi_s": round(ref_s, 1),
    }
    emb_stats = {"mean_cos": float(cos.mean()), "min_cos": float(cos.min()),
                 "max_abs_diff": float(np.abs(E_loc - E_api).max())}

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": "semantic_lgb",
        "variant": args.variant,
        "sample": {"n": len(sample), "fish": int(ys.sum()),
                   "human": int((1 - ys).sum()), "seed": args.seed},
        "embedded_vs_ref": r_emb,
        "tree_align": {"max_abs_diff": d_tree, "pass": tree_ok},
        "embedding": emb_stats,
        "timing": timing,
        "size": size,
        "pass": r_emb["pass"] and tree_ok,
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    print(f"\n嵌入对齐: mean_cos={emb_stats['mean_cos']:.6f} "
          f"min_cos={emb_stats['min_cos']:.6f} max|Δ|={emb_stats['max_abs_diff']:.5f}")
    print(f"体积: 资产 {size['assets_mb']} MB + 模型 {size['model_mb']} MB = "
          f"{size['assets_mb']+size['model_mb']:.1f} MB")
    print(f"耗时: 加载 {timing['init_s']+timing['warmup_s']:.2f}s, "
          f"200 条 {t_batch:.2f}s ({timing['per_item_ms']} ms/条), "
          f"单条 {timing['single_avg_ms']} ms")
    print(f"总体: {'PASS' if report['pass'] else 'FAIL'}  -> {args.out}")
    if not report["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
