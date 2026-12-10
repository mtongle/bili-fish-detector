#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把主包的 tone_features.py + vendor/ 同步进内嵌包（冻结副本）。

内嵌包不 import 主包，避免安装时依赖目录结构；代价是两份文件需要保持一致。
`embedded/tests/test_vendor_sync.py` 会校验它们逐字节相同。

用法：python embedded/scripts/sync_vendor.py
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
EMB = HERE.parent
ROOT = EMB.parent
DST = EMB / "fish_embedded" / "_vendor"

FILES = {
    ROOT / "tone_features.py": DST / "tone_features.py",
    ROOT / "vendor" / "bagu.py": DST / "vendor" / "bagu.py",
    ROOT / "vendor" / "wordlist.json": DST / "vendor" / "wordlist.json",
}


def main() -> None:
    (DST / "vendor").mkdir(parents=True, exist_ok=True)
    (DST / "__init__.py").write_text(
        '# -*- coding: utf-8 -*-\n"""主包 tone_features.py 的冻结副本（勿手改，用 scripts/sync_vendor.py 同步）。"""\n',
        encoding="utf-8")
    for src, dst in FILES.items():
        if not src.exists():
            raise SystemExit(f"缺少源文件：{src}")
        shutil.copyfile(src, dst)
        h = hashlib.sha256(dst.read_bytes()).hexdigest()[:12]
        print(f"{src.relative_to(ROOT)} -> {dst.relative_to(EMB)}  sha256:{h}")


if __name__ == "__main__":
    main()
