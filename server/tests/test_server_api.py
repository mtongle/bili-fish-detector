"""Server protocol tests using deterministic mock embeddings only.

These tests verify HTTP/config behavior, not embedding quality or classifier accuracy.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import signal
import socket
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
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MODEL_PATH = ROOT / "model" / "semantic_lgb.json"
SERVER_PATH = ROOT / "server" / "server_api.py"
sys.path.insert(0, str(ROOT))

from server import server_api as api  # noqa: E402


def _bundle_config(**overrides):
    cfg = dict(api.DEFAULTS)
    cfg.update({
        "model_path": str(MODEL_PATH),
        "embedding_provider": "openai",
        "api_base": "http://127.0.0.1:11434/v1",
        "embedding_model": api.CLASSIFIER_EMBEDDING_MODEL,
        "host": "127.0.0.1",
        "port": 8790,
    })
    cfg.update(overrides)
    return cfg


@contextlib.contextmanager
def _loaded_config(config, *, env_overrides=None, omit=()):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        env = {
            "FISH_CONFIG": str(path),
            "FISH_API_KEY": "test-service-key",
            "FISH_EMB_KEY": "test-embedding-key",
        }
        env.update(env_overrides or {})
        for name in omit:
            env.pop(name, None)
        with mock.patch.dict(os.environ, env, clear=True):
            yield api.load_config()


def _vector(first=1.0):
    value = [0.0] * api.CLASSIFIER_EMBEDDING_DIM
    value[0] = first
    return value


def _response(items):
    return io.BytesIO(json.dumps({"data": items}).encode("utf-8"))


def _client(provider="openai", **overrides):
    cfg = _bundle_config(embedding_provider=provider, **overrides)
    cfg.update({"_emb_key": "test-embedding-key", "_api_key": "test-service-key"})
    if provider == "ollama":
        cfg["_emb_key"] = None
    return api.EmbeddingClient(cfg)


class TestStartupValidation(unittest.TestCase):
    def _startup_error(self, config, *, env_overrides=None, omit=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            env = {
                "FISH_CONFIG": str(path),
                "FISH_API_KEY": "test-service-key",
                "FISH_EMB_KEY": "test-embedding-key",
            }
            env.update(env_overrides or {})
            for name in omit:
                env.pop(name, None)
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(SystemExit) as caught:
                    api.main()
            return str(caught.exception)

    def _startup_error_with_meta(self, updates=None, remove=()):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
            for field in remove:
                bundle["meta"].pop(field, None)
            bundle["meta"].update(updates or {})
            model_path = Path(tmp) / "metadata-mutated-bundle.json"
            model_path.write_text(json.dumps(bundle), encoding="utf-8")
            return self._startup_error(_bundle_config(model_path=str(model_path)))

    def test_openai_missing_embedding_key_is_clear(self):
        message = self._startup_error(_bundle_config(), omit=("FISH_EMB_KEY",))
        self.assertIn("missing FISH_EMB_KEY", message)

    def test_ollama_allows_missing_embedding_key(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with _loaded_config(cfg, omit=("FISH_EMB_KEY",)) as loaded:
            self.assertIsNone(loaded["_emb_key"])
            self.assertEqual(loaded["embedding_provider"], "ollama")

    def test_ollama_requires_explicit_v1_base(self):
        cfg = _bundle_config(embedding_provider="ollama", api_base="http://127.0.0.1:11434")
        with self.assertRaisesRegex(api.ConfigurationError, "end with /v1"):
            with _loaded_config(cfg):
                pass

    def test_ollama_rejects_legacy_tag(self):
        cfg = _bundle_config(embedding_provider="ollama", embedding_model="embeddinggemma:latest")
        with self.assertRaisesRegex(api.ConfigurationError, "embeddinggemma-2:latest"):
            with _loaded_config(cfg, omit=("FISH_EMB_KEY",)):
                pass

    def test_unknown_provider_fails_at_startup(self):
        with self.assertRaisesRegex(api.ConfigurationError, "embedding_provider"):
            with _loaded_config(_bundle_config(embedding_provider="auto")):
                pass
        with self.assertRaisesRegex(api.ConfigurationError, "embedding_provider"):
            with _loaded_config(_bundle_config(), env_overrides={"FISH_EMB_PROVIDER": "auto"}):
                pass

    def test_configured_openai_alias_is_allowed_and_visible(self):
        cfg = _bundle_config(embedding_model="embeddinggemma:latest")
        with _loaded_config(cfg) as loaded:
            service = api.FishService(loaded)
        self.assertFalse(service.model_matches_bundle)
        health = service.health()
        self.assertFalse(health["embedding"]["model_matches_bundle"])
        self.assertEqual(health["embedding"]["model"], "embeddinggemma:latest")
        self.assertEqual(health["embedding"]["bundle_model"], api.CLASSIFIER_EMBEDDING_MODEL)

    def test_configured_openai_alias_is_logged_at_startup(self):
        cfg = _bundle_config(embedding_model="embeddinggemma:latest")
        fake_server = mock.Mock()
        stderr = io.StringIO()
        with _loaded_config(cfg) as loaded:
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                with mock.patch.object(api, "load_config", return_value=loaded), \
                     mock.patch.object(api, "ThreadingHTTPServer", return_value=fake_server), \
                     mock.patch.object(api.signal, "signal"):
                    api.main()
        self.assertIn("does not match classifier bundle metadata", stderr.getvalue())
        self.assertIn("embeddinggemma:latest", stderr.getvalue())

    def test_api_key_remains_required_for_ollama(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with self.assertRaisesRegex(api.ConfigurationError, "FISH_API_KEY"):
            with _loaded_config(cfg, omit=("FISH_API_KEY", "FISH_EMB_KEY")):
                pass

    def test_rejects_noncanonical_l2_metadata_at_startup(self):
        for value in (False, "true", 1):
            with self.subTest(value=value):
                message = self._startup_error_with_meta({"l2": value})
                self.assertIn("meta.l2 must be true", message)
        with self.subTest(value="missing"):
            message = self._startup_error_with_meta(remove=("l2",))
            self.assertIn("meta.l2 must be true", message)

    def test_rejects_wrong_metadata_dimensions_at_startup(self):
        for field in ("dim", "n_features"):
            with self.subTest(field=field):
                message = self._startup_error_with_meta({field: 767})
                self.assertIn(f"meta.{field} must be 768", message)


class TestEmbeddingProtocol(unittest.TestCase):
    def test_openai_compatible_batch_is_ordered_and_authorized(self):
        client = _client(embedding_batch_size=2)
        items = [
            {"index": 1, "embedding": _vector(2.0)},
            {"index": 0, "embedding": _vector(1.0)},
        ]
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response(items)) as call:
            result = client._post(["one", "two"])
        req = call.call_args.args[0]
        self.assertEqual(req.full_url, client.api_base + "/embeddings")
        self.assertEqual(req.get_header("Authorization"), "Bearer test-embedding-key")
        self.assertEqual(result.shape, (2, 768))
        self.assertEqual(result[0, 0], 1.0)
        self.assertEqual(result[1, 0], 2.0)

    def test_ollama_omits_authorization_when_key_is_absent(self):
        client = _client("ollama")
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": _vector()},
        ])) as call:
            result = client._post(["protocol test"])
        req = call.call_args.args[0]
        self.assertIsNone(req.get_header("Authorization"))
        self.assertEqual(result.shape, (1, 768))

    def test_embed_preserves_l2_normalization_contract(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": _vector(2.0)},
        ])):
            result = client.embed(["normalization protocol test"])
        self.assertAlmostEqual(float(np.linalg.norm(result[0])), 1.0)
        self.assertEqual(result.shape, (1, 768))

    def test_l2_normalize_large_finite_vector_is_unit_length(self):
        vector = np.zeros((1, 768), dtype=np.float64)
        vector[0, :2] = 1e200
        normalized = api.l2_normalize(vector)
        self.assertTrue(np.isfinite(normalized).all())
        self.assertAlmostEqual(float(np.linalg.norm(normalized[0])), 1.0)
        self.assertAlmostEqual(float(normalized[0, 0]), 1.0 / np.sqrt(2.0))

    def test_l2_normalize_keeps_normal_range_values(self):
        vector = np.zeros((1, 768), dtype=np.float64)
        vector[0, :2] = (3.0, 4.0)
        normalized = api.l2_normalize(vector)
        self.assertTrue(np.isfinite(normalized).all())
        self.assertAlmostEqual(float(np.linalg.norm(normalized[0])), 1.0)
        np.testing.assert_allclose(normalized[0, :2], (0.6, 0.8), rtol=0, atol=0)

    def test_rejects_all_zero_embedding(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": _vector(0.0)},
        ])):
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "zero vector"):
                client.embed(["all zero embedding"])

    def test_rejects_batch_containing_zero_embedding_row(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": _vector()},
            {"index": 1, "embedding": _vector(0.0)},
        ])):
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "zero vector"):
                client.embed(["valid row", "zero row"])
        self.assertEqual(client._cache, {})

    def test_rejects_wrong_count(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([])):
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "invalid response"):
                client._post(["one"])

    def test_rejects_wrong_dimension(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": [0.0] * 767},
        ])):
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "shape"):
                client._post(["one"])

    def test_rejects_nonfinite_values(self):
        client = _client(embedding_retries=0)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response([
            {"index": 0, "embedding": _vector(float("nan"))},
        ])):
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "non-finite"):
                client._post(["one"])

    def test_classifies_timeout_network_http_and_protocol_without_secrets(self):
        client = _client(embedding_retries=0)
        cases = (
            (TimeoutError("private timeout details"), "timed out"),
            (urllib.error.URLError("private upstream details"), "network error"),
            (urllib.error.HTTPError("https://example.invalid", 503, "private body", {}, io.BytesIO(b"private body")),
             "HTTP error (status 503)"),
            (OSError("private protocol details"), "network error"),
        )
        for raised, expected in cases:
            with self.subTest(expected=expected):
                with mock.patch.object(api.urllib.request, "urlopen", side_effect=raised):
                    with self.assertRaises(api.EmbeddingError) as caught:
                        client._post(["private request body"])
                message = str(caught.exception)
                self.assertIn(expected, message)
                self.assertNotIn("private", message)

    def test_invalid_json_is_protocol_error_without_retry_or_body_echo(self):
        client = _client(embedding_retries=2)
        with mock.patch.object(api.urllib.request, "urlopen", return_value=io.BytesIO(b"private body")) as upstream, \
             mock.patch.object(api.time, "sleep") as sleep:
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "invalid response") as caught:
                client._post(["private request body"])
        self.assertEqual(upstream.call_count, 1)
        sleep.assert_not_called()
        self.assertNotIn("private", str(caught.exception))

    def test_truncated_http_200_response_retries(self):
        client = _client(embedding_retries=2)
        truncated = mock.MagicMock()
        truncated.__enter__.return_value = truncated
        truncated.read.side_effect = http.client.IncompleteRead(b"{\"data\":", 10)
        complete = _response([
            {"index": 0, "embedding": _vector()},
        ])
        with mock.patch.object(api.urllib.request, "urlopen",
                               side_effect=[truncated, truncated, complete]) as upstream, \
             mock.patch.object(api.time, "sleep"):
            result = client._post(["truncated response test"])
        self.assertEqual(upstream.call_count, 3)
        self.assertEqual(result.shape, (1, 768))

    def test_numeric_conversion_overflow_is_protocol_error_without_retry(self):
        client = _client(embedding_retries=2)
        items = [{"index": 0, "embedding": [10 ** 400] + [0.0] * 767}]
        with mock.patch.object(api.urllib.request, "urlopen", return_value=_response(items)) as upstream:
            with self.assertRaisesRegex(api.EmbeddingProtocolError, "invalid response"):
                client._post(["overflow protocol test"])
        self.assertEqual(upstream.call_count, 1)

    def test_deep_probe_bypasses_vector_lru(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with _loaded_config(cfg, omit=("FISH_EMB_KEY",)) as loaded:
            service = api.FishService(loaded)
        service.emb.retries = 0
        vector = np.zeros((1, 768), dtype=np.float64)
        vector[0, 0] = 1.0
        with mock.patch.object(service.emb, "_post", return_value=vector) as post:
            service.emb.embed(["health"])
            self.assertEqual(len(service.emb._cache), 1)
            health = service.health(deep=True)
        self.assertEqual(post.call_count, 2)
        self.assertTrue(health["embedding_probe"]["ok"])

    def test_deep_probe_uses_30_second_ttl(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with _loaded_config(cfg, omit=("FISH_EMB_KEY",)) as loaded:
            clock = {"now": 100.0}
            vector = np.zeros((1, 768), dtype=np.float64)
            vector[0, 0] = 1.0
            with mock.patch.object(api.time, "time", side_effect=lambda: clock["now"]):
                service = api.FishService(loaded)
                service.emb.retries = 0
                # _post is a protocol-only upstream stand-in; vectors make no accuracy claim.
                with mock.patch.object(service.emb, "_post", return_value=vector) as post:
                    first = service.health(deep=True)
                    self.assertTrue(first["embedding_probe"]["ok"])
                    self.assertEqual(post.call_count, 1)

                    clock["now"] = 129.999
                    cached = service.health(deep=True)
                    self.assertTrue(cached["embedding_probe"]["ok"])
                    self.assertEqual(post.call_count, 1)

                    clock["now"] = 130.001
                    refreshed = service.health(deep=True)
                    self.assertTrue(refreshed["embedding_probe"]["ok"])
                    self.assertEqual(post.call_count, 2)

    def test_deep_probe_reports_degraded_on_upstream_failure(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with _loaded_config(cfg, omit=("FISH_EMB_KEY",)) as loaded:
            service = api.FishService(loaded)
        service.emb.retries = 0
        with mock.patch.object(service.emb, "_post",
                               side_effect=api.EmbeddingError("embedding upstream timed out")):
            health = service.health(deep=True)
        self.assertEqual(health["status"], "degraded")
        self.assertFalse(health["embedding_probe"]["ok"])
        self.assertEqual(health["embedding_probe"]["error"],
                         "embedding upstream timed out")

    def test_health_preserves_existing_fields(self):
        cfg = _bundle_config(embedding_provider="ollama")
        with _loaded_config(cfg, omit=("FISH_EMB_KEY",)) as loaded:
            health = api.FishService(loaded).health()
        self.assertEqual(health["status"], "ok")
        self.assertTrue({"status", "version", "uptime_s", "model", "load_s",
                         "embedding", "requests"}.issubset(health))
        self.assertTrue({"loaded", "tag", "dim", "trees", "max_depth",
                         "path", "threshold_recommended"}.issubset(health["model"]))


class TestAccessLogging(unittest.TestCase):
    def test_query_string_is_redacted(self):
        handler = object.__new__(api.Handler)
        handler.command = "GET"
        handler.path = "/health?token=private-query-value"
        output = io.StringIO()
        with mock.patch.object(api.sys, "stderr", output):
            handler.log_message("ignored format", "ignored argument")
        self.assertIn("GET /health", output.getvalue())
        self.assertNotIn("private-query-value", output.getvalue())


class MockEmbeddingHandler(BaseHTTPRequestHandler):
    """Protocol-only upstream fixture; vectors are synthetic and prove no accuracy."""

    requests = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        self.__class__.requests.append((self.path, body, self.headers.get("Authorization")))
        texts = body.get("input", [])
        items = []
        for i, text in enumerate(texts):
            vector = [0.0] * 767 if text == "bad-dim" else _vector()
            items.append({"index": i, "embedding": vector})
        raw = json.dumps({"data": items}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, _fmt, *_args):
        pass


class TestServerProcessProtocolSmoke(unittest.TestCase):
    def test_startup_health_score_and_sigterm_with_mock_upstream(self):
        MockEmbeddingHandler.requests = []
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), MockEmbeddingHandler)
        upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        upstream_thread.start()
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "server-config.json"
            api_port = self._free_port()
            config = _bundle_config(
                api_base=f"http://127.0.0.1:{upstream.server_port}/v1",
                embedding_retries=0, embedding_batch_delay_ms=0,
                host="127.0.0.1", port=api_port, max_comments=10,
            )
            config_path.write_text(json.dumps(config), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("FISH_")}
            env.update({
                "FISH_CONFIG": str(config_path),
                "FISH_API_KEY": "test-service-key",
                "FISH_EMB_KEY": "test-embedding-key",
            })
            process = subprocess.Popen(
                [sys.executable, str(SERVER_PATH)], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, env=env)
            base = f"http://127.0.0.1:{api_port}"
            try:
                health_status, health = self._wait_for_health(process, base)
                self.assertEqual(health_status, 200)
                self.assertEqual(health["status"], "ok")
                self.assertTrue(health["model"]["loaded"])
                self.assertTrue({"status", "version", "uptime_s", "model", "load_s",
                                 "embedding", "requests"}.issubset(health))
                self.assertTrue({"loaded", "tag", "dim", "trees", "max_depth", "path",
                                 "threshold_recommended"}.issubset(health["model"]))
                self.assertEqual(health["embedding"]["provider"], "openai")
                self.assertTrue(health["embedding"]["model_matches_bundle"])

                request = urllib.request.Request(
                    base + "/v1/score",
                    data=json.dumps({"comments": [{"id": "c1", "text": "health"}]}).encode(),
                    headers={"Content-Type": "application/json",
                             "X-API-Key": "test-service-key"},
                    method="POST")
                with urllib.request.urlopen(request, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    result = json.load(resp)
                self.assertTrue({"results", "warnings", "_timing"}.issubset(result))
                self.assertEqual(result["results"][0]["id"], "c1")
                self.assertEqual(result["results"][0]["model"], "semantic_lgb")
                self.assertTrue({"id", "p_fish", "model"}.issubset(result["results"][0]))
                self.assertTrue(0.0 <= result["results"][0]["p_fish"] <= 1.0)
                self.assertEqual(result["warnings"], [])
                self.assertTrue({"embed_ms", "total_ms", "server_ms"}.issubset(result["_timing"]))
                self.assertEqual(len(MockEmbeddingHandler.requests), 1)

                unauth = urllib.request.Request(
                    base + "/v1/score",
                    data=json.dumps({"comments": [{"text": "blocked"}]}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    urllib.request.urlopen(unauth, timeout=3)
                self.assertEqual(denied.exception.code, 401)
                denied.exception.close()

                with urllib.request.urlopen(base + "/health?deep=1", timeout=3) as resp:
                    deep = json.load(resp)
                self.assertEqual(deep["status"], "ok")
                self.assertTrue(deep["embedding_probe"]["ok"])
                # The score cached text=health; deep readiness still makes an upstream request.
                self.assertEqual(len(MockEmbeddingHandler.requests), 2)
                self.assertEqual(MockEmbeddingHandler.requests[0][0], "/v1/embeddings")
                self.assertEqual(MockEmbeddingHandler.requests[0][2], "Bearer test-embedding-key")

                invalid = urllib.request.Request(
                    base + "/v1/score",
                    data=json.dumps({"comments": [{"text": "bad-dim"}]}).encode(),
                    headers={"Content-Type": "application/json",
                             "X-API-Key": "test-service-key"},
                    method="POST")
                with self.assertRaises(urllib.error.HTTPError) as upstream_failure:
                    urllib.request.urlopen(invalid, timeout=3)
                self.assertEqual(upstream_failure.exception.code, 502)
                failure = json.load(upstream_failure.exception)
                self.assertIn("expected (1, 768)", failure["error"])
                upstream_failure.exception.close()

                process.send_signal(signal.SIGTERM)
                process.wait(timeout=5)
                self.assertEqual(process.returncode, 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                process.communicate(timeout=2)
                upstream.shutdown()
                upstream.server_close()
                upstream_thread.join(timeout=2)

    @staticmethod
    def _free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    @staticmethod
    def _wait_for_health(process, base):
        deadline = time.monotonic() + 8
        last_error = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=1)
                raise AssertionError(
                    f"server exited before health check (exit={process.returncode})\n{stdout}\n{stderr}")
            try:
                with urllib.request.urlopen(base + "/health", timeout=0.5) as resp:
                    return resp.status, json.load(resp)
            except (OSError, urllib.error.URLError) as exc:
                last_error = exc
                time.sleep(0.05)
        raise AssertionError(f"server health check timed out: {last_error}")


if __name__ == "__main__":
    unittest.main()
