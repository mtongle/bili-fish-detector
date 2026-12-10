# -*- coding: utf-8 -*-
"""内嵌包自测（stdlib unittest）。

    cd embedded && python -m unittest discover -s tests -v

需要模型文件的用例在模型缺失时自动跳过（设置 FISH_EMBEDDED_MODEL_DIR 或先 fetch）。
"""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

import numpy as np

EMB = Path(__file__).resolve().parents[1]
ROOT = EMB.parent
ML = ROOT.parent / "ml"
sys.path.insert(0, str(EMB))

from fish_embedded import Scorer, TreeEnsemble  # noqa: E402
from fish_embedded.embedder import files_ok, model_dir_candidates  # noqa: E402

ASSETS = EMB / "fish_embedded" / "assets"
BUNDLE = ASSETS / "semantic_lgb.json"


def _model_dir():
    for d in model_dir_candidates():
        if files_ok(d):
            return d
    return None


class TestAssetSync(unittest.TestCase):
    def test_asset_is_canonical_bundle(self):
        src = ROOT / "model" / "semantic_lgb.json"
        dst = BUNDLE
        self.assertEqual(
            hashlib.sha256(src.read_bytes()).hexdigest(),
            hashlib.sha256(dst.read_bytes()).hexdigest(),
            "内嵌资产与 model/semantic_lgb.json 不一致，跑 scripts/export_assets.py",
        )

    def test_bundle_meta(self):
        import json

        d = json.loads(BUNDLE.read_text(encoding="utf-8"))
        self.assertEqual(d["format"], "fish-lgb-trees-v1")
        self.assertEqual(d["objective"], "binary")
        self.assertEqual(d["n_features"], 768)
        self.assertEqual(d["meta"]["dim"], 768)
        self.assertEqual(d["meta"]["emb_convention"], "gemma_bare")
        self.assertIn("thresholds", d)


class TestTrees(unittest.TestCase):
    def test_against_lightgbm(self):
        ref = ML / "model.semantic_lgb.joblib"
        if not ref.exists():
            self.skipTest("缺少 ml/model.semantic_lgb.joblib")
        try:
            import joblib
            import lightgbm  # noqa: F401
        except ImportError:
            self.skipTest("未安装 joblib/lightgbm")
        bundle = joblib.load(ref)
        ens = TreeEnsemble.from_json(BUNDLE)
        rng = np.random.default_rng(0)
        X = rng.normal(size=(64, ens.n_features))
        diff = np.abs(ens.predict(X) - bundle["booster"].predict(X)).max()
        self.assertLess(float(diff), 1e-6, f"树推理偏差 {diff}")

    def test_shape_check(self):
        ens = TreeEnsemble.from_json(BUNDLE)
        with self.assertRaises(ValueError):
            ens.predict(np.zeros((2, 3)))


class TestScorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if _model_dir() is None:
            raise unittest.SkipTest("本地没有 ONNX 模型，跳过推理用例")
        cls.scorer = Scorer(threads=2)
        cls.scorer.warmup()

    def test_protocol(self):
        out = self.scorer.score([{"id": "x", "text": "这个视频真好看，学到了很多", "level": 5}])
        self.assertEqual(set(out["results"][0]), {"id", "p_fish", "model"})
        self.assertEqual(out["results"][0]["model"], "semantic_lgb")
        self.assertTrue(0.0 <= out["results"][0]["p_fish"] <= 1.0)
        self.assertEqual(out["warnings"], [])

    def test_level_ignored(self):
        a = self.scorer.score([{"id": "1", "text": "测试评论", "level": 6}])
        b = self.scorer.score([{"id": "1", "text": "测试评论", "level": 1}])
        self.assertEqual(a["results"][0]["p_fish"], b["results"][0]["p_fish"])

    def test_no_lightgbm_at_runtime(self):
        self.assertNotIn("lightgbm", sys.modules)


if __name__ == "__main__":
    unittest.main()
