from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from .config import DEFAULT_MODEL
from .errors import LauncherError

OLLAMA_BASE = "http://127.0.0.1:11434"


def normalize_api_base(base: str) -> str:
    parts = urlsplit(base.strip())
    path = parts.path.rstrip("/")
    if not path.endswith("/v1"):
        path += "/v1"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def ollama_root(base: str) -> str:
    parts = urlsplit(base.strip())
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment)).rstrip("/")


def ollama_api_base(base: str) -> str:
    return normalize_api_base(ollama_root(base))


def api_provider_name(provider: str) -> str:
    if provider == "embedded":
        return "openai"
    if provider in {"openai", "ollama"}:
        return provider
    raise LauncherError(f"Unsupported embedding provider: {provider}", stage="provider_config")


def resolve_key(value: str | None) -> str | None:
    if not value:
        return None
    path = Path(value).expanduser()
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        pass
    return value.strip() or None


def _request_json(method: str, url: str, *, payload: dict | None = None,
                  key: str | None = None, timeout: float = 4.0,
                  opener: Callable = urllib.request.urlopen) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener(request, timeout=timeout) as response:
            result = json.load(response)
    except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError) as exc:
        raise LauncherError(f"Request failed for {url}: {exc}", stage="provider_probe",
                            hint="Check the endpoint, local service, credentials, and network; see logs/launcher.log.") from exc
    if not isinstance(result, dict):
        raise LauncherError(f"Provider returned a non-object response from {url}.", stage="provider_probe")
    return result


def _vector_from_response(result: dict, model: str) -> list[float]:
    data = result.get("data")
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise LauncherError("Embedding response must contain exactly one data item.", stage="provider_validation")
    item = data[0]
    if item.get("index") != 0:
        raise LauncherError("Embedding response item index must be 0.", stage="provider_validation")
    vector = item.get("embedding")
    if not isinstance(vector, list) or len(vector) != 768:
        dims = len(vector) if isinstance(vector, list) else "missing"
        raise LauncherError(f"Embedding response has {dims} dimensions; expected 768.",
                            stage="provider_validation",
                            hint="Select a provider/model that returns the classifier's required 768 dimensions.")
    try:
        values = [float(value) for value in vector]
    except (TypeError, ValueError) as exc:
        raise LauncherError("Embedding response contains a non-numeric value.", stage="provider_validation") from exc
    if not all(math.isfinite(value) for value in values):
        raise LauncherError("Embedding response contains NaN or infinity.", stage="provider_validation")
    return values


def validate_provider(provider: str, *, api_base: str, model: str, key_source: str | None,
                      timeout: float = 4.0, allow_unverified_model: bool = False,
                      ollama_base: str = OLLAMA_BASE,
                      opener: Callable = urllib.request.urlopen) -> dict:
    if provider not in {"openai", "ollama", "embedded"}:
        raise LauncherError(f"Unsupported embedding provider: {provider}", stage="provider_config",
                            hint="Choose openai, ollama, or embedded explicitly.")
    key = resolve_key(key_source)
    if provider in {"openai", "embedded"} and not key:
        raise LauncherError("FISH_EMB_KEY is missing or empty.", stage="provider_config",
                            hint="Set FISH_EMB_KEY or choose a provider in the first-run setup.")
    if not api_base:
        api_base = ollama_api_base(ollama_base) if provider == "ollama" else "http://127.0.0.1:8791/v1" if provider == "embedded" else ""
    if not api_base:
        raise LauncherError("FISH_API_BASE is missing.", stage="provider_config")
    api_base = normalize_api_base(api_base)
    if provider == "ollama":
        ollama_base = ollama_root(ollama_base)
        try:
            tags = _request_json("GET", ollama_base.rstrip("/") + "/api/tags", timeout=timeout, opener=opener)
        except LauncherError as exc:
            raise LauncherError(
                f"Ollama runtime is unavailable at {ollama_base.rstrip('/')}: {exc}",
                stage="runtime_unavailable",
                hint="Install/start Ollama and explicitly acquire the exact embeddinggemma-2:latest tag, or choose embedded local int8 mode.",
            ) from exc
        models = tags.get("models")
        names = {str(item.get("name")) for item in models if isinstance(item, dict)} if isinstance(models, list) else set()
        if model not in names:
            raise LauncherError(f"Ollama does not have the exact model tag {model!r}; found: {sorted(names)}.",
                                stage="model_unavailable",
                                hint=f"Pull {DEFAULT_MODEL!r} in Ollama, then retry. Use --allow-unverified-model only for an explicitly chosen alternate tag.")
        if model != DEFAULT_MODEL and not allow_unverified_model:
            raise LauncherError(f"Ollama model {model!r} is not the project's default identity {DEFAULT_MODEL!r}.",
                                stage="model_identity",
                                hint="Pass --allow-unverified-model to proceed with semantic compatibility marked unverified.")
    base = api_base.rstrip("/")
    result = _request_json("POST", base + "/embeddings",
                           payload={"model": model, "input": "launcher readiness probe"},
                           key=key, timeout=timeout, opener=opener)
    vector = _vector_from_response(result, model)
    norm = math.sqrt(sum(value * value for value in vector))
    if provider in {"ollama", "embedded"} and abs(norm - 1.0) > 1e-3:
        raise LauncherError(f"Embedding vector L2 norm is {norm:.8f}; expected normalized output.",
                            stage="provider_validation",
                            hint="Choose a compatible provider that returns finite, normalized 768-dimensional vectors.")
    response_model = result.get("model")
    if provider == "ollama" and response_model and response_model != model:
        raise LauncherError(f"Ollama answered with model {response_model!r}, not requested {model!r}.",
                            stage="model_identity")
    return {
        "provider": provider, "model": model, "ready": True,
        "dimensions": len(vector), "l2_norm": norm,
        "semantic_compatibility": "unverified" if provider == "ollama" else "not_asserted",
    }
