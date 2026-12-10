# -*- coding: utf-8 -*-
"""EmbeddingGemma-2 的 ONNX 本地推理。

模型：`onnx-community/embeddinggemma-2-ONNX`
（与 new-api 上的 `embeddinggemma-2:latest` 同一权重；int8 实测余弦 0.9998，
逐维最大差 ~0.006，纯量化噪声）。

两个变体：
  int8（默认）model_quantized.onnx  346 MB（含 tokenizer），对齐最好
  q4          model_q4.onnx         207 MB（含 tokenizer），更小，精度见 report.embedded.md

文件不随包进 git，首次使用自动下载到缓存目录并做 sha256 校验；
离线部署可先 `python -m fish_embedded.fetch --dir /path` 预拉，再设
`FISH_EMBEDDED_MODEL_DIR=/path`。
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np

MODEL_NAME = "embeddinggemma-2"
HF_BASE = "https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/main/"

# 变体 -> 主文件名
VARIANTS = {"int8": "model_quantized.onnx", "q4": "model_q4.onnx"}

# 文件名 -> (sha256, 字节数, 下载 URL)
FILES: dict[str, tuple[str, int, str]] = {
    "model_quantized.onnx": (
        "d06edd601f851c633a2519304cbeb8dc6170d7ceb61b436625c17fb9b6e74953",
        495165, HF_BASE + "onnx/model_quantized.onnx"),
    "model_quantized.onnx_data": (
        "278a7ff1248c3618e4bd11a607fc54f7bdc7778854230f3956d3f86bd9db4f3b",
        313724928, HF_BASE + "onnx/model_quantized.onnx_data"),
    "model_q4.onnx": (
        "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9",
        490742, HF_BASE + "onnx/model_q4.onnx"),
    "model_q4.onnx_data": (
        "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49",
        174028800, HF_BASE + "onnx/model_q4.onnx_data"),
    "tokenizer.json": (
        "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
        32170510, HF_BASE + "tokenizer.json"),
}


def variant_files(variant: str) -> list[str]:
    if variant not in VARIANTS:
        raise ValueError(f"未知变体 {variant}，可选 {sorted(VARIANTS)}")
    main = VARIANTS[variant]
    return [main, main + "_data", "tokenizer.json"]


def default_home() -> Path:
    env = os.environ.get("FISH_EMBEDDED_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".cache" / "fish-embedded"


def model_dir_candidates(explicit: str | Path | None = None,
                         variant: str = "int8") -> list[Path]:
    out: list[Path] = []
    if explicit:
        out.append(Path(explicit).expanduser())
    env = os.environ.get("FISH_EMBEDDED_MODEL_DIR")
    if env:
        out.append(Path(env).expanduser())
    out.append(Path(__file__).resolve().parent / "assets" / "models" / MODEL_NAME)
    out.append(default_home() / "models" / MODEL_NAME)
    return out


def files_ok(d: Path, variant: str = "int8") -> bool:
    return all((d / name).is_file() and (d / name).stat().st_size == FILES[name][1]
               for name in variant_files(variant))


def resolve_model_dir(explicit: str | Path | None = None,
                      allow_download: bool = True,
                      variant: str = "int8") -> Path:
    cands = model_dir_candidates(explicit, variant)
    for d in cands:
        if files_ok(d, variant):
            return d
    if not allow_download or os.environ.get("FISH_EMBEDDED_OFFLINE") == "1":
        raise FileNotFoundError(
            "找不到 EmbeddingGemma-2 ONNX 模型。请任选其一：\n"
            "  1) 联网首次运行（默认自动下载到 ~/.cache/fish-embedded）\n"
            "  2) 预拉：python -m fish_embedded.fetch --dir <目录>，再设 "
            "FISH_EMBEDDED_MODEL_DIR=<目录>\n"
            f"变体：{variant}  已查找：{[str(c) for c in cands]}")
    target = cands[-1]
    download_model(target, variant=variant)
    return target


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(chunk), b""):
            h.update(blk)
    return h.hexdigest()


def download_model(target: Path, variant: str = "int8", quiet: bool = False) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in variant_files(variant):
        sha, size, url = FILES[name]
        dst = target / name
        if dst.is_file() and dst.stat().st_size == size and _sha256(dst) == sha:
            continue
        if not quiet:
            print(f"[fish-embedded] 下载 {name} ({size/1e6:.1f} MB) ...", file=sys.stderr)
        tmp = dst.with_suffix(dst.suffix + ".part")
        urllib.request.urlretrieve(url, tmp)
        got = _sha256(tmp)
        if got != sha:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"{name} sha256 校验失败：{got} != {sha}")
        tmp.replace(dst)
    if not quiet:
        print(f"[fish-embedded] 模型就绪：{target}", file=sys.stderr)


class OnnxEmbedder:
    """本地 EmbeddingGemma-2 嵌入器，输出 L2 归一化的 768 维 float64。"""

    def __init__(self, model_dir: str | Path | None = None, *,
                 variant: str = "int8",
                 threads: int | None = None, allow_download: bool = True,
                 batch_size: int = 32, max_length: int = 1024):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.variant = variant
        self.dir = resolve_model_dir(model_dir, allow_download=allow_download,
                                     variant=variant)
        self.batch_size = max(1, int(batch_size))
        self.max_length = int(max_length)

        opts = ort.SessionOptions()
        if threads is None:
            threads = min(8, os.cpu_count() or 4)
        opts.intra_op_num_threads = max(1, int(threads))
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(
            str(self.dir / VARIANTS[variant]), sess_options=opts,
            providers=["CPUExecutionProvider"])
        self._input_names = {i.name for i in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(self.dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=self.max_length)
        self.dim = 768
        self._zeros = {
            "image_features": np.zeros((0, 512), dtype=np.float32),
            "video_features": np.zeros((0, 512), dtype=np.float32),
            "audio_features": np.zeros((0, 512), dtype=np.float32),
        }

    # ------------------------------------------------------------------
    def _batch(self, texts: list[str]) -> np.ndarray:
        encs = [self.tokenizer.encode(t if t else " ") for t in texts]
        width = max(1, max(len(e.ids) for e in encs))
        ids = np.zeros((len(encs), width), dtype=np.int64)
        mask = np.zeros((len(encs), width), dtype=np.int64)
        for i, e in enumerate(encs):
            n = len(e.ids)
            ids[i, :n] = e.ids
            mask[i, :n] = e.attention_mask
        feeds = {"input_ids": ids, "attention_mask": mask}
        for k, v in self._zeros.items():
            if k in self._input_names:
                feeds[k] = v
        out = self.session.run(["sentence_embedding"], feeds)[0]
        arr = np.asarray(out, dtype=np.float64)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return arr / norms

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float64)
        # 按长度排序后再分批：避免一条长评把整批 padding 拉长（长度近似的批更省算力）
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        chunks: list[np.ndarray] = []
        for s in range(0, len(order), self.batch_size):
            idx = order[s:s + self.batch_size]
            chunks.append(self._batch([texts[i] for i in idx]))
        out = np.empty((len(texts), self.dim), dtype=np.float64)
        pos = 0
        for s in range(0, len(order), self.batch_size):
            idx = order[s:s + self.batch_size]
            out[idx] = chunks[pos]
            pos += 1
        return out

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed([text])[0]