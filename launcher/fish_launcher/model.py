from __future__ import annotations

import hashlib
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .errors import LauncherError

HF_BASE = "https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/main/"
INT8_FILES = {
    "model_quantized.onnx": ("d06edd601f851c633a2519304cbeb8dc6170d7ceb61b436625c17fb9b6e74953", 495165, HF_BASE + "onnx/model_quantized.onnx"),
    "model_quantized.onnx_data": ("278a7ff1248c3618e4bd11a607fc54f7bdc7778854230f3956d3f86bd9db4f3b", 313724928, HF_BASE + "onnx/model_quantized.onnx_data"),
    "tokenizer.json": ("4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4", 32170510, HF_BASE + "tokenizer.json"),
}


def model_dir(env: dict[str, str], data_models: Path) -> Path:
    explicit = env.get("FISH_EMBEDDED_MODEL_DIR")
    return Path(explicit).expanduser() if explicit else data_models / "embeddinggemma-2-int8"


def sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def files_valid(directory: Path, files: dict | None = None) -> bool:
    files = INT8_FILES if files is None else files
    for name, (expected_sha, expected_size, _) in files.items():
        path = directory / name
        if not path.is_file() or path.stat().st_size != expected_size:
            return False
        if sha256(path) != expected_sha:
            return False
    return True


def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code in {408, 425, 429}
    return isinstance(exc, (OSError, TimeoutError, urllib.error.URLError))


def download_model(directory: Path, *, files: dict | None = None,
                   opener: Callable = urllib.request.urlopen,
                   sleeper: Callable[[float], None] = time.sleep,
                   output=None, attempts: int = 3) -> None:
    files = INT8_FILES if files is None else files
    output = sys.stderr if output is None else output
    directory.mkdir(parents=True, exist_ok=True)
    for name, (expected_sha, expected_size, url) in files.items():
        final_path = directory / name
        if final_path.is_file() and final_path.stat().st_size == expected_size and sha256(final_path) == expected_sha:
            print(f"{name}: verified ({expected_size} bytes)", file=output)
            continue
        print(f"{name}: expected {expected_size} bytes; downloading with streamed progress", file=output)
        part = final_path.with_name(final_path.name + ".part")
        for attempt in range(1, attempts + 1):
            try:
                with opener(url, timeout=30) as response, part.open("wb") as target:
                    received = 0
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        target.write(chunk)
                        received += len(chunk)
                        print(f"\r{name}: {received}/{expected_size} bytes", end="", file=output, flush=True)
                print(file=output)
                if part.stat().st_size != expected_size:
                    raise OSError(f"truncated response: {part.stat().st_size} bytes; expected {expected_size}")
                actual = sha256(part)
                if actual != expected_sha:
                    part.unlink(missing_ok=True)
                    raise LauncherError(f"{name} sha256 mismatch: got {actual}, expected {expected_sha}.",
                                        stage="model_integrity",
                                        hint="Do not use this file; remove the partial download and retry from the official manifest URL.")
                os.replace(part, final_path)
                break
            except LauncherError:
                raise
            except Exception as exc:
                part.unlink(missing_ok=True)
                if attempt >= attempts or not _is_transient(exc):
                    raise LauncherError(f"Download failed for {name} after {attempt} attempt(s): {exc}",
                                        stage="model_download",
                                        hint="Check network access or set FISH_EMBEDDED_MODEL_DIR to a verified offline model directory.") from exc
                delay = min(2 ** (attempt - 1), 8)
                print(f"Transient download failure ({attempt}/{attempts}); retrying in {delay}s: {exc}", file=output)
                sleeper(delay)
    if not files_valid(directory, files):
        raise LauncherError(f"Model files at {directory} did not pass exact size and sha256 checks.",
                            stage="model_integrity")


def ensure_model(directory: Path, *, allow_download: bool, offline: bool,
                 output=None) -> Path:
    output = sys.stderr if output is None else output
    if files_valid(directory):
        for name, (_, size, _) in INT8_FILES.items():
            print(f"{name}: verified ({size} bytes)", file=output)
        return directory
    if offline:
        raise LauncherError(f"Verified embedded model is missing at {directory} while offline mode is enabled.",
                            stage="model_offline",
                            hint="Set FISH_EMBEDDED_MODEL_DIR to a directory with the exact int8 manifest files.")
    if not allow_download:
        raise LauncherError(f"Verified embedded model is missing at {directory}; automatic downloads are disabled.",
                            stage="model_missing",
                            hint="Run fish-detector start --download or set FISH_EMBEDDED_ALLOW_DOWNLOAD=1 after reviewing the 346 MB model download.")
    download_model(directory, output=output)
    return directory
