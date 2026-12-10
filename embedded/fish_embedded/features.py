# -*- coding: utf-8 -*-
"""语气特征：直接复用主包 `tone_features.py` 的冻结副本（_vendor）。

副本由 `embedded/scripts/sync_vendor.py` 从 fish-detector/tone_features.py +
vendor/ 同步；tests 会校验两份文件一致，避免训练/推理特征漂移。
"""

from __future__ import annotations

from ._vendor import tone_features as _TF

FEATURE_NAMES = list(_TF.FEATURE_NAMES)
TONE_GROUPS = tuple(_TF.TONE_GROUPS)


def extract(row: dict) -> dict:
    return _TF.extract(row)


def get_warnings() -> list[str]:
    return _TF.get_warnings()
