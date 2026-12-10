# -*- coding: utf-8 -*-
"""预下载 EmbeddingGemma-2 ONNX 模型（离线部署用）。

    python -m fish_embedded.fetch --dir /opt/models/embeddinggemma-2-int8

下载后设置 FISH_EMBEDDED_MODEL_DIR 指向该目录即可完全离线运行。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .embedder import (FILES, MODEL_NAME, VARIANTS, default_home, download_model,
                       variant_files)


def main() -> None:
    ap = argparse.ArgumentParser(description="下载 EmbeddingGemma-2 ONNX 模型")
    ap.add_argument("--dir", default=str(default_home() / "models" / MODEL_NAME),
                    help="目标目录（默认 ~/.cache/fish-embedded/models/<model>）")
    ap.add_argument("--variant", default="int8", choices=sorted(VARIANTS))
    ap.add_argument("--check", action="store_true", help="只校验大小，不下载")
    args = ap.parse_args()
    target = Path(args.dir).expanduser()
    names = variant_files(args.variant)
    if args.check:
        bad = [n for n in names
               if not (target / n).is_file() or (target / n).stat().st_size != FILES[n][1]]
        print(f"{target}: {'OK' if not bad else '缺失/大小不符: ' + ', '.join(bad)}")
        if bad:
            raise SystemExit(1)
        return
    download_model(target, variant=args.variant)
    total = sum((target / n).stat().st_size for n in names)
    print(f"完成：{target}  变体 {args.variant}  共 {total/1e6:.1f} MB")
    for n in names:
        print(f"  {n}: {(target/n).stat().st_size/1e6:.1f} MB")


if __name__ == "__main__":
    main()
