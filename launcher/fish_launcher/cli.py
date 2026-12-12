from __future__ import annotations

import argparse
import json
import os
import sys

from .config import Layout
from .entry import serve_api
from .errors import LauncherError
from .lifecycle import doctor, start, status, stop
from .sidecar import serve_embedder
from .trust import configure_frozen_tls


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="fish-detector", description="Local fish-detector launcher")
    ap.add_argument("--data-dir", help="Override FISH_DATA_DIR for this invocation")
    sub = ap.add_subparsers(dest="command")
    s = sub.add_parser("start", help="Start the API and selected embedding provider")
    s.add_argument("--download", action="store_true", help="Explicitly allow the verified embedded model download")
    s.add_argument("--degraded", action="store_true", help="Keep the API process alive when readiness validation fails")
    s.add_argument("--interactive", action="store_true", help="Run first-run provider setup")
    s.add_argument("--allow-unverified-model", action="store_true", help="Unsupported: the pinned API requires embeddinggemma-2:latest; this now fails closed before spawning")
    for name in ("status", "doctor"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true", help="Emit machine-readable JSON on stdout")
    sub.add_parser("stop", help="Stop only launcher-owned API and embedded sidecar processes")
    # Internal entry points are deliberately hidden from normal help.
    ap.add_argument("--serve-api", nargs=2, metavar=("MARKER", "TOKEN"), help=argparse.SUPPRESS)
    ap.add_argument("--serve-embedder", nargs=2, metavar=("MARKER", "TOKEN"), help=argparse.SUPPRESS)
    return ap


def _emit(value, machine: bool = False) -> None:
    if machine:
        sys.stdout.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in {"health", "hardware", "failure"}:
                continue
            sys.stdout.write(f"{key}: {item}\n")
    else:
        sys.stdout.write(str(value) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = parser()
    args = ap.parse_args(argv)
    if not args.command and not (args.serve_api or args.serve_embedder):
        ap.print_help(sys.stderr)
        return 2
    if args.data_dir:
        os.environ["FISH_DATA_DIR"] = args.data_dir
    layout = Layout.from_env()
    try:
        configure_frozen_tls()
        if args.serve_api:
            return serve_api()
        if args.serve_embedder:
            return serve_embedder()
        if args.command == "start":
            first_run = not layout.config.exists()
            has_provider_env = bool(os.environ.get("FISH_EMBEDDING_PROVIDER"))
            interactive = bool(args.interactive or (first_run and (sys.stdin.isatty() or not has_provider_env)))
            gui_setup = bool(first_run and not sys.stdin.isatty() and not has_provider_env)
            result = start(layout, download=args.download, degraded=args.degraded, interactive=interactive,
                           gui_setup=gui_setup, allow_unverified_model=args.allow_unverified_model)
            _emit(result)
            return 0 if result.get("api_ready") or args.degraded else 1
        if args.command == "stop":
            _emit(stop(layout))
            return 0
        if args.command == "status":
            result = status(layout)
            _emit(result, machine=args.json)
            return 0 if result.get("api_ready") else 1
        if args.command == "doctor":
            result = doctor(layout)
            _emit(result, machine=args.json)
            return 0 if result.get("ok") else 1
    except LauncherError as exc:
        payload = {"ok": False, "stage": exc.stage, "hint": exc.hint, "error": str(exc),
                   "log_path": str(layout.launcher_log)}
        if getattr(args, "json", False):
            if args.command == "status":
                payload.update({"process_alive": False, "api_ready": False, "embedding_ready": False,
                                "provider": os.environ.get("FISH_EMBEDDING_PROVIDER", "openai"),
                                "model": os.environ.get("FISH_EMB_MODEL", "embeddinggemma-2:latest"),
                                "model_state": exc.stage, "hardware": {}})
            elif args.command == "doctor":
                payload.update({"checks": [
                                             {"name": "dependencies", "ok": False, "detail": "doctor could not load config", "next_action": "Use Python 3.10+."},
                                             {"name": "config", "ok": False, "detail": str(exc), "next_action": exc.hint or "Fix the launcher configuration."},
                                             {"name": "port", "ok": False, "detail": "unknown", "next_action": "Fix config before checking the port."},
                                             {"name": "provider", "ok": False, "detail": "unknown", "next_action": "Fix config before checking provider."},
                                             {"name": "model", "ok": False, "detail": "unknown", "next_action": "Fix config before checking model."},
                                             {"name": "gpu", "ok": True, "detail": "unknown", "next_action": "CPU fallback is safe."}],
                                "safe_next_actions": [exc.hint] if exc.hint else []})
            sys.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        else:
            sys.stderr.write(f"fish-detector [{exc.stage}]: {exc}\n")
            if exc.hint:
                sys.stderr.write(f"hint: {exc.hint}\n")
            sys.stderr.write(f"log: {layout.launcher_log}\n")
        return 1
    return 2
