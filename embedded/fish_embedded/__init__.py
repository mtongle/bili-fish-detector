# -*- coding: utf-8 -*-
"""大肥鱼评论识别 · 离线内嵌包。

    from fish_embedded import Scorer
    s = Scorer()                       # 默认 806（与 server 的 use_level=false 对齐）
    out = s.score([{"id": "1", "text": "..."}])          # -> {"results": [...], "warnings": []}
    out = s.score([{"id": "1", "text": "...", "level": 2}], use_level=True)   # 807
"""

from .api import Scorer, normalize_row
from .trees import TreeEnsemble

__version__ = "0.1.0"
__all__ = ["Scorer", "TreeEnsemble", "normalize_row", "__version__"]
