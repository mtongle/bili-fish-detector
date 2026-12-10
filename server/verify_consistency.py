#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一致性验收：服务端 /v1/score vs 训练侧直算（纯语义 LGB）。

- 从 corpus.jsonl + labeled/labels.json 抽 N 条已标注行（默认 100，fish/human 各半，seed=42）；
- 参考值：ml/model.semantic_lgb.joblib 的 booster.predict(new-api 嵌入)；
- 服务端：POST /v1/score；逐条比较 p_fish 最大绝对差（门槛 0.01）。
- 同时拉 /health 记录模型信息与加载耗时。

用法：
  python server/verify_consistency.py --api-key "$FISH_API_KEY" \
      --base-url http://127.0.0.1:8790 --n 100
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_ML = ROOT.parent / "ml"

FIELDS = ("id", "text", "uname", "sign", "level", "verify", "vip", "isReply",
          "like", "ctime", "video_title", "parent_text", "parent_uname", "hint")


def post_score(base_url: str, api_key: str, comments: list[dict],
               timeout: int = 120) -> tuple[dict, float]:
    body = json.dumps({"comments": comments}).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/score", data=body,
        headers={"Content-Type": "application/json", "X-API-Key": api_key},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return data, time.time() - t0


def get_health(base_url: str) -> dict:
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/health", timeout=10) as resp:
            return json.load(resp)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def reference(rows: list[dict], ml: Path) -> np.ndarray:
    import joblib
    import embed_train as ET

    bundle = joblib.load(ml / "model.semantic_lgb.joblib")
    conv = ET.CONV_BY_ID[bundle["emb_convention"]]
    texts = ET.render_texts(rows, conv)
    E, _ = ET.embed_texts(texts, bundle["emb_model"], "infer_semantic_verify")
    return np.asarray(bundle["booster"].predict(np.asarray(E, dtype=np.float64)),
                      dtype=np.float64)


def sample_rows(rows: list[dict], y: np.ndarray, n: int, seed: int):
    rng = np.random.default_rng(seed)
    fish_idx = np.where(y == 1)[0]
    human_idx = np.where(y == 0)[0]
    n_fish = min(len(fish_idx), n // 2)
    n_human = min(len(human_idx), n - n_fish)
    pick = np.concatenate([
        rng.choice(fish_idx, n_fish, replace=False),
        rng.choice(human_idx, n_human, replace=False),
    ])
    pick.sort()
    return [rows[i] for i in pick], y[pick]


def compare(name: str, ref: np.ndarray, got: list[dict], latency_s: float,
            tol: float = 0.01) -> dict:
    p_got = np.asarray([r["p_fish"] for r in got], dtype=np.float64)
    if len(p_got) != len(ref):
        raise SystemExit(f"{name}: 返回条数 {len(p_got)} != 参考 {len(ref)}")
    diff = np.abs(p_got - ref)
    res = {
        "n": int(len(ref)),
        "max_abs_diff": float(diff.max()),
        "mean_abs_diff": float(diff.mean()),
        "p95_abs_diff": float(np.percentile(diff, 95)),
        "n_over_tol": int((diff > tol).sum()),
        "tol": tol,
        "latency_s": round(latency_s, 3),
        "pass": bool(diff.max() < tol),
    }
    worst = np.argsort(-diff)[:5]
    res["worst"] = [{"i": int(i), "ref": round(float(ref[i]), 6),
                     "server": round(float(p_got[i]), 6),
                     "diff": round(float(diff[i]), 6)} for i in worst]
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ml-dir", default=str(DEFAULT_ML))
    ap.add_argument("--base-url", default="http://127.0.0.1:8790")
    ap.add_argument("--api-key", default=os.environ.get("FISH_API_KEY", ""))
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--tol", type=float, default=0.01)
    ap.add_argument("--out", default=str(HERE / "verify_consistency.json"))
    args = ap.parse_args()
    if not args.api_key:
        raise SystemExit("需要 --api-key «redacted-secret» FISH_API_KEY")

    ml = Path(args.ml_dir).resolve()
    sys.path.insert(0, str(ml))
    import embed_train as ET

    rows_all = ET.load_corpus(ET.CORPUS)
    labels = ET.load_labels(ET.LABELS)
    rows, y, meta = ET.build_dataset(rows_all, labels)
    print(f"语料 {len(rows_all)} 行，可用标注 {len(rows)} 条（fish {int(y.sum())}）")

    sample, ys = sample_rows(rows, y, args.n, args.seed)
    print(f"抽样 {len(sample)} 条（fish {int(ys.sum())} / human {int((1-ys).sum())}），"
          f"seed={args.seed}")
    comments = [{k: r.get(k) for k in FIELDS} for r in sample]

    print("[1/3] 参考值：ml/model.semantic_lgb.joblib + new-api 嵌入 ...")
    t0 = time.time()
    ref = reference(sample, ml)
    print(f"      完成 {time.time() - t0:.1f}s")

    print("[2/3] 服务端 /v1/score ...")
    got, lat = post_score(args.base_url, args.api_key, comments)

    print("[3/3] 对比 ...")
    ids_ref = [str(r.get("id")) for r in sample]
    ids_got = [str(r["id"]) for r in got["results"]]
    if ids_ref != ids_got:
        raise SystemExit("id 顺序不一致，无法逐条对比")
    r = compare("semantic_lgb", ref, got["results"], lat, args.tol)
    health = get_health(args.base_url)

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": "semantic_lgb",
        "corpus": {"rows": len(rows_all), "labeled_used": len(rows),
                   "sampled": len(sample), "fish": int(ys.sum()),
                   "human": int((1 - ys).sum()), "seed": args.seed},
        "result": r,
        "pass": r["pass"],
        "server_health": health,
        "server_timing": got.get("_timing"),
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                              encoding="utf-8")

    print("\n" + "=" * 68)
    print(f"模型 semantic_lgb: max|Δ|={r['max_abs_diff']:.6f}  "
          f"mean={r['mean_abs_diff']:.6f}  p95={r['p95_abs_diff']:.6f}  "
          f">{args.tol}: {r['n_over_tol']}  latency={r['latency_s']}s  "
          f"{'PASS' if r['pass'] else 'FAIL'}")
    print(f"总体: {'PASS' if report['pass'] else 'FAIL'}")
    print(f"明细写入 {args.out}")
    if not report["pass"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
