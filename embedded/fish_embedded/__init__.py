# -*- coding: utf-8 -*-
"""大肥鱼评论识别 · 离线内嵌包（纯语义）。

    from fish_embedded import Scorer
    s = Scorer()
    out = s.score([{"id": "1", "text": "..."}])
    # {"results": [{"id": "1", "p_fish": 0.0123, "model": "semantic_lgb"}], "warnings": []}

Scorer 延迟导入：只用 `TreeEnsemble` 时不需要 onnxruntime。
"""

from .trees import TreeEnsemble

__version__ = "0.2.0"
__all__ = ["Scorer", "TreeEnsemble", "normalize_row", "__version__"]


def __getattr__(name):  # PEP 562：避免 import fish_embedded.trees 时拉起 onnxruntime
    if name in ("Scorer", "normalize_row"):
        from .api import Scorer, normalize_row
        return {"Scorer": Scorer, "normalize_row": normalize_row}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
