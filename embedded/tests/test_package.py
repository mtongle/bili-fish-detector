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
sys.path.insert(0, str(EMB))

from fish_embedded import Scorer, TreeEnsemble  # noqa: E402
from fish_embedded.embedder import files_ok, model_dir_candidates  # noqa: E402

ASSETS = EMB / "fish_embedded" / "assets"


def _model_dir():
    for d in model_dir_candidates():
        if files_ok(d):
            return d
    return None


class TestVendorSync(unittest.TestCase):
    def test_tone_features_identical(self):
        src = (ROOT / "tone_features.py").read_bytes()
        dst = (EMB / "fish_embedded" / "_vendor" / "tone_features.py").read_bytes()
        self.assertEqual(hashlib.sha256(src).hexdigest(), hashlib.sha256(dst).hexdigest(),
                         "tone_features.py 副本与主包不一致，跑 scripts/sync_vendor.py")

    def test_bagu_identical(self):
        for name in ("bagu.py", "wordlist.json"):
            src = (ROOT / "vendor" / name).read_bytes()
            dst = (EMB / "fish_embedded" / "_vendor" / "vendor" / name).read_bytes()
            self.assertEqual(hashlib.sha256(src).hexdigest(), hashlib.sha256(dst).hexdigest(),
                             f"vendor/{name} 副本与主包不一致")


class TestTrees(unittest.TestCase):
    def test_against_lightgbm(self):
        try:
            import joblib
        except ImportError:
            self.skipTest("未安装 joblib/lightgbm")
        rng = np.random.default_rng(0)
        for tag, path in (("806", ROOT / "model" / "fusion806.joblib"),
                          ("807", ROOT / "model" / "fusion.joblib")):
            bundle = joblib.load(path)
            ens = TreeEnsemble.from_json(ASSETS / f"trees_{tag}.json")
            X = rng.normal(size=(64, ens.n_features))
            diff = np.abs(ens.predict(X) - bundle["clf"].predict(X)).max()
            self.assertLess(float(diff), 1e-6, f"{tag} 树推理偏差 {diff}")

    def test_shape_check(self):
        ens = TreeEnsemble.from_json(ASSETS / "trees_806.json")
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
        self.assertEqual(out["results"][0]["model"], "806")
        self.assertTrue(0.0 <= out["results"][0]["p_fish"] <= 1.0)

    def test_use_level(self):
        rows = [{"id": "1", "text": "本鲸来啦（摇尾巴）", "level": 2},
                {"id": "2", "text": "本鲸来啦（摇尾巴）"}]
        out = self.scorer.score(rows, use_level=True)
        self.assertEqual({r["model"] for r in out["results"]}, {"807"})
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("缺少 level", out["warnings"][0])

    def test_level_ignored_in_806(self):
        a = self.scorer.score([{"id": "1", "text": "测试评论", "level": 6}])["results"][0]["p_fish"]
        b = self.scorer.score([{"id": "1", "text": "测试评论", "level": 1}])["results"][0]["p_fish"]
        self.assertEqual(a, b)

    def test_no_lightgbm_at_runtime(self):
        self.assertNotIn("lightgbm", sys.modules)


if __name__ == "__main__":
    unittest.main()
