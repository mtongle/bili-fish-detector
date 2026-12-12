from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fish_launcher.cli import main
from fish_launcher import __version__
from fish_launcher.config import (Layout, api_config, default_config, default_data_dir, ensure_api_key,
                                  launcher_config, load_config, write_json_atomic)
from fish_launcher.errors import LauncherError
from fish_launcher.hardware import detect_hardware, parse_apple_displays, parse_nvidia_smi
from fish_launcher.lifecycle import (_effective_config, _embedding_key_source, _env_for_child,
                                    _prepare_pid, first_run_setup, start, status)
from fish_launcher.model import INT8_FILES, download_model, ensure_model
from fish_launcher.processes import owned_process, terminate_owned
from fish_launcher.providers import api_provider_name, normalize_api_base, ollama_api_base, validate_provider
from fish_launcher.sidecar import make_handler
from fish_launcher.trust import bundled_ca_file, configure_frozen_tls

ROOT = Path(__file__).resolve().parents[2]


def write_api_identity(layout, provider, *, pid=None, token="token", api_base="http://127.0.0.1:9/v1",
                       model="embeddinggemma-2:latest", host="127.0.0.1", port=9):
    """Write the launcher-owned identity record that must corroborate a synthetic PID record."""
    write_json_atomic(layout.api_identity, {
        "pid": os.getpid() if pid is None else pid, "start_token": token,
        "launcher_provider": provider, "api_base": api_base, "model": model,
        "host": host, "port": port})


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class LocalMockProvider:
    """Mock-only OpenAI-compatible/Ollama endpoints; vectors are synthetic."""
    def __init__(self, *, tags=None, dimensions=768, unit=True):
        self.tags = tags or ["embeddinggemma-2:latest"]
        self.dimensions = dimensions
        self.unit = unit
        self.authorization = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def reply(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def do_GET(self):
                if self.path == "/api/tags":
                    self.reply(200, {"models": [{"name": name} for name in owner.tags]})
                elif self.path == "/api/ps":
                    self.reply(200, {"models": []})
                else:
                    self.reply(404, {})
            def do_POST(self):
                owner.authorization.append(self.headers.get("Authorization"))
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                texts = body.get("input", "")
                if isinstance(texts, str):
                    texts = [texts]
                vec = [0.0] * owner.dimensions
                if vec:
                    vec[0] = 1.0 if owner.unit else 2.0
                model = body.get("model", "mock-model")
                self.reply(200, {"object": "list", "model": model,
                                 "data": [{"object": "embedding", "index": i, "embedding": vec}
                                          for i, _ in enumerate(texts)]})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class TestConfigAndFirstRun(unittest.TestCase):
    def test_launcher_and_api_config_have_separate_provider_names(self):
        cfg = default_config()
        self.assertNotIn("provider", cfg)
        self.assertNotIn("_launcher_provider", cfg)
        self.assertEqual(cfg["embedding_provider"], "openai")
        self.assertEqual(cfg["launcher_provider"], "openai")
        cfg.update({"provider": "legacy", "_launcher_provider": "embedded", "_allow_model_download": True})
        saved = api_config(cfg)
        self.assertNotIn("provider", saved)
        self.assertFalse(any(key.startswith("_") for key in saved))
        self.assertEqual(saved["embedding_provider"], "openai")
        self.assertNotIn("launcher_provider", saved)
        self.assertEqual(launcher_config(cfg)["launcher_provider"], "openai")

    def test_data_dir_defaults(self):
        self.assertEqual(default_data_dir({}, home=Path("/home/person"), system="Linux"),
                         Path("/home/person/.fish-detector"))
        self.assertEqual(default_data_dir({"LOCALAPPDATA": "/local/app"}, system="Windows"),
                         Path("/local/app/fish-detector"))
        self.assertEqual(default_data_dir({"FISH_DATA_DIR": "~/custom"}, home=Path("/home/person")),
                         Path("~/custom").expanduser())

    def test_secret_permissions_and_generated_key_is_not_printed(self):
        with tempfile.TemporaryDirectory() as temp:
            layout = Layout.from_env({"FISH_DATA_DIR": temp})
            layout.ensure()
            key_path = Path(ensure_api_key(layout, {}))
            secret = key_path.read_text().strip()
            self.assertTrue(secret)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)
            self.assertNotIn(secret, str(layout))

    def test_mock_first_run_explicit_local_choice_download_confirmation(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {}, clear=True):
            layout = Layout.from_env({"FISH_DATA_DIR": temp})
            layout.ensure()
            answers = iter(["3", "y"])
            output = []
            cfg = first_run_setup(layout, default_config(), input_fn=lambda _: next(answers),
                                  secret_input_fn=lambda _: self.fail("Local mode needs no external key."),
                                  output_fn=output.append)
            self.assertEqual(cfg["_launcher_provider"], "embedded")
            self.assertTrue(cfg["_allow_model_download"])
            saved = json.loads(layout.config.read_text())
            self.assertNotIn("_allow_model_download", saved)
            self.assertNotIn("provider", saved)
            self.assertNotIn("_launcher_provider", saved)
            self.assertEqual(saved["launcher_provider"], "embedded")
            self.assertEqual(saved["embedding_provider"], "openai")
            self.assertEqual(_effective_config(layout)["_launcher_provider"], "embedded")
            self.assertTrue(layout.embedding_key.exists())
            self.assertFalse(layout.api_key.exists())
            self.assertNotIn(layout.embedding_key.read_text().strip(), "\n".join(output))

    def test_mock_openai_first_run_secret_uses_hidden_input_and_is_not_echoed(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {}, clear=True):
            layout = Layout.from_env({"FISH_DATA_DIR": temp})
            layout.ensure()
            answers = iter(["1", "http://127.0.0.1:9/v1", "mock-model"])
            output = []
            first_run_setup(layout, default_config(), input_fn=lambda _: next(answers),
                            secret_input_fn=lambda _: "external-mock-secret", output_fn=output.append)
            self.assertEqual(layout.embedding_key.read_text().strip(), "external-mock-secret")
            self.assertNotIn("external-mock-secret", "\n".join(output))

    def test_all_providers_persist_and_reload_with_env_precedence(self):
        for provider in ("openai", "ollama", "embedded"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as temp, \
                 mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
                layout = Layout.from_env(); layout.ensure()
                answers = iter({"openai": ["1", "http://mock.invalid/v1", "mock-model"],
                                "ollama": ["2", "embeddinggemma-2:latest"],
                                "embedded": ["3", "n"]}[provider])
                first_run_setup(layout, default_config(), input_fn=lambda _: next(answers),
                                secret_input_fn=lambda _: "test-secret", output_fn=lambda _: None)
                saved = json.loads(layout.config.read_text())
                self.assertEqual(saved["launcher_provider"], provider)
                self.assertEqual(saved["embedding_provider"], api_provider_name(provider))
                self.assertEqual(_effective_config(layout)["launcher_provider"], provider)
                for override in ("openai", "ollama", "embedded"):
                    os.environ["FISH_EMBEDDING_PROVIDER"] = override
                    cfg = _effective_config(layout)
                    self.assertEqual(cfg["_launcher_provider"], override)
                    self.assertEqual(cfg["embedding_provider"], api_provider_name(override))
                self.assertEqual(json.loads(layout.config.read_text()), saved)

    def test_legacy_config_migration_never_guesses_embedded_from_url(self):
        cases = [({}, "openai"), ({"embedding_provider": "openai"}, "openai"),
                 ({"embedding_provider": "ollama"}, "ollama"),
                 ({"provider": "embedded", "embedding_provider": "openai"}, "embedded"),
                 ({"embedding_provider": "embedded"}, "embedded"),
                 ({"provider": "openai", "embedding_provider": "ollama"}, "ollama"),
                 ({"provider": "embedded", "launcher_provider": "ollama"}, "ollama"),
                 ({"embedding_provider": "openai", "api_base": "http://127.0.0.1:8791/v1"}, "openai"),
                 ({"embedding_provider": "openai", "api_base": "http://127.0.0.1:8791/v1",
                   "embedding_model": "embeddinggemma-2:latest"}, "openai")]
        for original, expected in cases:
            with self.subTest(original=original), tempfile.TemporaryDirectory() as temp:
                layout = Layout.from_env({"FISH_DATA_DIR": temp}); layout.ensure()
                write_json_atomic(layout.config, original)
                loaded = load_config(layout)
                self.assertEqual(loaded["launcher_provider"], expected)
                self.assertEqual(loaded["embedding_provider"], api_provider_name(expected))
                self.assertNotIn("provider", loaded)
                migrated = json.loads(layout.config.read_text())
                self.assertEqual(migrated["launcher_provider"], expected)
                self.assertEqual(migrated["embedding_provider"], api_provider_name(expected))
                self.assertNotIn("provider", migrated)
                write_json_atomic(layout.config, launcher_config(loaded))
                self.assertEqual(load_config(layout)["launcher_provider"], expected)

    def test_invalid_persisted_launcher_provider_is_actionable_and_env_wins(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {}, clear=True):
            layout = Layout.from_env({"FISH_DATA_DIR": temp})
            write_json_atomic(layout.config, {"launcher_provider": "typo"})
            with self.assertRaises(LauncherError) as caught:
                _effective_config(layout)
            self.assertEqual(caught.exception.stage, "config")
            self.assertIn("launcher_provider", caught.exception.hint)
            os.environ["FISH_EMBEDDING_PROVIDER"] = "embedded"
            self.assertEqual(_effective_config(layout)["launcher_provider"], "embedded")

    def test_embedded_settings_and_resource_root_survive_reload_for_children(self):
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as resources, \
             mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True), \
             mock.patch.object(sys, "_MEIPASS", resources, create=True):
            layout = Layout.from_env(); layout.ensure()
            saved = default_config()
            saved.update({"launcher_provider": "embedded", "embedding_provider": "openai",
                          "api_base": "http://127.0.0.1:18421/v1",
                          "launcher_embedded_port": 18421,
                          "launcher_embedded_model_dir": temp + "/verified-model"})
            write_json_atomic(layout.config, launcher_config(saved))
            cfg = _effective_config(layout)
            self.assertEqual(cfg["_launcher_provider"], "embedded")
            self.assertEqual(cfg["api_base"], "http://127.0.0.1:18421/v1")
            self.assertEqual(cfg["launcher_embedded_port"], 18421)
            self.assertEqual(cfg["launcher_embedded_model_dir"], temp + "/verified-model")
            child = _env_for_child(layout, cfg, api_key="api-key", emb_key="sidecar-key",
                                   api_base=cfg["api_base"], model=cfg["embedding_model"])
            self.assertEqual(child["FISH_CONFIG"], str(layout.api_config))
            self.assertEqual(child["FISH_API_BASE"], "http://127.0.0.1:18421/v1")
            self.assertEqual(child["FISH_RESOURCE_ROOT"], resources)
            write_json_atomic(layout.api_config, api_config(cfg))
            api_saved = json.loads(layout.api_config.read_text())
            self.assertEqual(api_saved["embedding_provider"], "openai")
            self.assertFalse(any(key.startswith("launcher_") for key in api_saved))

    def test_non_tty_first_run_uses_gui_and_cancel_reports_failure(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True), \
             mock.patch("fish_launcher.cli.sys.stdin.isatty", return_value=False), \
             mock.patch("fish_launcher.setup_ui.first_run_gui", side_effect=LauncherError(
                 "First-run setup was cancelled.", stage="first_run_gui", hint="Run start again.")) as gui:
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                self.assertEqual(main(["start"]), 1)
            gui.assert_called_once()
            self.assertIn("cancelled", error.getvalue())
            self.assertFalse((Path(temp) / "config.json").exists())
            self.assertFalse((Path(temp) / "run/server.pid").exists())
            self.assertFalse((Path(temp) / "secrets/api_key").exists())

    def test_non_tty_explicit_provider_does_not_prompt(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp, "FISH_EMBEDDING_PROVIDER": "embedded"}, clear=True), \
             mock.patch("fish_launcher.cli.sys.stdin.isatty", return_value=False), \
             mock.patch("fish_launcher.cli.start", return_value={"api_ready": True}) as begin, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["start"]), 0)
            self.assertFalse(begin.call_args.kwargs["gui_setup"])
            self.assertFalse(begin.call_args.kwargs["interactive"])

    def test_manifest_matches_existing_embedder_source(self):
        source = (ROOT / "embedded/fish_embedded/embedder.py").read_text(encoding="utf-8")
        for name, (digest, size, url) in INT8_FILES.items():
            self.assertIn(name, source)
            self.assertIn(digest, source)
            self.assertIn(str(size), source)
            self.assertIn(url.replace("https://huggingface.co/onnx-community/embeddinggemma-2-ONNX/resolve/main/", ""), source)


class TestFrozenTrust(unittest.TestCase):
    def test_frozen_ca_resource_uses_meipass_not_working_directory(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(sys, "_MEIPASS", temp, create=True):
            expected = Path(temp) / "certifi/cacert.pem"
            expected.parent.mkdir()
            expected.write_text("resource")
            self.assertEqual(bundled_ca_file(), expected.resolve())
            expected.unlink()
            with self.assertRaises(LauncherError) as caught:
                bundled_ca_file()
            self.assertEqual(caught.exception.stage, "tls_trust")

    def test_empty_frozen_default_store_loads_verified_bundle_and_children_inherit_it(self):
        import certifi
        create_default_context = ssl.create_default_context
        empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.assertEqual(empty.get_ca_certs(), [])
        bundle = Path(certifi.where()).resolve()
        def platform_missing(*args, **kwargs):
            return create_default_context(*args, **kwargs) if kwargs.get("cafile") else empty
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("fish_launcher.trust.bundled_ca_file", return_value=bundle), \
             mock.patch("fish_launcher.trust.ssl.create_default_context", side_effect=platform_missing):
            self.assertEqual(configure_frozen_tls(), bundle)
            self.assertEqual(os.environ["SSL_CERT_FILE"], str(bundle))
            context = create_default_context()
            self.assertGreater(len(context.get_ca_certs()), 0)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            with tempfile.TemporaryDirectory() as temp:
                cfg = default_config()
                child = _env_for_child(Layout.from_env({"FISH_DATA_DIR": temp}), cfg, api_key="a",
                                       emb_key="b", api_base=cfg["api_base"], model=cfg["embedding_model"])
                self.assertEqual(child["SSL_CERT_FILE"], str(bundle))

    def test_platform_trust_and_explicit_overrides_are_preserved(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("fish_launcher.trust.ssl.create_default_context") as context, \
             mock.patch("fish_launcher.trust.bundled_ca_file") as bundle:
            context.return_value.get_ca_certs.return_value = ["platform CA"]
            self.assertIsNone(configure_frozen_tls())
            self.assertNotIn("SSL_CERT_FILE", os.environ)
            bundle.assert_not_called()
            for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
                with mock.patch.dict(os.environ, {name: "/explicit/trust"}, clear=True):
                    context.reset_mock()
                    self.assertIsNone(configure_frozen_tls())
                    self.assertEqual(os.environ[name], "/explicit/trust")
                    context.assert_not_called()

    def test_development_tls_defaults_are_unchanged(self):
        with mock.patch.object(sys, "frozen", False, create=True), \
             mock.patch("fish_launcher.trust.ssl.create_default_context") as context:
            self.assertIsNone(configure_frozen_tls())
            context.assert_not_called()

    def test_invalid_bundle_fails_closed(self):
        empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("fish_launcher.trust.ssl.create_default_context", return_value=empty), \
             mock.patch("fish_launcher.trust.bundled_ca_file", return_value=Path(temp) / "bad.pem"):
            with self.assertRaises(LauncherError) as caught:
                configure_frozen_tls()
            self.assertEqual(caught.exception.stage, "tls_trust")
            self.assertNotIn("SSL_CERT_FILE", os.environ)


class TestOwnership(unittest.TestCase):
    def test_owned_command_token_and_foreign_pid_refusal(self):
        record = {"pid": 22, "marker": "--fish-launcher-api", "token": "secret-token"}
        self.assertTrue(owned_process(record, command_line="fish-detector --serve-api --fish-launcher-api secret-token"))
        self.assertFalse(owned_process(record, command_line="python unrelated.py"))
        with tempfile.TemporaryDirectory() as temp:
            layout = Layout.from_env({"FISH_DATA_DIR": temp})
            write_json_atomic(layout.api_pid, {**record, "pid": os.getpid()})
            with self.assertRaises(LauncherError) as caught:
                _prepare_pid(layout.api_pid, "API")
            self.assertEqual(caught.exception.stage, "pid_conflict")

    def test_stop_refusal_never_signals_foreign_process(self):
        record = {"pid": 345, "marker": "--fish-launcher-api", "token": "wrong"}
        with mock.patch("fish_launcher.processes.pid_alive", return_value=True), \
             mock.patch("fish_launcher.processes.process_command_line", return_value="python unrelated.py"), \
             mock.patch("fish_launcher.processes.os.kill") as kill:
            with self.assertRaises(LauncherError) as caught:
                terminate_owned(record)
            self.assertEqual(caught.exception.stage, "stop_refused")
            kill.assert_not_called()

    def test_mock_single_instance_lock_rejects_parallel_command(self):
        from fish_launcher.locking import single_instance_lock
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "run/launcher.lock"
            with single_instance_lock(path):
                with self.assertRaises(LauncherError) as caught:
                    with single_instance_lock(path):
                        pass
                self.assertEqual(caught.exception.stage, "single_instance")

    def test_foreign_port_conflict_does_not_terminate_owner(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0)); sock.listen()
            port = sock.getsockname()[1]
            os.environ["FISH_PORT"] = str(port)
            try:
                with self.assertRaises(LauncherError) as caught:
                    start(Layout.from_env(), output_fn=lambda _: None)
                self.assertEqual(caught.exception.stage, "port_conflict")
                self.assertTrue(sock.fileno() >= 0)
            finally:
                sock.close()


class TestProviderValidation(unittest.TestCase):
    def test_mock_api_provider_mapping_and_ollama_base_normalization(self):
        self.assertEqual(api_provider_name("openai"), "openai")
        self.assertEqual(api_provider_name("ollama"), "ollama")
        self.assertEqual(api_provider_name("embedded"), "openai")
        self.assertEqual(normalize_api_base("http://example.test"), "http://example.test/v1")
        self.assertEqual(normalize_api_base("http://example.test/v1/"), "http://example.test/v1")
        self.assertEqual(ollama_api_base("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1")
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            cfg = default_config(); cfg.update({"host": "127.0.0.1", "port": 8790, "embedding_provider": "ollama"})
            env = _env_for_child(layout, cfg, api_key="api-secret", emb_key="", api_base="http://127.0.0.1:11434", model="embeddinggemma-2:latest", provider="ollama")
            self.assertEqual(env["FISH_EMB_PROVIDER"], "ollama")
            self.assertEqual(env["FISH_API_BASE"], "http://127.0.0.1:11434/v1")
            self.assertEqual(env["FISH_EMB_KEY"], "")
            env = _env_for_child(layout, cfg, api_key="api-secret", emb_key="sidecar-key", api_base="http://127.0.0.1:8791/v1", model="embeddinggemma-2:latest", provider="embedded")
            self.assertEqual(env["FISH_EMB_PROVIDER"], "openai")
            self.assertEqual(env["FISH_API_BASE"], "http://127.0.0.1:8791/v1")
            self.assertEqual(env["FISH_EMB_KEY"], "sidecar-key")

    def test_mock_pinned_openai_config_overridden_by_explicit_ollama(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp, "FISH_EMBEDDING_PROVIDER": "ollama",
                "FISH_OLLAMA_BASE": "http://127.0.0.1:11439", "FISH_MODEL_PATH": "/models/pinned.json"}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            pinned = default_config()
            write_json_atomic(layout.config, pinned)
            cfg = _effective_config(layout)
            self.assertNotIn("provider", cfg)
            self.assertEqual(cfg["_launcher_provider"], "ollama")
            self.assertEqual(cfg["embedding_provider"], "ollama")
            self.assertEqual(cfg["api_base"], "http://127.0.0.1:11439/v1")
            self.assertEqual(_embedding_key_source(layout, "ollama"), "")
            env = _env_for_child(layout, cfg, api_key="api-source", emb_key="", api_base=cfg["api_base"],
                                 model=cfg["embedding_model"])
            self.assertEqual(env["FISH_EMB_PROVIDER"], "ollama")
            self.assertEqual(env["FISH_EMB_MODEL"], "embeddinggemma-2:latest")
            self.assertEqual(env["FISH_MODEL_PATH"], "/models/pinned.json")
            self.assertEqual(env["FISH_CONFIG"], str(layout.api_config))
            self.assertEqual(env["FISH_API_KEY"], "api-source")
            os.environ["FISH_API_BASE"] = "http://127.0.0.1:11439/v1"
            cfg = _effective_config(layout)
            self.assertEqual(cfg["api_base"], "http://127.0.0.1:11439/v1")

    def test_persistent_ollama_and_env_precedence_without_provider_alias(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            saved = default_config()
            saved.pop("launcher_provider")  # Simulate the older API-only config.
            saved["embedding_provider"] = "ollama"
            write_json_atomic(layout.config, saved)
            cfg = _effective_config(layout)
            self.assertEqual(cfg["_launcher_provider"], "ollama")
            child = _env_for_child(layout, cfg, api_key="mock-api", emb_key="", api_base=cfg["api_base"],
                                   model=cfg["embedding_model"])
            self.assertEqual(child["FISH_EMB_PROVIDER"], "ollama")
            self.assertEqual(child["FISH_API_BASE"], "http://127.0.0.1:11434/v1")
            os.environ["FISH_EMBEDDING_PROVIDER"] = "openai"
            os.environ["FISH_API_BASE"] = "http://external.mock/v1"
            child = _env_for_child(layout, cfg, api_key="mock-api", emb_key="mock-key", api_base=os.environ["FISH_API_BASE"],
                                   model=cfg["embedding_model"])
            self.assertEqual(child["FISH_EMB_PROVIDER"], "openai")
            self.assertEqual(child["FISH_API_BASE"], "http://external.mock/v1")
            os.environ["FISH_EMBEDDING_PROVIDER"] = "embedded"
            child = _env_for_child(layout, default_config(), api_key="mock-api", emb_key="mock-local", api_base="http://127.0.0.1:8791/v1",
                                   model="embeddinggemma-2:latest")
            self.assertEqual(child["FISH_EMB_PROVIDER"], "openai")
            self.assertEqual(child["FISH_API_BASE"], "http://127.0.0.1:8791/v1")

    def test_mock_keyless_ollama_never_sends_empty_authorization(self):
        mock_server = LocalMockProvider()
        try:
            result = validate_provider("ollama", api_base=mock_server.base + "/v1", ollama_base=mock_server.base,
                                       model="embeddinggemma-2:latest", key_source=None)
            self.assertTrue(result["ready"])
            self.assertEqual(mock_server.authorization, [None])
        finally:
            mock_server.close()
    def test_mock_openai_shape_and_client_key(self):
        mock_server = LocalMockProvider()
        try:
            result = validate_provider("openai", api_base=mock_server.base + "/v1", model="mock-model",
                                      key_source="mock-client-key")
            self.assertTrue(result["ready"])
            self.assertEqual(result["dimensions"], 768)
            self.assertEqual(mock_server.authorization, ["Bearer mock-client-key"])
        finally:
            mock_server.close()

    def test_mock_ollama_exact_tag_and_normalized_vector(self):
        mock_server = LocalMockProvider()
        try:
            result = validate_provider("ollama", api_base=mock_server.base + "/v1",
                                      ollama_base=mock_server.base, model="embeddinggemma-2:latest",
                                      key_source="mock-local-key")
            self.assertTrue(result["ready"])
            self.assertEqual(result["semantic_compatibility"], "unverified")
            self.assertAlmostEqual(result["l2_norm"], 1.0)
        finally:
            mock_server.close()

    def test_mock_ollama_rejects_wrong_and_non_default_tags_without_override(self):
        mock_server = LocalMockProvider(tags=["embeddinggemma:latest", "nomic-embed-text:latest"])
        try:
            with self.assertRaises(LauncherError) as caught:
                validate_provider("ollama", api_base=mock_server.base + "/v1", ollama_base=mock_server.base,
                                  model="embeddinggemma-2:latest", key_source="mock-key")
            self.assertEqual(caught.exception.stage, "model_unavailable")
            for model in ("embeddinggemma:latest", "nomic-embed-text:latest"):
                with self.subTest(model=model), self.assertRaises(LauncherError) as caught:
                    validate_provider("ollama", api_base=mock_server.base + "/v1", ollama_base=mock_server.base,
                                      model=model, key_source="mock-key")
                self.assertEqual(caught.exception.stage, "model_identity")
                self.assertIn("pinned classifier API", str(caught.exception))
            self.assertEqual(mock_server.authorization, [])
        finally:
            mock_server.close()

    def test_mock_ollama_rejects_non_normalized_vector(self):
        mock_server = LocalMockProvider(unit=False)
        try:
            with self.assertRaises(LauncherError) as caught:
                validate_provider("ollama", api_base=mock_server.base + "/v1", ollama_base=mock_server.base,
                                  model="embeddinggemma-2:latest", key_source="mock-key")
            self.assertEqual(caught.exception.stage, "provider_validation")
        finally:
            mock_server.close()

    def test_mock_start_reports_unavailable_ollama_model_without_api_process(self):
        mock_server = LocalMockProvider(tags=["embeddinggemma:latest"])
        try:
            with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                    "FISH_DATA_DIR": temp, "FISH_EMBEDDING_PROVIDER": "ollama",
                    "FISH_API_BASE": mock_server.base + "/v1", "FISH_OLLAMA_BASE": mock_server.base,
                    "FISH_EMB_MODEL": "embeddinggemma-2:latest", "FISH_HOST": "127.0.0.1",
                    "FISH_PORT": str(_free_port())}, clear=True):
                output = io.StringIO(); error = io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                    code = main(["start"])
                self.assertEqual(code, 1)
                self.assertIn("model_unavailable", error.getvalue())
                self.assertIn("exact model tag", error.getvalue())
                self.assertFalse((Path(temp) / "run/server.pid").exists())
        finally:
            mock_server.close()

    def test_mock_embedded_sidecar_string_and_list_protocol(self):
        import numpy as np
        class Embedder:
            def embed(self, texts):
                vectors = np.zeros((len(texts), 768), dtype=np.float64)
                vectors[:, 0] = 1.0
                return vectors
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
            Embedder(), key="sidecar-mock-key", model="embeddinggemma-2:latest"))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/health", timeout=2) as response:
                health = json.load(response)
            self.assertEqual(health["model"], "embeddinggemma-2:latest")
            self.assertEqual(health["backend"], "CPUExecutionProvider")
            self.assertTrue(health["model_loaded"])
            endpoint = f"http://127.0.0.1:{server.server_port}/v1/embeddings"
            for inputs, count in (("one", 1), (["one", "two"], 2)):
                request = urllib.request.Request(endpoint, data=json.dumps({"input": inputs,
                    "model": "embeddinggemma-2:latest"}).encode(),
                    headers={"Content-Type": "application/json", "Authorization": "Bearer sidecar-mock-key"},
                    method="POST")
                with urllib.request.urlopen(request, timeout=2) as response:
                    result = json.load(response)
                self.assertEqual(len(result["data"]), count)
                self.assertEqual([item["index"] for item in result["data"]], list(range(count)))
                self.assertTrue(all(len(item["embedding"]) == 768 for item in result["data"]))
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)


class TestDownload(unittest.TestCase):
    def test_mock_retry_progress_and_exact_sha(self):
        payload = b"verified"
        digest = hashlib.sha256(payload).hexdigest()
        manifest = {"tiny.bin": (digest, len(payload), "mock://model")}
        calls = []
        delays = []
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        def opener(url, timeout):
            calls.append(url)
            if len(calls) < 3:
                raise OSError("mock transient network reset")
            return Response(payload)
        with tempfile.TemporaryDirectory() as temp:
            output = io.StringIO()
            download_model(Path(temp), files=manifest, opener=opener, sleeper=delays.append,
                           output=output, attempts=3)
            self.assertEqual((Path(temp) / "tiny.bin").read_bytes(), payload)
            self.assertEqual(len(calls), 3)
            self.assertEqual(delays, [1, 2])
            self.assertIn(f"{len(payload)}/{len(payload)} bytes", output.getvalue())

    def test_mock_sha_mismatch_fails_and_discards_partial(self):
        payload = b"wrong"
        expected = hashlib.sha256(b"right").hexdigest()
        manifest = {"tiny.bin": (expected, len(payload), "mock://model")}
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(LauncherError) as caught:
                download_model(Path(temp), files=manifest, opener=lambda *a, **k: Response(payload),
                               output=io.StringIO())
            self.assertEqual(caught.exception.stage, "model_integrity")
            self.assertFalse((Path(temp) / "tiny.bin.part").exists())

    def test_offline_and_default_no_download(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(LauncherError) as caught:
                ensure_model(Path(temp), allow_download=False, offline=True, output=io.StringIO())
            self.assertEqual(caught.exception.stage, "model_offline")
            with self.assertRaises(LauncherError) as caught:
                ensure_model(Path(temp), allow_download=False, offline=False, output=io.StringIO())
            self.assertEqual(caught.exception.stage, "model_missing")


class TestHardware(unittest.TestCase):
    def test_mock_apple_metal_presence_not_acceleration(self):
        displays = json.dumps({"SPDisplaysDataType": [{"sppci_model": "Apple M6", "sppci_vendor": "Apple",
                         "spdisplays_ndrvs": [{"spdisplays_metal": "Supported, Metal 4"}]}]})
        calls = []
        def runner(command, timeout=2):
            calls.append(command)
            if command[0] == "sysctl": return SimpleNamespace(returncode=0, stdout="Apple M6")
            return SimpleNamespace(returncode=0, stdout=displays)
        report = detect_hardware(provider="ollama", model="embeddinggemma-2:latest", runner=runner,
                                 system="Darwin", arch="arm64")
        self.assertEqual([call[0] for call in calls], ["sysctl", "system_profiler"])
        self.assertTrue(report["gpus"][0]["backend_present"])
        self.assertFalse(report["gpus"][0]["accelerated"])
        self.assertEqual(report["selected_backend"], "cpu")

    def test_mock_apple_runtime_vram_is_positive_acceleration_evidence(self):
        displays = json.dumps({"SPDisplaysDataType": [{"sppci_model": "Apple M6", "spdisplays_metal": "Metal 4"}]})
        def runner(command, timeout=2):
            return SimpleNamespace(returncode=0, stdout="Apple M6" if command[0] == "sysctl" else displays)
        report = detect_hardware(provider="ollama", model="embeddinggemma-2:latest",
                                 runtime={"models": [{"name": "embeddinggemma-2:latest", "size_vram": 1234, "runner": "mlx"}]},
                                 runner=runner, system="Darwin", arch="arm64")
        self.assertTrue(report["gpus"][0]["accelerated"])
        self.assertEqual(report["selected_backend"], "metal")

    def test_mock_nvidia_facts_alone_do_not_claim_acceleration(self):
        self.assertEqual(parse_nvidia_smi("RTX 4090, GPU-1, 555.1, 24576\n")[0]["name"], "RTX 4090")
        runner = lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="RTX 4090, GPU-1, 555.1, 24576\n")
        report = detect_hardware(provider="ollama", model="embeddinggemma-2:latest", runner=runner, system="Linux")
        self.assertFalse(report["gpus"][0]["accelerated"])
        self.assertEqual(report["selected_backend"], "cpu")

    def test_mock_nvidia_runtime_evidence_and_embedded_cpu(self):
        runner = lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="RTX 4090, GPU-1, 555.1, 24576\n")
        runtime = {"models": [{"name": "embeddinggemma-2:latest", "size_vram": 1024, "runner": "cuda"}]}
        nvidia = detect_hardware(provider="ollama", model="embeddinggemma-2:latest", runtime=runtime,
                                 runner=runner, system="Linux")
        self.assertTrue(nvidia["gpus"][0]["accelerated"])
        embedded = detect_hardware(provider="embedded", model="embeddinggemma-2:latest", runtime=runtime,
                                   runner=runner, system="Linux")
        self.assertEqual(embedded["selected_backend"], "cpu")
        self.assertFalse(embedded["gpus"][0]["accelerated"])

    def test_mock_cpu_and_unknown_probe(self):
        def no_gpu(*args, **kwargs): raise FileNotFoundError()
        cpu = detect_hardware(provider="embedded", model="m", runner=no_gpu, system="Linux", arch="x86_64")
        self.assertEqual(cpu["selected_backend"], "cpu")
        self.assertEqual(cpu["fallback"], "cpu")
        self.assertEqual(cpu["gpus"], [])
        def timeout(*args, **kwargs): raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 1))
        unknown = detect_hardware(provider="ollama", model="m", runner=timeout, system="Linux")
        self.assertEqual(unknown["probe_state"], "unknown")
        self.assertIn("unknown", unknown["probe_reason"])
        self.assertEqual(unknown["selected_backend"], "cpu")


class TestStatusDoctor(unittest.TestCase):
    def test_mock_health_200_is_not_embedding_readiness(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                body = ({"status": "ok"} if self.path == "/health" else
                        {"status": "degraded", "embedding_probe": {"ok": False, "error": "mock unavailable"}})
                raw = json.dumps(body).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                    "FISH_DATA_DIR": temp, "FISH_HOST": "127.0.0.1", "FISH_PORT": str(server.server_port)}, clear=True), \
                 mock.patch("fish_launcher.lifecycle._record_owned", return_value=True):
                layout = Layout.from_env()
                layout.ensure(); write_json_atomic(layout.config, default_config())
                write_json_atomic(layout.api_config, {
                    "embedding_provider": "openai", "api_base": "http://127.0.0.1:9/v1",
                    "embedding_model": "embeddinggemma-2:latest", "host": "127.0.0.1",
                    "port": server.server_port})
                write_json_atomic(layout.api_pid, {
                    "pid": os.getpid(), "marker": "--fish-launcher-api", "token": "token",
                    "_launcher_provider": "openai"})
                write_api_identity(layout, "openai", api_base="http://127.0.0.1:9/v1",
                                   port=server.server_port)
                result = status(layout, include_hardware=False)
                self.assertTrue(result["api_ready"])
                self.assertFalse(result["embedding_ready"])
                self.assertEqual(result["stage"], "embedding_not_ready")
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_mock_status_and_doctor_json_stdout_only(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True), \
             mock.patch("fish_launcher.lifecycle.detect_hardware", return_value={"os": "Mock", "arch": "mock",
                  "cpu": "mock", "gpus": [], "selected_backend": "cpu", "fallback": "cpu", "probe_state": "cpu"}):
            out = io.StringIO(); err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["status", "--json"])
            status_data = json.loads(out.getvalue())
            self.assertEqual(code, 1)
            self.assertIn("process_alive", status_data)
            self.assertIn("stage", status_data)
            self.assertEqual(err.getvalue(), "")
            out = io.StringIO(); err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                main(["doctor", "--json"])
            doctor_data = json.loads(out.getvalue())
            self.assertIn("checks", doctor_data)
            self.assertTrue({"dependencies", "config", "port", "provider", "model", "gpu"}.issubset(
                {item["name"] for item in doctor_data["checks"]}))
            self.assertEqual(err.getvalue(), "")

    def test_mock_invalid_config_status_json_keeps_required_fields(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp, "FISH_CONFIG": str(Path(temp) / "broken.json")}, clear=True):
            Path(temp, "broken.json").write_text("{bad", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main(["status", "--json"])
            result = json.loads(output.getvalue())
            self.assertEqual(code, 1)
            self.assertTrue({"process_alive", "api_ready", "embedding_ready", "provider", "model",
                             "model_state", "hardware", "log_path", "stage", "hint"}.issubset(result))


class TestRunningIdentity(unittest.TestCase):
    def test_status_reports_running_identity_not_caller_environment(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp, "FISH_EMBEDDING_PROVIDER": "embedded"}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            saved = default_config()
            saved["launcher_provider"] = "openai"
            write_json_atomic(layout.config, saved)
            write_json_atomic(layout.api_config, {
                "embedding_provider": "openai", "api_base": "http://127.0.0.1:9/v1",
                "embedding_model": "embeddinggemma-2:latest", "host": "127.0.0.1", "port": 9})
            write_json_atomic(layout.api_pid, {
                "pid": os.getpid(), "marker": "--fish-launcher-api", "token": "token",
                "_launcher_provider": "openai"})
            write_api_identity(layout, "openai", api_base="http://127.0.0.1:9/v1", port=9)
            health = {"status": "ok", "embedding": {
                "provider": "openai", "api_base": "http://127.0.0.1:9/v1",
                "model": "embeddinggemma-2:latest"}, "embedding_probe": {"ok": True}}
            with mock.patch("fish_launcher.lifecycle._record_owned", return_value=True), \
                 mock.patch("fish_launcher.lifecycle.http_json",
                            side_effect=[(200, {"status": "ok"}), (200, health)]):
                result = status(layout, include_hardware=False)
            self.assertEqual(result["provider"], "openai")
            self.assertEqual(result["requested_provider"], "embedded")
            self.assertEqual(result["identity_source"], "running")
            self.assertEqual(result["config_state"], "conflict")
            self.assertEqual([item["field"] for item in result["config_conflicts"]],
                             ["provider", "api_base", "port", "sidecar_port"])
            self.assertNotIn("embedded int8", result["semantic_contract"]["semantic_compatibility"])
            self.assertIn("external provider", result["semantic_contract"]["semantic_compatibility"])
            self.assertEqual((result["host"], result["port"]), ("127.0.0.1", 9))
            self.assertTrue(result["embedding_ready"])

    def test_status_flags_live_identity_mismatch(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            write_json_atomic(layout.config, default_config())
            write_json_atomic(layout.api_config, {
                "embedding_provider": "openai", "api_base": "http://127.0.0.1:9/v1",
                "embedding_model": "embeddinggemma-2:latest", "host": "127.0.0.1", "port": 9})
            write_json_atomic(layout.api_pid, {
                "pid": os.getpid(), "marker": "--fish-launcher-api", "token": "token",
                "_launcher_provider": "openai"})
            write_api_identity(layout, "openai", api_base="http://127.0.0.1:9/v1", port=9)
            health = {"status": "ok", "embedding": {
                "provider": "openai", "api_base": "http://127.0.0.1:9/v1",
                "model": "different-model:latest"}, "embedding_probe": {"ok": True}}
            with mock.patch("fish_launcher.lifecycle._record_owned", return_value=True), \
                 mock.patch("fish_launcher.lifecycle.http_json",
                            side_effect=[(200, {"status": "ok"}), (200, health)]):
                result = status(layout, include_hardware=False)
            self.assertFalse(result["embedding_ready"])
            self.assertEqual(result["stage"], "running_identity_mismatch")
            self.assertEqual(result["model_state"], "running_identity_mismatch")


class TestReviewedEdgeRegressions(unittest.TestCase):
    """R1-R4 from the 48a258f independent review: unknown identity, forged PID, q4 reuse, saved endpoint."""

    def _status_with_records(self, *, identity=True, pid_provider="openai", api_provider="openai",
                             api_base="http://127.0.0.1:9/v1", port=9, identity_provider="openai"):
        temp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(temp, ignore_errors=True))
        with mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            write_json_atomic(layout.config, default_config())
            write_json_atomic(layout.api_config, {
                "embedding_provider": api_provider, "api_base": api_base,
                "embedding_model": "embeddinggemma-2:latest", "host": "127.0.0.1", "port": port})
            write_json_atomic(layout.api_pid, {
                "pid": os.getpid(), "marker": "--fish-launcher-api", "token": "token",
                "_launcher_provider": pid_provider})
            if identity:
                write_api_identity(layout, identity_provider, api_base=api_base, port=port)
            health = {"status": "ok", "embedding": {
                "provider": api_provider, "api_base": api_base,
                "model": "embeddinggemma-2:latest"}, "embedding_probe": {"ok": True}}
            with mock.patch("fish_launcher.lifecycle._record_owned", return_value=True), \
                 mock.patch("fish_launcher.lifecycle.http_json",
                            side_effect=[(200, {"status": "ok"}), (200, health)]):
                return status(layout, include_hardware=False)

    def test_missing_identity_never_claims_embedding_readiness(self):
        result = self._status_with_records(identity=False)
        self.assertEqual(result["identity_source"], "unknown")
        self.assertEqual(result["provider"], "unknown")
        self.assertFalse(result["embedding_ready"])
        self.assertEqual(result["model_state"], "running_identity_unknown")
        self.assertEqual(result["stage"], "running_identity_unknown")

    def test_hand_edited_pid_provider_cannot_relabel_an_openai_instance(self):
        forged = self._status_with_records(pid_provider="embedded", identity_provider="openai")
        self.assertEqual(forged["provider"], "openai")
        self.assertTrue(forged["embedding_ready"])
        # A stale token means the identity record does not belong to the recorded process.
        stale = self._status_with_records(identity=False)
        self.assertEqual(stale["provider"], "unknown")
        self.assertFalse(stale["embedding_ready"])

    def test_unsupported_embedded_variant_fails_before_reuse(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
                "FISH_DATA_DIR": temp, "FISH_EMBEDDING_PROVIDER": "embedded",
                "FISH_EMBEDDED_VARIANT": "q4"}, clear=True):
            layout = Layout.from_env(); layout.ensure()
            saved = default_config(); saved["launcher_provider"] = "embedded"
            write_json_atomic(layout.config, saved)
            write_json_atomic(layout.api_config, {"embedding_provider": "openai",
                                                  "api_base": "http://127.0.0.1:8791/v1",
                                                  "embedding_model": "embeddinggemma-2:latest",
                                                  "host": "127.0.0.1", "port": 8790})
            write_json_atomic(layout.api_pid, {"pid": os.getpid(), "marker": "--fish-launcher-api",
                                               "token": "token", "_launcher_provider": "embedded"})
            write_api_identity(layout, "embedded", api_base="http://127.0.0.1:8791/v1", port=8790)
            with self.assertRaises(LauncherError) as caught:
                start(layout, output_fn=lambda _: None)
            self.assertEqual(caught.exception.stage, "model_variant")
            self.assertTrue(layout.api_pid.exists(), "the running PID record must be left untouched")
            self.assertTrue(layout.api_identity.exists(), "the running identity record must be left untouched")

    def test_saved_custom_ollama_endpoint_survives_relaunch(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
                layout = Layout.from_env(); layout.ensure()
                saved = default_config()
                saved["launcher_provider"] = "ollama"
                saved["api_base"] = "http://127.0.0.1:19114/v1"
                write_json_atomic(layout.config, saved)
                cfg = _effective_config(layout)
                self.assertEqual(cfg["api_base"], "http://127.0.0.1:19114/v1")
            with mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp}, clear=True):
                cfg = _effective_config(Layout.from_env())
                self.assertEqual(cfg["api_base"], "http://127.0.0.1:19114/v1")
            with mock.patch.dict(os.environ, {"FISH_DATA_DIR": temp,
                                              "FISH_OLLAMA_BASE": "http://127.0.0.1:19115"}, clear=True):
                cfg = _effective_config(Layout.from_env())
                self.assertEqual(cfg["api_base"], "http://127.0.0.1:19115/v1")


class TestProcessFailClosed(unittest.TestCase):
    """Public CLI behavior across processes: no reuse, no probe, no orphan PID."""

    def _run(self, data: Path, args: list[str], **extra: str) -> subprocess.CompletedProcess[str]:
        env = {name: value for name, value in os.environ.items()
               if not name.startswith("FISH_") and name != "PYTHONPATH"}
        env.update({"FISH_DATA_DIR": str(data), "PYTHONPATH": str(ROOT / "launcher"),
                    "FISH_HOST": "127.0.0.1"})
        env.update(extra)
        return subprocess.run([sys.executable, "-m", "fish_launcher", *args], cwd=ROOT, env=env,
                              text=True, capture_output=True, timeout=120, check=False)

    def test_process_conflicting_provider_does_not_reuse_or_route_to_old_provider(self):
        mock_server = LocalMockProvider()
        data = Path(tempfile.mkdtemp()) / "data"
        port = _free_port()
        common = {"FISH_EMBEDDING_PROVIDER": "openai", "FISH_API_BASE": mock_server.base + "/v1",
                  "FISH_EMB_MODEL": "embeddinggemma-2:latest", "FISH_EMB_KEY": "process-mock-key",
                  "FISH_PORT": str(port)}
        try:
            started = self._run(data, ["start"], **common)
            self.assertEqual(started.returncode, 0, started.stderr + started.stdout)
            pid_record = json.loads((data / "run/server.pid").read_text())
            api_before = (data / "run/api-config.json").read_bytes()
            config_before = (data / "config.json").read_bytes()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as response:
                requests_before = json.load(response)["requests"]
            posts_before = len(mock_server.authorization)

            conflict = self._run(data, ["start"], **{**common,
                                                      "FISH_EMBEDDING_PROVIDER": "embedded"})
            self.assertEqual(conflict.returncode, 1, conflict.stderr + conflict.stdout)
            self.assertIn("config_conflict", conflict.stderr)
            for forbidden in ("reused: True", "embedding_ready: True", "provider: embedded"):
                self.assertNotIn(forbidden, conflict.stdout)
            self.assertEqual(json.loads((data / "run/server.pid").read_text())["pid"], pid_record["pid"])
            self.assertEqual((data / "run/api-config.json").read_bytes(), api_before)
            self.assertEqual((data / "config.json").read_bytes(), config_before)
            self.assertFalse((data / "run/embedder.pid").exists())
            self.assertEqual(len(mock_server.authorization), posts_before,
                             "the failed embedded start must not probe the old provider")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=10) as response:
                self.assertEqual(json.load(response)["requests"], requests_before,
                                 "no score may be routed to the old provider")

            observed = self._run(data, ["status", "--json"],
                                 **{**common, "FISH_EMBEDDING_PROVIDER": "embedded"})
            self.assertEqual(observed.returncode, 0, observed.stderr)
            status_data = json.loads(observed.stdout)
            self.assertEqual(status_data["provider"], "openai")
            self.assertEqual(status_data["requested_provider"], "embedded")
            self.assertEqual(status_data["identity_source"], "running")
            self.assertEqual(status_data["config_state"], "conflict")
            self.assertTrue(status_data["embedding_ready"])
            self.assertIn("external provider", status_data["semantic_contract"]["semantic_compatibility"])
        finally:
            if (data / "run/server.pid").exists():
                self._run(data, ["stop"], **common)
            mock_server.close()

    def test_process_non_default_ollama_tag_fails_before_api_spawn(self):
        mock_server = LocalMockProvider(tags=["embeddinggemma-2:latest", "nomic-embed-text:latest"])
        root = Path(tempfile.mkdtemp())
        port = _free_port()
        common = {"FISH_EMBEDDING_PROVIDER": "ollama", "FISH_API_BASE": mock_server.base + "/v1",
                  "FISH_OLLAMA_BASE": mock_server.base,
                  "FISH_EMB_MODEL": "nomic-embed-text:latest", "FISH_PORT": str(port)}
        try:
            flagged = self._run(root / "flag", ["start", "--allow-unverified-model"], **common)
            self.assertEqual(flagged.returncode, 1, flagged.stderr + flagged.stdout)
            self.assertIn("unsupported_option", flagged.stderr)
            self.assertIn("embeddinggemma-2:latest", flagged.stderr)
            for forbidden in ("api_ready: True", "embedding_ready: True", "reused: True"):
                self.assertNotIn(forbidden, flagged.stdout)

            configured = root / "config"
            configured.mkdir()
            write_json_atomic(configured / "config.json", {
                "launcher_provider": "ollama", "embedding_provider": "ollama",
                "api_base": mock_server.base + "/v1",
                "embedding_model": "nomic-embed-text:latest", "allow_unverified_model": True,
                "host": "127.0.0.1", "port": port})
            persisted = self._run(configured, ["start"], **common)
            self.assertEqual(persisted.returncode, 1, persisted.stderr + persisted.stdout)
            self.assertIn("unsupported_option", persisted.stderr)

            tag_only = root / "tag"
            tag_only.mkdir()
            write_json_atomic(tag_only / "config.json", {
                "launcher_provider": "ollama", "embedding_provider": "ollama",
                "api_base": mock_server.base + "/v1",
                "embedding_model": "nomic-embed-text:latest",
                "host": "127.0.0.1", "port": port})
            unbacked = self._run(tag_only, ["start"], **common)
            self.assertEqual(unbacked.returncode, 1, unbacked.stderr + unbacked.stdout)
            self.assertIn("model_identity", unbacked.stderr)

            for directory in (root / "flag", configured, tag_only):
                self.assertFalse((directory / "run/server.pid").exists())
                self.assertFalse((directory / "run/embedder.pid").exists())
            self.assertEqual(mock_server.authorization, [])
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
        finally:
            mock_server.close()


class TestLocalApiSmoke(unittest.TestCase):
    """Real server/API lifecycle with mock-only deterministic embeddings."""
    def test_mock_embedding_local_api_start_score_reuse_conflict_stop(self):
        self._run_api_smoke()

    def test_mock_embedding_api_9c9d569_process_start_deep_score_reuse_stop(self):
        self._run_api_smoke(api_sha="9c9d5697feb72cf91596628dd15b15e0988c8957")

    def _run_api_smoke(self, api_sha=None):
        if not (ROOT / ".venv/bin/python").exists() and not (ROOT / ".venv/Scripts/python.exe").exists():
            self.skipTest("workspace .venv not available")
        mock_server = LocalMockProvider()
        py = ROOT / ".venv/bin/python"
        if not py.exists():
            py = ROOT / ".venv/Scripts/python.exe"
        with tempfile.TemporaryDirectory() as temp:
            source = None
            if api_sha:
                source = subprocess.check_output(["git", "show", f"{api_sha}:server/server_api.py"], cwd=ROOT)
                script = Path(temp) / "api-9c9d569/server/server_api.py"
                script.parent.mkdir(parents=True)
                script.write_bytes(source)
            port_sock = socket.socket(); port_sock.bind(("127.0.0.1", 0)); port = port_sock.getsockname()[1]; port_sock.close()
            env = os.environ.copy()
            for name in ("FISH_CONFIG", "FISH_API_KEY", "FISH_EMBEDDING_PROVIDER", "FISH_API_BASE", "FISH_EMB_MODEL",
                         "FISH_EMB_PROVIDER", "FISH_EMB_KEY", "FISH_HOST", "FISH_PORT", "FISH_DATA_DIR", "PYTHONPATH",
                         "FISH_SERVER_SCRIPT", "FISH_MODEL_PATH", "FISH_RESOURCE_ROOT"):
                env.pop(name, None)
            env.update({"FISH_DATA_DIR": str(Path(temp) / "data"), "FISH_EMBEDDING_PROVIDER": "openai",
                        "FISH_API_BASE": mock_server.base + "/v1", "FISH_EMB_MODEL": "embeddinggemma-2:latest",
                        "FISH_EMB_KEY": "mock-only-client-key", "FISH_HOST": "127.0.0.1",
                        "FISH_PORT": str(port), "PYTHONPATH": str(ROOT / "launcher")})
            if api_sha:
                env["FISH_SERVER_SCRIPT"] = str(script)
                env["FISH_RESOURCE_ROOT"] = str(ROOT)
                env["FISH_MODEL_PATH"] = str(ROOT / "model/semantic_lgb.json")
            data = Path(env["FISH_DATA_DIR"])
            command = [str(py), "-m", "fish_launcher"]
            commands = []
            def call(args, timeout=60):
                commands.append(command + args)
                return subprocess.run(command + args, cwd=ROOT, env=env, text=True,
                                      capture_output=True, timeout=timeout, check=False)
            api_pid = None
            try:
                started = call(["start"])
                self.assertEqual(started.returncode, 0, started.stderr + started.stdout)
                self.assertIn("api_ready: True", started.stdout)
                saved = json.loads((data / "config.json").read_text())
                self.assertNotIn("provider", saved)
                self.assertNotIn("_launcher_provider", saved)
                self.assertEqual(saved["launcher_provider"], "openai")
                self.assertEqual(saved["embedding_provider"], "openai")
                api_saved = json.loads((data / "run/api-config.json").read_text())
                self.assertEqual(api_saved["embedding_provider"], "openai")
                self.assertFalse(any(key.startswith("launcher_") for key in api_saved))
                secret = (data / "secrets/api_key").read_text().strip()
                self.assertNotIn(secret, started.stdout + started.stderr)
                api_pid = json.loads((data / "run/server.pid").read_text())["pid"]
                status_result = call(["status", "--json"])
                self.assertEqual(status_result.returncode, 0, status_result.stderr)
                status_data = json.loads(status_result.stdout)
                self.assertTrue(status_data["process_alive"])
                self.assertTrue(status_data["api_ready"])
                self.assertTrue(status_data["embedding_ready"])
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health?deep=1", timeout=10) as response:
                    deep = json.load(response)
                self.assertTrue(deep["embedding_probe"]["ok"])
                self.assertEqual(deep["embedding"]["model"], "embeddinggemma-2:latest")
                if api_sha:
                    self.assertEqual(deep["embedding"]["provider"], "openai")
                    self.assertTrue(deep["embedding"]["model_matches_bundle"])
                reused = call(["start"])
                self.assertEqual(reused.returncode, 0, reused.stderr + reused.stdout)
                self.assertIn("reused: True", reused.stdout)
                body = json.dumps({"comments": [{"id": "mock-1", "text": "synthetic mock embedding test"}]}).encode()
                req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/score", data=body,
                                             headers={"Content-Type": "application/json", "X-API-Key": secret}, method="POST")
                with urllib.request.urlopen(req, timeout=10) as response:
                    scored = json.load(response)
                self.assertEqual(scored["results"][0]["id"], "mock-1")
                self.assertIn("p_fish", scored["results"][0])
                stopped = call(["stop"])
                self.assertEqual(stopped.returncode, 0, stopped.stderr + stopped.stdout)
                self.assertFalse((data / "run/server.pid").exists())
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    try:
                        os.kill(api_pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.1)
                else:
                    self.fail(f"API PID {api_pid} still exists after stop")
                if api_sha:
                    import platform
                    evidence = {"launcher_version": __version__, "api_sha": api_sha,
                                "api_version": deep["version"], "api_script_sha256": hashlib.sha256(source).hexdigest(),
                                "api_script": str(script), "data_dir": str(data), "config_path": str(data / "config.json"),
                                "api_base": env["FISH_API_BASE"], "host": env["FISH_HOST"], "port": port,
                                "model_path": env["FISH_MODEL_PATH"], "resource_root": env["FISH_RESOURCE_ROOT"],
                                "commands": commands, "python": sys.version, "platform": platform.platform(),
                                "process_alive": status_data["process_alive"], "api_ready": status_data["api_ready"],
                                "embedding_ready": status_data["embedding_ready"], "deep_probe_ok": deep["embedding_probe"]["ok"],
                                "score_id": scored["results"][0]["id"], "reused": "reused: True" in reused.stdout,
                                "pid": api_pid, "pid_record_removed": not (data / "run/server.pid").exists(),
                                "pid_gone": True, "embedding_evidence": "synthetic local mock only; no real model or GPU claim"}
                    print("API_9C9D569_SMOKE_EVIDENCE=" + json.dumps(evidence, ensure_ascii=False), flush=True)
            finally:
                if (data / "run/server.pid").exists():
                    call(["stop"])
                mock_server.close()


if __name__ == "__main__":
    unittest.main()
