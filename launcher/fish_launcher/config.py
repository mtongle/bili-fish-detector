from __future__ import annotations

import json
import os
import platform
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .errors import LauncherError

DEFAULT_MODEL = "embeddinggemma-2:latest"
DEFAULT_API_BASE = "http://new-api:3000/v1"
LAUNCHER_PROVIDERS = {"openai", "ollama", "embedded"}


def default_data_dir(env: Mapping[str, str] | None = None, *, home: Path | None = None,
                     system: str | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("FISH_DATA_DIR"):
        return Path(env["FISH_DATA_DIR"]).expanduser()
    system = system or platform.system()
    if system == "Windows":
        local = env.get("LOCALAPPDATA")
        if local:
            return Path(local) / "fish-detector"
    return (home or Path.home()) / ".fish-detector"


@dataclass(frozen=True)
class Layout:
    root: Path
    config: Path
    api_key: Path
    embedding_key: Path
    server_log: Path
    launcher_log: Path
    api_pid: Path
    embedder_pid: Path
    lock: Path
    models: Path

    @property
    def api_config(self) -> Path:
        return self.root / "run/api-config.json"

    @property
    def api_identity(self) -> Path:
        """Launcher-owned identity record that must corroborate the PID record."""
        return self.root / "run/api-identity.json"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Layout":
        env = os.environ if env is None else env
        root = default_data_dir(env).resolve()
        config = Path(env["FISH_CONFIG"]).expanduser().resolve() if env.get("FISH_CONFIG") else root / "config.json"
        return cls(root, config, root / "secrets/api_key", root / "secrets/embedding_key",
                   root / "logs/server.log", root / "logs/launcher.log",
                   root / "run/server.pid", root / "run/embedder.pid",
                   root / "run/launcher.lock", root / "models")

    def ensure(self) -> None:
        for path in (self.config.parent, self.api_key.parent, self.server_log.parent,
                     self.launcher_log.parent, self.api_pid.parent, self.models):
            path.mkdir(parents=True, exist_ok=True)


def default_config() -> dict:
    return {
        "api_base": DEFAULT_API_BASE,
        "embedding_model": DEFAULT_MODEL,
        "embedding_batch_size": 32,
        "embedding_batch_delay_ms": 200,
        "embedding_timeout_s": 60,
        "embedding_retries": 2,
        "embedding_cache_size": 4096,
        "model_path": "model/semantic_lgb.json",
        "max_comments": 500,
        "host": "127.0.0.1",
        "port": 8790,
        "embedding_provider": "openai",
        "launcher_provider": "openai",
    }


def load_config(layout: Layout) -> dict:
    if not layout.config.exists():
        return default_config()
    try:
        data = json.loads(layout.config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LauncherError(f"Cannot read config {layout.config}: {exc}", stage="config",
                            hint="Fix the JSON or move the invalid config and run start again.") from exc
    if not isinstance(data, dict):
        raise LauncherError(f"Config {layout.config} must contain a JSON object.", stage="config")
    original = dict(data)
    # Older launchers saved `provider`; 0.1.1 saved only embedding_provider.
    # Ollama maps one-to-one. Embedded is recovered only from an explicit old
    # launcher value or an invalid API value that only the launcher accepted.
    # An OpenAI sidecar URL alone is ambiguous and remains OpenAI.
    if "launcher_provider" not in data:
        if data.get("provider") == "embedded":
            selected = "embedded"
        else:
            selected = data.get("embedding_provider", data.get("provider", "openai"))
        data["launcher_provider"] = selected
    selected = data["launcher_provider"]
    result = default_config()
    result.update(data)
    result.pop("provider", None)
    valid_provider = isinstance(selected, str) and selected in LAUNCHER_PROVIDERS
    if valid_provider:
        result["embedding_provider"] = "ollama" if selected == "ollama" else "openai"
    migration_needed = ("launcher_provider" not in original or "provider" in original or
                        original.get("embedding_provider") != result["embedding_provider"])
    if migration_needed and valid_provider:
        write_json_atomic(layout.config, launcher_config(result))
    return result


def api_config(data: dict) -> dict:
    """Project launcher state to the existing API's configuration contract."""
    return {key: value for key, value in data.items()
            if key != "provider" and not key.startswith(("_", "launcher_"))}


def launcher_config(data: dict) -> dict:
    """Persist launcher settings plus API settings, without per-run consent."""
    return {key: value for key, value in data.items()
            if key != "provider" and not key.startswith("_")}


def write_json_atomic(path: Path, data: dict, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        _restrict_file(tmp, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(tmp, path)
        _restrict_file(path, mode)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        finally:
            raise


def write_secret(path: Path, secret: str) -> None:
    if not secret or "\n" in secret or "\r" in secret:
        raise LauncherError("Secret must be non-empty and single-line.", stage="secret")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    replaced = False
    try:
        _restrict_file(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(secret + "\n")
        os.replace(tmp, path)
        replaced = True
        _restrict_file(path, 0o600)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
            if replaced:
                path.unlink(missing_ok=True)
        finally:
            raise


def ensure_api_key(layout: Layout, env: Mapping[str, str]) -> str:
    if env.get("FISH_API_KEY"):
        return env["FISH_API_KEY"]
    if layout.api_key.exists():
        return str(layout.api_key)
    write_secret(layout.api_key, secrets.token_urlsafe(32))
    return str(layout.api_key)


def _restrict_file(path: Path, mode: int) -> None:
    if os.name != "nt":
        os.chmod(path, mode)
        return
    user = os.environ.get("USERNAME")
    domain = os.environ.get("USERDOMAIN")
    if not user:
        raise LauncherError("Cannot identify the current Windows user to restrict secret file permissions.",
                            stage="secret_permissions", hint="Set USERNAME and retry from the user session.")
    account = f"{domain}\\{user}" if domain else user
    try:
        result = subprocess.run(["icacls.exe", str(path), "/inheritance:r", "/grant:r", f"{account}:(F)"],
                                capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise LauncherError(f"Could not restrict Windows permissions on {path}: {exc}",
                            stage="secret_permissions", hint="Check that icacls.exe is available.") from exc
    if result.returncode != 0:
        raise LauncherError(f"Could not restrict Windows permissions on {path}: {result.stderr.strip()}",
                            stage="secret_permissions", hint="Repair the file ACL before starting the API.")
