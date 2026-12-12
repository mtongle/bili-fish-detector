from __future__ import annotations

import getpass
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from .config import (DEFAULT_API_BASE, DEFAULT_MODEL, Layout, api_config, ensure_api_key, launcher_config,
                     load_config, write_json_atomic, write_secret)
from .entry import child_command, resource_roots
from .errors import LauncherError
from .hardware import detect_hardware
from .locking import single_instance_lock
from .model import ensure_model, files_valid, model_dir
from .processes import (new_child_identity, owned_process, pid_alive, read_pid,
                        record_child, terminate_owned)
from .providers import (OLLAMA_BASE, api_provider_name, normalize_api_base,
                         ollama_api_base, ollama_root, validate_provider)


def _log(layout: Layout, message: str) -> None:
    layout.ensure()
    with layout.launcher_log.open("a", encoding="utf-8") as stream:
        stream.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")


def _api_url(cfg: dict) -> str:
    host = "127.0.0.1" if cfg["host"] in {"0.0.0.0", "::"} else cfg["host"]
    return f"http://{host}:{int(cfg['port'])}"


def _read_json(path: Path) -> dict | None:
    """Read a trusted launcher record; never guess when it is missing or malformed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _embedded_side_port(cfg: dict) -> int:
    try:
        side_port = int(os.environ.get("FISH_EMBEDDED_PORT", cfg.get("launcher_embedded_port", 8791)))
        if not 1 <= side_port <= 65535:
            raise ValueError("port is outside 1..65535")
    except (TypeError, ValueError) as exc:
        raise LauncherError(f"Invalid embedded port: {exc}", stage="config",
                            hint="Set FISH_EMBEDDED_PORT or launcher_embedded_port to 1..65535.") from exc
    return side_port


def _requested_identity(cfg: dict) -> dict:
    """Describe the instance this invocation would start, independent of any running one."""
    provider = str(cfg["_launcher_provider"])
    identity = {"provider": provider,
                "api_base": normalize_api_base(str(cfg.get("api_base", ""))),
                "model": str(cfg.get("embedding_model", "")),
                "host": str(cfg.get("host")), "port": int(cfg.get("port"))}
    if provider == "embedded":
        side_port = _embedded_side_port(cfg)
        identity.update({"api_base": normalize_api_base(f"http://127.0.0.1:{side_port}/v1"),
                         "model": DEFAULT_MODEL, "sidecar_port": side_port})
    return identity


def _running_identity(layout: Layout, record: dict | None) -> dict:
    """Describe the owned API from corroborating launcher records, not the caller's environment.

    The PID record alone is not an identity: run/api-identity.json must agree on the PID,
    the per-launch token, provider, endpoint, model, host, and port. A hand-edited PID
    record can then no longer relabel an OpenAI instance as embedded (or vice versa).
    """
    api = _read_json(layout.api_config) or {}
    owned = _read_json(layout.api_identity) or {}
    correlated = bool(record and owned and owned.get("pid") == record.get("pid")
                      and owned.get("start_token") == record.get("token"))
    selected = owned.get("launcher_provider") if correlated else None
    provider_known = selected in {"openai", "ollama", "embedded"}
    identity = {"provider": selected if provider_known else "unknown",
                "provider_known": provider_known,
                "api_base": None, "model": None,
                "host": api.get("host"), "port": api.get("port")}
    api_base = api.get("api_base")
    if isinstance(api_base, str) and api_base.strip():
        try:
            identity["api_base"] = normalize_api_base(api_base)
        except ValueError:
            identity["api_base"] = None
    model = api.get("embedding_model")
    if isinstance(model, str) and model.strip():
        identity["model"] = model.strip()
    if provider_known:
        try:
            recorded_base = normalize_api_base(str(owned.get("api_base", "")))
        except ValueError:
            recorded_base = None
        corroborated = (recorded_base is not None and recorded_base == identity["api_base"]
                        and str(owned.get("model", "")) == identity["model"]
                        and str(owned.get("host", "")) == str(identity["host"])
                        and str(owned.get("port", "")) == str(identity["port"]))
        if not corroborated or api.get("embedding_provider") != api_provider_name(selected):
            # A PID record, identity record and run/api-config.json that disagree are not trustworthy.
            identity["provider_known"] = False
            identity["provider"] = "unknown"
    if provider_known and selected == "embedded" and identity["api_base"]:
        try:
            identity["sidecar_port"] = urlsplit(identity["api_base"]).port
        except ValueError:
            identity["sidecar_port"] = None
    return identity


def _identity_complete(identity: dict) -> bool:
    if not identity.get("provider_known") or identity.get("provider") not in {"openai", "ollama", "embedded"}:
        return False
    if not identity.get("api_base") or not identity.get("model"):
        return False
    if identity.get("host") is None or identity.get("port") is None:
        return False
    if identity["provider"] == "embedded" and not identity.get("sidecar_port"):
        return False
    return True


def _identity_conflicts(requested: dict, running: dict) -> list[dict]:
    conflicts = []
    for field in ("provider", "api_base", "model", "host", "port", "sidecar_port"):
        if field not in requested:
            continue
        want, have = requested[field], running.get(field)
        if field in {"host", "port"}:
            want, have = str(want), str(have)
        if want != have:
            conflicts.append({"field": field, "running": have, "requested": want})
    return conflicts


def _conflict_error(conflicts: list[dict], layout: Layout) -> LauncherError:
    detail = ", ".join(f"{item['field']} running={item['running']!r} requested={item['requested']!r}"
                       for item in conflicts)
    return LauncherError(
        f"The launcher-owned API is already running with a different configuration ({detail}).",
        stage="config_conflict",
        hint=(f"Run fish-detector stop, then start again so {layout.api_config} and the owned API "
              "use the requested provider; the running process was not modified."))


def http_json(url: str, *, method: str = "GET", payload: dict | None = None,
              key: str | None = None, timeout: float = 1.5) -> tuple[int, dict | None]:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["X-API-Key"] = key
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            try:
                return response.status, json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return response.status, None
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = None
        return exc.code, body
    except (OSError, TimeoutError, urllib.error.URLError):
        return 0, None


def _port_open(host: str, port: int) -> bool:
    host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _env_for_child(layout: Layout, cfg: dict, *, api_key: str, emb_key: str,
                   api_base: str, model: str, provider: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["FISH_CONFIG"] = str(layout.api_config)
    env["FISH_API_KEY"] = api_key
    env["FISH_API_BASE"] = normalize_api_base(api_base)
    env["FISH_EMB_MODEL"] = model
    selected = os.environ.get("FISH_EMBEDDING_PROVIDER") or provider or cfg.get("launcher_provider", "openai")
    env["FISH_EMB_PROVIDER"] = api_provider_name(selected)
    env["FISH_EMBEDDING_PROVIDER"] = selected
    env["FISH_EMB_KEY"] = emb_key
    env["FISH_HOST"] = str(cfg["host"])
    env["FISH_PORT"] = str(cfg["port"])
    if os.environ.get("FISH_MODEL_PATH"):
        env["FISH_MODEL_PATH"] = os.environ["FISH_MODEL_PATH"]
    elif cfg.get("model_path"):
        env["FISH_MODEL_PATH"] = str(cfg["model_path"])
    resource_root = getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parents[2]
    env.setdefault("FISH_RESOURCE_ROOT", str(resource_root))
    launcher_root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = launcher_root + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _spawn(layout: Layout, role: str, env: dict[str, str]) -> dict:
    token, marker = new_child_identity(role)
    command = child_command(role, token, marker)
    logfile = layout.server_log if role == "api" else layout.launcher_log
    stream = logfile.open("a", encoding="utf-8")
    try:
        root = os.environ.get("FISH_RESOURCE_ROOT") or str(
            getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parents[2])
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" else {"start_new_session": True}
        process = subprocess.Popen(command, env=env, cwd=root, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=stream, **kwargs)
    except OSError as exc:
        stream.close()
        raise LauncherError(f"Could not start {role} process: {exc}", stage=f"start_{role}",
                            hint=f"Read {logfile} and check the packaged runtime dependencies.") from exc
    record_path = layout.api_pid if role == "api" else layout.embedder_pid
    try:
        record = record_child(record_path, process.pid, role, marker, token)
        record["_launcher_provider"] = env.get("FISH_EMBEDDING_PROVIDER", env.get("FISH_EMB_PROVIDER", "openai"))
        write_json_atomic(record_path, record)
        if role == "api":
            write_json_atomic(layout.api_identity, {
                "pid": int(record["pid"]), "start_token": record["token"],
                "launcher_provider": record["_launcher_provider"],
                "api_base": normalize_api_base(env["FISH_API_BASE"]),
                "model": env["FISH_EMB_MODEL"], "host": env["FISH_HOST"],
                "port": int(env["FISH_PORT"])})
    except Exception as exc:
        process.terminate()
        process.wait(timeout=5)
        stream.close()
        if isinstance(exc, LauncherError):
            raise
        raise LauncherError(f"Could not persist {role} PID ownership record: {exc}", stage="pid_record",
                            hint=f"Check permissions for {record_path.parent}.") from exc
    stream.close()
    return record


def _record_owned(record: dict | None) -> bool:
    return bool(record and not record.get("invalid") and pid_alive(int(record.get("pid", 0)))
                and owned_process(record))


def _prepare_pid(path: Path, role: str, identity_path: Path | None = None) -> dict | None:
    record = read_pid(path)
    if not record:
        return None
    if record.get("invalid"):
        raise LauncherError(f"Invalid {role} PID record at {path}.", stage="pid_record",
                            hint="Inspect the file manually; the launcher will not infer process ownership.")
    pid = int(record["pid"])
    if not pid_alive(pid):
        path.unlink(missing_ok=True)
        if identity_path is not None:
            identity_path.unlink(missing_ok=True)
        return None
    if not owned_process(record):
        raise LauncherError(f"Refusing to act on PID {pid}: it does not match the recorded launcher command/start token.",
                            stage="pid_conflict",
                            hint=f"No process was signalled. Inspect {path} and the PID command manually.")
    return record


def _api_key_source(layout: Layout) -> str:
    return ensure_api_key(layout, os.environ)


def _embedding_key_source(layout: Layout, provider: str) -> str:
    value = os.environ.get("FISH_EMB_KEY")
    if value:
        return value
    if provider == "ollama":
        return ""
    if layout.embedding_key.exists():
        return str(layout.embedding_key)
    if provider == "embedded":
        write_secret(layout.embedding_key, secrets.token_urlsafe(24))
        return str(layout.embedding_key)
    return ""


def _config_without_private(data: dict) -> dict:
    return launcher_config(data)


def first_run_setup(layout: Layout, cfg: dict, *, input_fn=input, secret_input_fn=None,
                    output_fn=print) -> dict:
    secret_input_fn = secret_input_fn or getpass.getpass
    def ask(prompt):
        try:
            return input_fn(prompt)
        except EOFError as exc:
            raise LauncherError("First-run setup needs interactive input.", stage="first_run",
                                hint="Run in a terminal, use the first-run window, or configure provider environment variables.") from exc
    output_fn("Fish detector first-run setup")
    selected = os.environ.get("FISH_EMBEDDING_PROVIDER")
    if selected:
        if selected not in {"openai", "ollama", "embedded"}:
            raise LauncherError(f"Unsupported FISH_EMBEDDING_PROVIDER={selected!r}.", stage="first_run")
        provider = selected
        output_fn(f"Using explicitly selected provider: {provider}")
    else:
        output_fn("Choose an embedding provider: [1] openai-compatible  [2] Ollama  [3] embedded local int8")
        choice = ask("Provider [1/2/3]: ").strip() or "1"
        provider = {"1": "openai", "2": "ollama", "3": "embedded"}.get(choice)
        if provider is None:
            raise LauncherError("Choose 1, 2, or 3.", stage="first_run", hint="Run start again and select a provider.")
    cfg["_launcher_provider"] = provider
    cfg["launcher_provider"] = provider
    cfg["embedding_provider"] = api_provider_name(provider)
    if provider == "openai":
        cfg["api_base"] = os.environ.get("FISH_API_BASE") or ask(
            f"OpenAI-compatible base [{cfg.get('api_base')}]: ").strip() or cfg.get("api_base")
        cfg["embedding_model"] = os.environ.get("FISH_EMB_MODEL") or ask(
            f"Embedding model [{cfg.get('embedding_model')}]: ").strip() or cfg.get("embedding_model")
        if not os.environ.get("FISH_EMB_KEY"):
            try:
                key = secret_input_fn("Embedding client key: ").strip()
            except EOFError as exc:
                raise LauncherError("External embedding key was not entered.", stage="first_run",
                                    hint="Set FISH_EMB_KEY or choose embedded local mode.") from exc
            if not key:
                raise LauncherError("An external embedding key is required for openai provider.", stage="first_run",
                                    hint="Run start again and enter FISH_EMB_KEY or choose embedded local mode.")
            write_secret(layout.embedding_key, key)
    elif provider == "ollama":
        cfg["api_base"] = os.environ.get("FISH_API_BASE", ollama_api_base(os.environ.get("FISH_OLLAMA_BASE", OLLAMA_BASE)))
        cfg["embedding_model"] = os.environ.get("FISH_EMB_MODEL") or ask(
            f"Exact Ollama model [{cfg.get('embedding_model')}]: ").strip() or cfg.get("embedding_model")
        _embedding_key_source(layout, provider)
    else:
        cfg["api_base"] = "http://127.0.0.1:8791/v1"
        cfg["embedding_model"] = "embeddinggemma-2:latest"
        _embedding_key_source(layout, provider)
        path = model_dir(os.environ, layout.models)
        if not files_valid(path) and os.environ.get("FISH_EMBEDDED_ALLOW_DOWNLOAD") != "1":
            answer = ask("Download the verified 346 MB int8 model now? [y/N]: ").strip().lower()
            cfg["_allow_model_download"] = answer in {"y", "yes"}
    write_json_atomic(layout.config, _config_without_private(cfg))
    output_fn(f"Saved configuration to {layout.config}. API identity key is generated by the launcher and never printed.")
    return cfg


def _effective_config(layout: Layout) -> dict:
    cfg = load_config(layout)
    selected = os.environ.get("FISH_EMBEDDING_PROVIDER") or cfg.get("launcher_provider", "openai")
    if not isinstance(selected, str) or selected not in {"openai", "ollama", "embedded"}:
        raise LauncherError(f"Unsupported launcher_provider {selected!r}.", stage="config",
                            hint="Set launcher_provider to openai, ollama, or embedded.")
    cfg["_launcher_provider"] = selected
    cfg["launcher_provider"] = selected
    cfg["host"] = os.environ.get("FISH_HOST", cfg.get("host", "127.0.0.1"))
    try:
        cfg["port"] = int(os.environ.get("FISH_PORT", cfg.get("port", 8790)))
        if not 1 <= cfg["port"] <= 65535:
            raise ValueError("port is outside 1..65535")
    except (TypeError, ValueError) as exc:
        raise LauncherError(f"Invalid API port: {exc}", stage="config", hint="Set FISH_PORT to an integer from 1 to 65535.") from exc
    cfg["api_base"] = os.environ.get("FISH_API_BASE", cfg.get("api_base", ""))
    cfg["embedding_model"] = os.environ.get("FISH_EMB_MODEL", cfg.get("embedding_model", "embeddinggemma-2:latest"))
    if selected == "ollama" and not os.environ.get("FISH_API_BASE"):
        if os.environ.get("FISH_OLLAMA_BASE"):
            cfg["api_base"] = ollama_api_base(os.environ["FISH_OLLAMA_BASE"])
        elif str(cfg.get("api_base") or "").strip() in {"", DEFAULT_API_BASE}:
            # An empty or legacy OpenAI placeholder is not a saved Ollama endpoint.
            cfg["api_base"] = ollama_api_base(OLLAMA_BASE)
    cfg["api_base"] = normalize_api_base(str(cfg["api_base"]))
    cfg["embedding_provider"] = api_provider_name(selected)
    return cfg


def status(layout: Layout, *, include_hardware: bool = True) -> dict:
    cfg = _effective_config(layout)
    api_record = read_pid(layout.api_pid)
    embed_record = read_pid(layout.embedder_pid)
    api_alive = _record_owned(api_record)
    embed_alive = _record_owned(embed_record)
    requested = _requested_identity(cfg)
    running = _running_identity(layout, api_record) if api_alive else None
    base = _api_url(cfg)
    if running and _identity_complete(running):
        identity_source = "running"
        provider = running["provider"]
        model = running["model"]
        conflicts = _identity_conflicts(requested, running)
        config_state = "conflict" if conflicts else "match"
        host = "127.0.0.1" if running["host"] in {"0.0.0.0", "::"} else running["host"]
        base = f"http://{host}:{int(running['port'])}"
    elif api_alive:
        identity_source = "unknown"
        provider = model = "unknown"
        conflicts = []
        config_state = "unknown"
    else:
        identity_source = "requested"
        provider = requested["provider"]
        model = requested["model"]
        conflicts = []
        config_state = "not_running"
    health_code, health = http_json(base + "/health", timeout=1.0)
    api_ready = health_code == 200 and isinstance(health, dict) and health.get("status") in {"ok", "degraded"}
    deep = None
    if api_alive and api_ready:
        _, deep = http_json(base + "/health?deep=1", timeout=8.0)
    probe = deep.get("embedding_probe") if isinstance(deep, dict) else None
    identity_mismatch = None
    live_embedding = deep.get("embedding") if isinstance(deep, dict) else None
    if running and _identity_complete(running) and isinstance(live_embedding, dict):
        live_model = live_embedding.get("model")
        live_base = live_embedding.get("api_base")
        if isinstance(live_model, str) and live_model and live_model != running["model"]:
            identity_mismatch = (f"The running API reports embedding model {live_model!r}, but the persisted "
                                 f"launcher identity records {running['model']!r}.")
        elif isinstance(live_base, str) and live_base.strip():
            try:
                live_normalized = normalize_api_base(live_base)
            except ValueError:
                live_normalized = live_base
            if live_normalized != running["api_base"]:
                identity_mismatch = (f"The running API reports embedding base {live_base!r}, but the persisted "
                                     f"launcher identity records {running['api_base']!r}.")
    identity_known = bool(running is not None and _identity_complete(running))
    embedding_ready = bool(api_alive and api_ready and identity_known and identity_mismatch is None
                           and isinstance(probe, dict) and probe.get("ok") is True)
    if not api_alive:
        model_state = "api_process_not_owned_or_not_running"
    elif not api_ready:
        model_state = "api_process_alive_health_not_ready"
    elif not identity_known:
        model_state = "running_identity_unknown"
    elif identity_mismatch:
        model_state = "running_identity_mismatch"
    elif embedding_ready:
        model_state = "ready"
    elif probe:
        model_state = "embedding_probe_failed"
    else:
        model_state = "embedding_probe_unknown"
    failure = None
    if not api_alive:
        failure = {"stage": "process_not_running", "hint": "Run fish-detector start to launch the owned API.",
                   "message": "No launcher-owned API process is running."}
    elif not api_ready:
        failure = {"stage": "api_not_ready", "hint": f"Read {layout.server_log}",
                   "message": "The owned API process is alive but /health is not ready."}
    elif not identity_known:
        failure = {"stage": "running_identity_unknown",
                   "hint": (f"Inspect {layout.api_pid} and {layout.api_identity}, then run "
                            "fish-detector stop and start again."),
                   "message": ("The owned API process is alive, but its PID and identity records "
                               "do not corroborate the provider, endpoint, model, host, and port; "
                               "readiness is not claimed.")}
    elif identity_mismatch:
        failure = {"stage": "running_identity_mismatch",
                   "hint": f"Inspect {layout.api_config}, then run fish-detector stop and start again.",
                   "message": identity_mismatch}
    elif not embedding_ready:
        details = (probe or {}).get("error") if isinstance(probe, dict) else None
        failure = {"stage": "embedding_not_ready", "hint": f"Check provider/model configuration and {layout.server_log}",
                   "message": str(details or "Basic /health returned 200, but deep embedding probe did not pass.")}
    runtime = None
    runtime_failure = None
    if provider == "ollama":
        if identity_source == "running" and running.get("api_base"):
            ollama_base = ollama_root(str(running["api_base"]))
        elif requested.get("api_base"):
            ollama_base = ollama_root(str(requested["api_base"]))
        else:
            ollama_base = ollama_root(os.environ.get("FISH_OLLAMA_BASE", OLLAMA_BASE))
        code, runtime = http_json(ollama_base + "/api/ps", timeout=0.8)
        if code != 200:
            runtime = None
            runtime_failure = "Ollama runtime probe failed."
    hardware = detect_hardware(provider=provider, model=model, runtime=runtime) if include_hardware else {}
    if runtime_failure and include_hardware:
        hardware["runtime_probe_state"] = "unknown"
        hardware["runtime_probe_reason"] = runtime_failure
    report_host = running["host"] if identity_source == "running" else cfg["host"]
    report_port = int(running["port"]) if identity_source == "running" else int(cfg["port"])
    return {"process_alive": api_alive, "embedder_process_alive": embed_alive,
            "api_ready": api_ready, "embedding_ready": embedding_ready,
            "provider": provider, "model": model, "model_state": model_state,
            "hardware": hardware, "log_path": str(layout.server_log),
            "launcher_log_path": str(layout.launcher_log), "data_dir": str(layout.root),
            "port": report_port, "host": report_host,
            "requested_provider": requested["provider"],
            "identity_source": identity_source,
            "config_state": config_state,
            "config_conflicts": conflicts,
            "semantic_contract": {"input": "bare text, stripped, first 600 characters",
                                  "normalization": "L2 after provider response",
                                  "semantic_compatibility": ("unverified" if provider == "ollama"
                                                             else "repository embedded int8" if provider == "embedded"
                                                             else "external provider; validate against deployment" if provider == "openai"
                                                             else "unknown; stop and restart to record the running identity")},
            "health": health if isinstance(health, dict) else None,
            "deep_health": deep if isinstance(deep, dict) else None,
            "stage": failure["stage"] if failure else None,
            "hint": failure["hint"] if failure else None,
            "failure": failure}


def _validate_selected_provider(layout: Layout, cfg: dict, provider: str, key_source: str) -> dict:
    return validate_provider(provider, api_base=cfg["api_base"], model=cfg["embedding_model"],
                             key_source=key_source, timeout=6.0,
                             ollama_base=os.environ.get("FISH_OLLAMA_BASE", OLLAMA_BASE))


def _unsupported_override() -> LauncherError:
    return LauncherError(
        "The --allow-unverified-model override is unsupported: the pinned API (9c9d569) accepts only "
        "Ollama model 'embeddinggemma-2:latest' and rejects alternate tags at startup.",
        stage="unsupported_option",
        hint=("Remove --allow-unverified-model (and allow_unverified_model from config.json) and use the "
              "exact default tag; no API process was started."))


def _stop_started(layout: Layout, path: Path) -> None:
    record = read_pid(path)
    if record and not record.get("invalid") and pid_alive(int(record["pid"])) and owned_process(record):
        terminate_owned(record)
    path.unlink(missing_ok=True)
    if path == layout.api_pid:
        layout.api_identity.unlink(missing_ok=True)


def start(layout: Layout, *, download: bool = False, degraded: bool = False,
          interactive: bool = False, allow_unverified_model: bool = False,
          gui_setup: bool = False, input_fn=input, secret_input_fn=None, output_fn=print) -> dict:
    if allow_unverified_model:
        raise _unsupported_override()
    layout.ensure()
    api_child_started = False
    sidecar_started = False
    with single_instance_lock(layout.lock):
        cfg = load_config(layout)
        if cfg.get("allow_unverified_model"):
            raise _unsupported_override()
        first_run_download = False
        if not layout.config.exists() and interactive:
            if gui_setup:
                try:
                    from .setup_ui import first_run_gui
                except ImportError as exc:
                    raise LauncherError(f"First-run window is unavailable: {exc}", stage="first_run_gui",
                                        hint="Package tkinter/Tcl, or run fish-detector start in a terminal.") from exc
                cfg = first_run_gui(layout, cfg)
            else:
                cfg = first_run_setup(layout, cfg, input_fn=input_fn, secret_input_fn=secret_input_fn,
                                      output_fn=output_fn)
            first_run_download = bool(cfg.get("_allow_model_download"))
        cfg = _effective_config(layout)
        provider = cfg["_launcher_provider"]
        if provider not in {"openai", "ollama", "embedded"}:
            raise LauncherError(f"Unsupported provider {provider!r}.", stage="provider_config",
                                hint="Choose openai, ollama, or embedded explicitly.")
        if provider == "ollama" and str(cfg["embedding_model"]) != DEFAULT_MODEL:
            raise LauncherError(
                f"Ollama model {cfg['embedding_model']!r} is unsupported: the pinned API (9c9d569) requires "
                f"the exact tag {DEFAULT_MODEL!r}.",
                stage="model_identity",
                hint=("Set FISH_EMB_MODEL or embedding_model to embeddinggemma-2:latest; alternate tags "
                      "cannot be enabled and no API process was started."))
        if cfg["host"] not in {"127.0.0.1", "localhost", "::1"}:
            warning = f"WARNING: binding API to non-loopback host {cfg['host']!r}."
            output_fn(warning)
            _log(layout, warning)

        if provider == "embedded":
            variant = os.environ.get("FISH_EMBEDDED_VARIANT", "int8")
            if variant != "int8":
                raise LauncherError(f"Unsupported embedded variant {variant!r}; this launcher only validates int8.",
                                    stage="model_variant", hint="Set FISH_EMBEDDED_VARIANT=int8; q4 is not used as a fallback.")

        api_record = _prepare_pid(layout.api_pid, "API", layout.api_identity)
        side_record = _prepare_pid(layout.embedder_pid, "embedder")
        if api_record:
            running = _running_identity(layout, api_record)
            if not _identity_complete(running):
                raise LauncherError(
                    "A launcher-owned API is running, but its persisted identity is missing or unreadable; refusing to reuse it.",
                    stage="running_identity_unknown",
                    hint=(f"Inspect {layout.api_pid} and {layout.api_config}, then run fish-detector stop "
                          "and start again; the running process was not modified."))
            conflicts = _identity_conflicts(_requested_identity(cfg), running)
            if conflicts:
                raise _conflict_error(conflicts, layout)
            current = status(layout, include_hardware=False)
            if current["api_ready"] and (current["embedding_ready"] or degraded):
                current["reused"] = True
                current["degraded"] = not current["embedding_ready"]
                return current
            raise LauncherError("An API process owned by this launcher exists, but readiness validation failed.",
                                stage=current.get("stage") or "api_not_ready",
                                hint=f"Read {layout.server_log}; use start --degraded only when degraded service is intentional.")

        if _port_open(cfg["host"], int(cfg["port"])):
            _log(layout, f"Port conflict at {cfg['host']}:{cfg['port']}; no process was signalled.")
            raise LauncherError(f"Port {cfg['host']}:{cfg['port']} is occupied by an unrelated process.", stage="port_conflict",
                                hint="Choose another FISH_PORT; the launcher will never kill an unrelated process.")
        api_key = _api_key_source(layout)
        emb_key = _embedding_key_source(layout, provider)
        cfg_to_save = _config_without_private(cfg)
        api_base = cfg["api_base"]
        model = cfg["embedding_model"]

        try:
            if provider == "embedded":
                allow = download or os.environ.get("FISH_EMBEDDED_ALLOW_DOWNLOAD") == "1" or first_run_download
                offline = os.environ.get("FISH_EMBEDDED_OFFLINE") == "1"
                model_env = dict(os.environ)
                if cfg.get("launcher_embedded_model_dir"):
                    model_env.setdefault("FISH_EMBEDDED_MODEL_DIR", str(cfg["launcher_embedded_model_dir"]))
                selected_dir = ensure_model(model_dir(model_env, layout.models), allow_download=allow, offline=offline).resolve()
                if not emb_key:
                    emb_key = _embedding_key_source(layout, provider)
                side_port = _embedded_side_port(cfg)
                api_base = f"http://127.0.0.1:{side_port}/v1"
                model = "embeddinggemma-2:latest"
                cfg_to_save["api_base"] = api_base
                cfg_to_save["embedding_model"] = model
                cfg_to_save["launcher_embedded_port"] = side_port
                cfg_to_save["launcher_embedded_model_dir"] = str(selected_dir)
                side_env = _env_for_child(layout, cfg, api_key=api_key, emb_key=emb_key,
                                          api_base=api_base, model=model, provider="embedded")
                side_env["FISH_EMBEDDED_MODEL_DIR"] = str(selected_dir)
                side_env["FISH_EMBEDDED_PORT"] = str(side_port)
                side_env["FISH_EMBEDDED_VARIANT"] = "int8"
                side_env["FISH_EMBEDDED_OFFLINE"] = "1"
                side_port_open = _port_open("127.0.0.1", side_port)
                if side_record:
                    if side_port_open:
                        sidecar_started = False
                    else:
                        raise LauncherError("A launcher-owned embedded sidecar process exists but its health port is closed.",
                                            stage="sidecar_not_ready",
                                            hint=f"Read {layout.launcher_log}; run stop after checking the recorded PID.")
                elif side_port_open:
                    raise LauncherError(f"Embedded sidecar port 127.0.0.1:{side_port} is occupied.",
                                        stage="sidecar_port_conflict", hint="Choose FISH_EMBEDDED_PORT or stop its owner manually.")
                else:
                    _spawn(layout, "embedder", side_env)
                    sidecar_started = True
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    code, side_health = http_json(f"http://127.0.0.1:{side_port}/health", timeout=1.0)
                    if code == 200 and isinstance(side_health, dict) and side_health.get("model_loaded"):
                        break
                    time.sleep(0.2)
                else:
                    raise LauncherError(f"Embedded sidecar did not become ready; read {layout.launcher_log}.",
                                        stage="embedding_start",
                                        hint="Install numpy, onnxruntime, and tokenizers in the launcher runtime; verify the exact int8 model files.")
            elif provider == "ollama":
                # _effective_config already resolved FISH_API_BASE > FISH_OLLAMA_BASE > saved endpoint.
                if not emb_key:
                    emb_key = _embedding_key_source(layout, provider)
            cfg_to_save["embedding_provider"] = api_provider_name(provider)
            cfg_to_save["api_base"] = api_base
            cfg_to_save["embedding_model"] = model
            cfg_to_save.pop("allow_unverified_model", None)
            write_json_atomic(layout.config, cfg_to_save)
            validation = _validate_selected_provider(layout, cfg_to_save, provider, emb_key)
            _log(layout, f"Provider validation passed: {provider} model={model} dimensions={validation['dimensions']}.")
        except LauncherError as exc:
            _log(layout, f"Provider stage {exc.stage} failed: {exc}. {exc.hint}")
            if not degraded:
                if sidecar_started:
                    _stop_started(layout, layout.embedder_pid)
                raise
            _log(layout, f"Continuing under explicit degraded policy after {exc.stage}.")

        write_json_atomic(layout.api_config, api_config(cfg_to_save))
        api_env = _env_for_child(layout, cfg_to_save, api_key=api_key, emb_key=emb_key,
                                 api_base=api_base, model=model, provider=provider)
        try:
            _spawn(layout, "api", api_env)
            api_child_started = True
            deadline = time.monotonic() + 45
            last = {}
            while time.monotonic() < deadline:
                last = status(layout, include_hardware=False)
                if last["api_ready"] and (last["embedding_ready"] or degraded):
                    last["reused"] = False
                    last["degraded"] = not last["embedding_ready"]
                    return last
                if not last["process_alive"]:
                    break
                time.sleep(0.25)
            last = status(layout, include_hardware=False)
            if degraded and last["process_alive"]:
                last["degraded"] = True
                return last
            raise LauncherError("API health or deep embedding probe did not become ready.",
                                stage=last.get("stage") or "api_start",
                                hint=f"Basic /health is not proof of embedding readiness; inspect {layout.server_log}.")
        except LauncherError:
            if not degraded:
                if api_child_started:
                    _stop_started(layout, layout.api_pid)
                if sidecar_started:
                    _stop_started(layout, layout.embedder_pid)
            raise


def stop(layout: Layout) -> dict:
    layout.ensure()
    stopped = []
    errors = []
    with single_instance_lock(layout.lock):
        for path in (layout.api_pid, layout.embedder_pid):
            record = read_pid(path)
            if not record:
                continue
            if record.get("invalid"):
                errors.append(f"Invalid PID record: {path}")
                _log(layout, f"Stop refused: invalid PID record {path}.")
                continue
            try:
                if pid_alive(int(record["pid"])) and not owned_process(record):
                    raise LauncherError(f"Refusing to stop PID {record['pid']}: command/start token mismatch.",
                                        stage="stop_refused")
                terminate_owned(record)
                path.unlink(missing_ok=True)
                if path == layout.api_pid:
                    layout.api_identity.unlink(missing_ok=True)
                stopped.append(record.get("role", path.name))
            except LauncherError as exc:
                _log(layout, f"Stop refused for PID {record.get('pid')}: {exc}")
                errors.append(str(exc))
    if errors:
        raise LauncherError("; ".join(errors), stage="stop_refused", hint=f"Read {layout.launcher_log}")
    return {"stopped": stopped, "status": status(layout, include_hardware=False)}


def doctor(layout: Layout) -> dict:
    cfg = _effective_config(layout)
    checks = []
    def add(name, ok, detail, action):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail), "next_action": action})

    add("dependencies", sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}",
        "Use Python 3.10 or newer.")
    try:
        import importlib.util
        numpy_available = importlib.util.find_spec("numpy") is not None
    except (ImportError, ValueError):
        numpy_available = False
    add("api_dependencies", numpy_available, "numpy required by server/server_api.py",
        "Install server/requirements.txt in the launcher environment or include numpy in the frozen bundle.")
    add("config", layout.config.exists(), str(layout.config),
        "Run start in a terminal for first-run setup or provide FISH_CONFIG.")
    roots = resource_roots()
    api_script = any((root / "server/server_api.py").is_file() for root in roots)
    add("api_script", api_script, "existing server/server_api.py", "Set FISH_SERVER_SCRIPT to the packaged API script.")
    classifier = any((root / "model/semantic_lgb.json").is_file() for root in roots)
    add("classifier_model", classifier, "model/semantic_lgb.json", "Package the existing model asset with the launcher.")
    api_record = read_pid(layout.api_pid)
    owned_api = _record_owned(api_record)
    port_open = _port_open(cfg["host"], int(cfg["port"]))
    add("port", owned_api or not port_open, f"{cfg['host']}:{cfg['port']}" + (" (launcher-owned)" if owned_api else ""),
        "Choose FISH_PORT if an unrelated service owns this port.")
    provider = cfg["_launcher_provider"]
    model = str(cfg["embedding_model"])
    emb_key = os.environ.get("FISH_EMB_KEY")
    if not emb_key and provider != "ollama" and layout.embedding_key.exists():
        emb_key = str(layout.embedding_key)
    model_ok = True
    if provider == "embedded":
        model_env = dict(os.environ)
        if cfg.get("launcher_embedded_model_dir"):
            model_env.setdefault("FISH_EMBEDDED_MODEL_DIR", str(cfg["launcher_embedded_model_dir"]))
        selected = model_dir(model_env, layout.models)
        model_ok = files_valid(selected)
        add("model", model_ok, f"{selected} (int8 exact manifest)",
            "Run start --download after reviewing the 346 MB int8 model or set FISH_EMBEDDED_MODEL_DIR.")
        try:
            import importlib.util
            deps = all(importlib.util.find_spec(name) is not None for name in ("numpy", "onnxruntime", "tokenizers"))
        except (ImportError, ValueError):
            deps = False
        add("provider_dependencies", deps, "numpy, onnxruntime, tokenizers",
            "Install the launcher embedded extra or include these modules in the frozen bundle.")
        if os.environ.get("FISH_EMBEDDED_VARIANT", "int8") != "int8":
            add("variant", False, os.environ["FISH_EMBEDDED_VARIANT"], "Set FISH_EMBEDDED_VARIANT=int8; q4 is not an automatic fallback.")
        try:
            validate_provider(provider, api_base=str(cfg["api_base"]), model=model, key_source=emb_key)
            provider_ok = True
            provider_detail = "embedded sidecar passed actual embeddings validation"
            provider_action = "No action required."
        except LauncherError as exc:
            provider_ok = False
            provider_detail = f"{exc.stage}: {exc}"
            provider_action = exc.hint or "Start the sidecar after verifying the model and dependencies."
        add("provider", provider_ok, provider_detail, provider_action)
    else:
        try:
            validate_provider(provider, api_base=str(cfg["api_base"]), model=model, key_source=emb_key,
                              ollama_base=os.environ.get("FISH_OLLAMA_BASE", OLLAMA_BASE))
            provider_ok = True; provider_detail = f"{provider}/{model}: embeddings response validated"
        except LauncherError as exc:
            provider_ok = False; provider_detail = f"{exc.stage}: {exc}"
            provider_action = exc.hint or "Review the provider and model configuration."
        else:
            provider_action = "No action required."
        add("provider", provider_ok, provider_detail, provider_action)
        add("model", provider_ok, f"{provider} model {model}", provider_action)
    hardware = detect_hardware(provider=provider, model=model)
    add("gpu", True, f"{hardware.get('probe_state')}: {hardware.get('reason')}",
        "GPU detection is best effort; CPU fallback remains available.")
    status_result = status(layout, include_hardware=False)
    add("api_health", status_result["api_ready"], "GET /health", "Run start and inspect logs/server.log.")
    add("embedding_probe", status_result["embedding_ready"], "GET /health?deep=1", "Fix provider readiness; basic /health is not embedding readiness.")
    if status_result.get("config_state") == "conflict":
        fields = ", ".join(str(item.get("field")) for item in status_result.get("config_conflicts", []))
        add("running_config", False, f"running API differs from the requested configuration: {fields}",
            "Run fish-detector stop, then start again with the requested provider.")
    elif status_result.get("process_alive") and status_result.get("identity_source") == "unknown":
        add("running_config", False, "the running API identity is not recorded",
            "Run fish-detector stop and start again to record the running identity.")
    else:
        add("running_config", True,
            f"source={status_result.get('identity_source')} state={status_result.get('config_state')}",
            "No action required.")
    failed = [item for item in checks if not item["ok"]]
    return {"ok": not failed, "checks": checks, "hardware": hardware,
            "provider": status_result.get("provider", provider),
            "model": status_result.get("model", model), "log_path": str(layout.launcher_log),
            "safe_next_actions": [item["next_action"] for item in failed]}
