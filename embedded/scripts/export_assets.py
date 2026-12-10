#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 joblib 里的 LGB booster + scaler 导出成内嵌包可直接吃的资产。

产物（embedded/fish_embedded/assets/）：
  trees_806.json / trees_807.json   紧凑树结构（纯 numpy 推理用）
  scalers.npz                       e_mean/e_scale/t_mean/t_scale（806 & 807）
  meta_806.json / meta_807.json     维度、特征名、阈值
  veto_rules.json                   veto 规则副本

用法：
  python embedded/scripts/export_assets.py
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import joblib
import numpy as np

HERE = Path(__file__).resolve().parent
EMB = HERE.parent
ROOT = EMB.parent
ASSETS = EMB / "fish_embedded" / "assets"

MODELS = {
    "806": ROOT / "model" / "fusion806.joblib",
    "807": ROOT / "model" / "fusion.joblib",
}


def flatten_tree(node: dict) -> list[list]:
    """前序展平一棵树，返回 [[feature, threshold, left, right, default_left, value], ...]。"""
    nodes: list[list] = []

    def add(n: dict) -> int:
        idx = len(nodes)
        nodes.append([-1, 0.0, idx, idx, 0, 0.0])
        if "split_feature" in n:
            nodes[idx][0] = int(n["split_feature"])
            nodes[idx][1] = float(n["threshold"])
            nodes[idx][4] = 1 if n.get("default_left") else 0
            li = add(n["left_child"])
            ri = add(n["right_child"])
            nodes[idx][2] = li
            nodes[idx][3] = ri
        else:
            nodes[idx][5] = float(n["leaf_value"])
        return idx

    add(node)
    return nodes


def export_trees(booster, n_features: int) -> dict:
    d = booster.dump_model()
    if isinstance(d, str):
        d = json.loads(d)
    trees = []
    max_depth = 0
    for t in d["tree_info"]:
        if t.get("num_cat"):
            raise SystemExit("存在 categorical split，当前实现不支持")
        nodes = flatten_tree(t["tree_structure"])

        def depth(n):
            if "split_feature" not in n:
                return 1
            return 1 + max(depth(n["left_child"]), depth(n["right_child"]))

        max_depth = max(max_depth, depth(t["tree_structure"]))
        trees.append({"root": 0, "nodes": nodes})
    obj = str(d.get("objective") or "")
    if not obj.startswith("binary"):
        raise SystemExit(f"只支持 binary objective，实际 {obj}")
    return {
        "format": "fish-lgb-trees-v1",
        "objective": "binary",
        "sigmoid": 1.0,
        "n_features": n_features,
        "n_trees": len(trees),
        "max_depth": max_depth,
        "trees": trees,
    }


def scaler_arrays(bundle: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if "scaler_e_mean" in bundle:
        return (np.asarray(bundle["scaler_e_mean"], dtype=np.float64),
                np.asarray(bundle["scaler_e_scale"], dtype=np.float64),
                np.asarray(bundle["scaler_t_mean"], dtype=np.float64),
                np.asarray(bundle["scaler_t_scale"], dtype=np.float64))
    se, st = bundle["scaler_e"], bundle["scaler_t"]
    return (np.asarray(se.mean_, dtype=np.float64), np.asarray(se.scale_, dtype=np.float64),
            np.asarray(st.mean_, dtype=np.float64), np.asarray(st.scale_, dtype=np.float64))


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    scalers = {}
    for tag, path in MODELS.items():
        if not path.exists():
            raise SystemExit(f"缺少模型：{path}")
        bundle = joblib.load(path)
        tree_json = export_trees(bundle["clf"], int(bundle["dim"]))
        out = ASSETS / f"trees_{tag}.json"
        out.write_text(json.dumps(tree_json, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        e_mean, e_scale, t_mean, t_scale = scaler_arrays(bundle)
        scalers[f"e_mean_{tag}"] = e_mean
        scalers[f"e_scale_{tag}"] = e_scale
        scalers[f"t_mean_{tag}"] = t_mean
        scalers[f"t_scale_{tag}"] = t_scale
        meta = {
            "tag": tag,
            "dim": int(bundle["dim"]),
            "n_tone": len(bundle["tone_names"]),
            "n_emb": int(bundle["n_emb"]),
            "tone_names": list(bundle["tone_names"]),
            "extra_names": list(bundle.get("extra_names") or []),
            "emb_convention": bundle.get("emb_convention", "gemma_bare"),
            "emb_model": bundle.get("emb_model"),
            "max_body_chars": int(bundle.get("max_body_chars", 600)),
            "threshold_recommended": bundle.get("threshold_recommended"),
            "n_trees": tree_json["n_trees"],
            "max_depth": tree_json["max_depth"],
        }
        (ASSETS / f"meta_{tag}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{tag}: {out.name} {out.stat().st_size/1e6:.2f} MB, "
              f"trees={tree_json['n_trees']} depth={tree_json['max_depth']} dim={bundle['dim']}")

    np.savez_compressed(ASSETS / "scalers.npz", **scalers)
    print(f"scalers.npz {np.load(ASSETS / 'scalers.npz').files.__len__()} arrays "
          f"{(ASSETS / 'scalers.npz').stat().st_size/1024:.1f} KB")

    veto_src = ROOT / "model" / "veto_rules.json"
    shutil.copyfile(veto_src, ASSETS / "veto_rules.json")
    print(f"veto_rules.json <- {veto_src}")


if __name__ == "__main__":
    main()
