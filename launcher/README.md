# fish-detector launcher

In the unified packaging branch, `server/server_api.py`, `server/config.example.json`, and `server/tests/` are integrated from API `9c9d5697feb72cf91596628dd15b15e0988c8957`. Source launches with `PYTHONPATH=launcher python -m fish_launcher start` resolve this tree's API without `FISH_SERVER_SCRIPT` or an external checkout. Packaging builds use this same source tree; see `PACKAGING.md` and `SOURCE_MANIFEST.md`. The historical evidence below describes its original provenance workspace; its temporary API overrides are not required for a unified launch. The launcher provenance/evidence pin and the runtime behavior pin are both `311c09e5183032e27b82266e37932a97b1751e32`; `launcher/fish_launcher/` is the code in that reviewed fix commit. The earlier `368e125` runtime evidence remains historical and does not describe this tree.

This package owns the local process lifecycle around the existing server/server_api.py. It does not copy classifier or scoring logic. Development entry points are PYTHONPATH=launcher python -m fish_launcher ... and the console script fish-detector ... after installing launcher/.

The launcher stores writable state under ~/.fish-detector on macOS/Linux, %LOCALAPPDATA%\\fish-detector on Windows, or FISH_DATA_DIR when set. It creates config.json, secrets/api_key, secrets/embedding_key, logs/server.log, logs/launcher.log, run/server.pid, run/embedder.pid, run/launcher.lock, and models/. API keys are generated with restrictive permissions and never printed.

## First start

In a terminal, run:

    PYTHONPATH=launcher python -m fish_launcher start --interactive

The terminal setup asks for openai, an already-running local ollama, or the self-contained embedded ONNX int8 provider. External OpenAI-compatible keys are entered through hidden input and saved privately. On a non-terminal native launch with no provider environment, the launcher opens a small tkinter setup window instead of failing immediately on a missing FISH_EMB_KEY. The GUI has explicit provider and model choices and an explicit checkbox/confirmation before downloading the verified 346 MB int8 model.

For a clean, non-interactive OpenAI-compatible start, set the provider and external key explicitly:

    FISH_DATA_DIR=/tmp/fish-clean \\
    FISH_EMBEDDING_PROVIDER=openai \\
    FISH_API_BASE=http://127.0.0.1:9000/v1 \\
    FISH_EMB_MODEL=your-model \\
    FISH_EMB_KEY=supplied-by-user \\
    FISH_PORT=8879 \\
    PYTHONPATH=launcher python -m fish_launcher start

The launcher validates one actual /v1/embeddings response before starting the API. It never substitutes a provider, model, fake vector, or degraded success unless --degraded is explicitly supplied. A selected non-loopback API host prints a warning and is never silently changed.

Provider precedence is FISH_EMBEDDING_PROVIDER > persisted launcher_provider > openai. The launcher config stores launcher_provider=openai|ollama|embedded separately from the API's embedding_provider=openai|ollama. For embedded mode the saved API endpoint is the managed sidecar URL while the API provider remains openai; the child receives a sanitized run/api-config.json containing no launcher_* settings. The old provider key and API-only configs are migrated safely: an old explicit provider value is retained, old embedding_provider=ollama remains Ollama, and an ambiguous OpenAI sidecar URL defaults to OpenAI. The launcher also persists launcher_embedded_port and launcher_embedded_model_dir so later starts can recreate the same sidecar environment without first-run GUI or the original environment overrides. Per-run download consent is never persisted.

## Commands and readiness

    fish-detector start [--interactive] [--download] [--degraded]
    fish-detector stop
    fish-detector status --json
    fish-detector doctor --json

status --json separates process_alive, api_ready, and embedding_ready. api_ready is based on /health; embedding_ready requires /health?deep=1 to report a successful real embedding probe. A basic /health 200 therefore does not imply score readiness. The JSON includes provider, model, model state, hardware, semantic contract, log paths, and stage/hint on failure. doctor --json reports dependency, config, API script, classifier model, port, provider/model, GPU, API health, and embedding probe checks with safe next actions.

start reuses a healthy launcher-owned API. A foreign process already occupying the selected API or embedded-sidecar port is reported as a conflict and is never killed. stop checks both the recorded PID and a random command/start token; it refuses to signal a PID that no longer matches this launcher. Graceful termination is attempted first, with a Windows-safe process-group/fallback path.

## Provider contract

- openai uses FISH_API_BASE, FISH_EMB_MODEL, and FISH_EMB_KEY and validates the actual OpenAI-compatible response. It does not claim local acceleration or semantic equivalence.
- ollama uses an existing service at http://127.0.0.1:11434 (override the probe host with FISH_OLLAMA_BASE) and embeddinggemma-2:latest by default. /api/tags must contain the exact tag, then /v1/embeddings must return one finite, L2-normalized 768-dimensional vector. The pinned API accepts only embeddinggemma-2:latest and rejects alternate tags at startup, so the launcher fails closed with a model_identity diagnostic before spawning the API; --allow-unverified-model is retained only to fail closed with an explicit unsupported_option diagnostic and cannot enable an alternate tag. The launcher never starts, stops, installs, or silently replaces Ollama.
- embedded manages a loopback OpenAI-compatible sidecar using the existing fish_embedded.OnnxEmbedder. The API child is deliberately started with FISH_EMB_PROVIDER=openai, FISH_API_BASE=http://127.0.0.1:<sidecar-port>/v1, FISH_EMB_MODEL=embeddinggemma-2:latest, and a generated local client key, because the server API accepts only its openai/ollama provider values. The sidecar accepts an input string or list and returns indexed normalized 768-dimensional vectors at /v1/embeddings, with /health for sidecar readiness. It uses the repository int8 ONNX files and CPUExecutionProvider. This is a launcher-managed local implementation with the repository's model identity; it is not Ollama or MLX, and no Ollama equivalence or production semantic-accuracy claim is made. It never silently falls back to q4.

The classifier contract is explicit in status output: bare comment text, stripped and truncated to 600 characters by the existing server, with L2-normalized 768-dimensional embeddings. The launcher does not assert that an external provider has the same semantic distribution as the repository model.

## Embedded model download and offline use

No embedded model is downloaded by default. Model acquisition requires start --download, FISH_EMBEDDED_ALLOW_DOWNLOAD=1, or the explicit first-run GUI/terminal confirmation. FISH_EMBEDDED_MODEL_DIR selects a directory; FISH_EMBEDDED_OFFLINE=1 forbids network access. FISH_EMBEDDED_VARIANT=int8 is the only validated launcher variant; q4 is not a default or silent fallback.

The launcher manifest is copied from embedded/fish_embedded/embedder.py: model_quantized.onnx (495,165 bytes), model_quantized.onnx_data (313,724,928 bytes), and tokenizer.json (32,170,510 bytes), with exact SHA-256 verification. Downloads stream progress, retry transient network failures three times with backoff, discard mismatches, and report the model path and expected sizes. The existing embedded package remains the source of model files and inference semantics.

## Frozen/PyInstaller integration

The single integration function is fish_launcher.entry.child_command(role, token, marker). Development children run python -m fish_launcher --serve-api ... or --serve-embedder ...; frozen children run the frozen sys.executable with the same hidden mode. --serve-api resolves the existing server/server_api.py through FISH_SERVER_SCRIPT, FISH_RESOURCE_ROOT, _MEIPASS, the package root, or the executable directory, then runs that module with runpy.

Frozen TLS starts with Python's verified platform trust store. If a frozen interpreter has no CA roots and neither SSL_CERT_FILE nor SSL_CERT_DIR is explicitly set, the launcher uses certifi/cacert.pem and passes that verified trust path to child processes. Explicit trust overrides remain honored, and certificate verification stays enabled. The PyInstaller one-folder build must include the certifi dependency and collect certifi/cacert.pem at _internal/certifi/cacert.pem. It should also collect tkinter/Tcl, numpy, server/server_api.py, fish_embedded, model/semantic_lgb.json, onnxruntime and tokenizers; FISH_RESOURCE_ROOT points to PyInstaller's resource root for the API and sidecar children. Do not use sys.executable server/server_api.py in a frozen build.

## Evidence from this workspace

Commands run on Friday, December 11, 2026, macOS 27.2.1 arm64, Python 3.13.18:

    python3.13 -m compileall -q launcher
    PYTHONPATH=launcher .venv/bin/python -m unittest discover -s launcher/tests -v
    PYTHONPATH=launcher .venv/bin/python -m unittest launcher.tests.test_launcher.TestLocalApiSmoke.test_mock_embedding_local_api_start_score_reuse_conflict_stop -v

The full suite passed 48 tests in about 9 seconds for launcher version 0.1.2. It includes mock-labeled provider, sidecar health/protocol, model retry/SHA, first-run, ownership, port conflict, duplicate-start, stop refusal, status/doctor JSON, Apple/NVIDIA/CPU/unknown hardware tests, plus local API process smokes. Process-level regressions cover openai-to-embedded reuse conflicts (running identity, no old-provider probe or score, no config rewrite) and the unsupported alternate Ollama override (fail closed before API spawn, no orphan PID). The smoke starts the API with a temporary FISH_DATA_DIR and non-default port, calls /health and /health?deep=1, posts /v1/score, verifies duplicate-start reuse, stops the launcher-owned process, and checks that no API PID remains. Its embedding endpoint is a deterministic local mock and must not be treated as real model or GPU evidence.

The focused API fixed-head smoke is reproducible with:

    PYTHONPATH=launcher .venv/bin/python -m unittest launcher.tests.test_launcher.TestLocalApiSmoke.test_mock_embedding_api_9c9d569_process_start_deep_score_reuse_stop -v

This test extracts server/server_api.py with git show 9c9d5697feb72cf91596628dd15b15e0988c8957:server/server_api.py to a temporary directory and passes it through FISH_SERVER_SCRIPT, without changing the repository server. The extracted API script SHA-256 was 20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62 and reported API version 2.0.0. FISH_MODEL_PATH points to this worktree's existing model/semantic_lgb.json; FISH_RESOURCE_ROOT points to this worktree for the unchanged fish_embedded import. The child commands were .venv/bin/python -m fish_launcher start, status --json, start, and stop, with FISH_EMBEDDING_PROVIDER=openai, FISH_API_BASE set to the temporary synthetic mock's /v1 endpoint, FISH_EMB_MODEL=embeddinggemma-2:latest, a synthetic mock client key, and a non-default FISH_PORT.

The recorded full-suite run used temporary API script /var/folders/3f/3m8894dx6z3b0lt4173m9s_h0000gn/T/tmpjwuc4bix/api-9c9d569/server/server_api.py, FISH_DATA_DIR=/var/folders/3f/3m8894dx6z3b0lt4173m9s_h0000gn/T/tmpjwuc4bix/data, and generated FISH_CONFIG at that directory's config.json. FISH_API_BASE was http://127.0.0.1:61198/v1 and the API bound to 127.0.0.1:61199. process_alive/api_ready/embedding_ready and the deep probe were true, API embedding.model was embeddinggemma-2:latest with model_matches_bundle=true, score returned mock-1, and duplicate start reused the process. API PID 23233 exited after stop, its PID record was removed, and the temporary directory was cleaned by the test. The test prints an API_9C9D569_SMOKE_EVIDENCE JSON record with the exact commands, temporary paths, versions, SHA, and PID cleanup result for each run. The focused smoke also passed separately in 1.711 seconds with PID 21423 removed.

This 0.1.1 revision supersedes the old 2f8d08a candidate: it removes the conflicting persisted provider alias, tests persistent/env provider precedence, and adds an actual API 9c9d569 process smoke. The original candidate had only API env-contract unit coverage for that SHA.

The coordinator separately recorded one real macOS Ollama 0.40.21 observation: embeddinggemma-2:latest returned finite normalized 768-dimensional vectors and /api/ps reported nonzero size_vram with an mlx runner after inference. That is a single local macOS observation only; Windows, Linux, NVIDIA/other GPU, PyInstaller, Ollama installation/runtime download, real model acquisition, and embedded ONNX inference with downloaded weights were not run here and are not claimed. The non-terminal first-run GUI was implemented but not launched or tested by double-click; first-run terminal behavior has mocked input coverage only.

## Handoff

1号 can keep the existing API unchanged; the launcher sets FISH_CONFIG, FISH_API_KEY, FISH_API_BASE, FISH_EMB_PROVIDER, FISH_EMB_MODEL, FISH_EMB_KEY, FISH_MODEL_PATH, FISH_HOST, and FISH_PORT before invoking it. API fixed head 9c9d5697feb72cf91596628dd15b15e0988c8957 passed the synthetic-embedding real process smoke above. 3号 should wire the console entry point/frozen resource collection around fish_launcher.entry.child_command, include the existing API and model assets, and test the hidden --serve-api path in the actual PyInstaller one-folder build. The current branch intentionally does not modify server/server_api.py, server/config.example.json, model assets, or embedded inference code.

## Follow-up real-model and first-run evidence

The committed evidence snapshots are in `launcher/evidence/`. The launcher provenance/evidence pin and runtime behavior pin are both `311c09e5183032e27b82266e37932a97b1751e32`; `verify-368e125-macos-arm64.json` is historical evidence for the pre-fix `368e125` runtime (fix commit `491d1d6aa6ebc51400963343238b6d9e524f654e`), not for the current tree. The current runtime is verified by the packaging workflow on the final head across the source launcher, four frozen platforms, Docker/root Compose, and cross-platform checksum jobs. The historical snapshot records real HTTPS model download through the bundled verified CA store, embedded provider persistence across a relaunch, CPU sidecar and deep health, a real score, and clean stop.

- `real-embedded-macos.json` records a clean temporary `FISH_DATA_DIR` with no model directory. The launcher performed an explicit real int8 download (start elapsed 14.689 s), verified all three exact sizes/SHA-256 values, started the sidecar and API 9c9d569, returned two finite 768-dimensional vectors with L2 norms 1.0 through `/health?deep=1`, scored two comments through `/v1/score` (`p_fish` 0.003202 and 0.002003), reported process_alive/api_ready/embedding_ready true, and stopped both owned processes; both PID records were removed and the temporary data/model directories were deleted. The HTML sidecar health reports `CPUExecutionProvider`. The real network succeeded on first attempts, so this run did not exercise retry; retry/backoff and SHA-mismatch branches are covered only by mock-transport unit tests. This is real ONNX int8 inference on CPU, not Ollama/MLX, and no semantic-accuracy equivalence with a real `embeddinggemma-2:latest` service is claimed.
- `first-run-gui-macos.json` and `first-run-gui-macos.png` record an actual non-terminal launch from an empty data directory with no provider/API-key/embedding-key environment. The tkinter window rendered and was inspected via Orca computer-use. The window was then closed/cancelled; the Save-and-start path and a packaged native double-click were not tested. No config, API key, sidecar, or API PID was created by this GUI run.

These snapshots are evidence only; their temporary logs and data were cleaned by the harness. Windows/Linux, native bundle, real Ollama installation, GPU acceleration, and cross-platform behavior remain unverified.
