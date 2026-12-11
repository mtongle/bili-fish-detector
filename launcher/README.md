# fish-detector launcher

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

## Commands and readiness

    fish-detector start [--interactive] [--download] [--degraded]
    fish-detector stop
    fish-detector status --json
    fish-detector doctor --json

status --json separates process_alive, api_ready, and embedding_ready. api_ready is based on /health; embedding_ready requires /health?deep=1 to report a successful real embedding probe. A basic /health 200 therefore does not imply score readiness. The JSON includes provider, model, model state, hardware, semantic contract, log paths, and stage/hint on failure. doctor --json reports dependency, config, API script, classifier model, port, provider/model, GPU, API health, and embedding probe checks with safe next actions.

start reuses a healthy launcher-owned API. A foreign process already occupying the selected API or embedded-sidecar port is reported as a conflict and is never killed. stop checks both the recorded PID and a random command/start token; it refuses to signal a PID that no longer matches this launcher. Graceful termination is attempted first, with a Windows-safe process-group/fallback path.

## Provider contract

- openai uses FISH_API_BASE, FISH_EMB_MODEL, and FISH_EMB_KEY and validates the actual OpenAI-compatible response. It does not claim local acceleration or semantic equivalence.
- ollama uses an existing service at http://127.0.0.1:11434 (override the probe host with FISH_OLLAMA_BASE) and embeddinggemma-2:latest by default. /api/tags must contain the exact tag, then /v1/embeddings must return one finite, L2-normalized 768-dimensional vector. embeddinggemma:latest and other tags require the explicit --allow-unverified-model override and are reported as semantically unverified. The launcher never starts, stops, installs, or silently replaces Ollama.
- embedded manages a loopback OpenAI-compatible sidecar using the existing fish_embedded.OnnxEmbedder. The API child is deliberately started with FISH_EMB_PROVIDER=openai, FISH_API_BASE=http://127.0.0.1:<sidecar-port>/v1, FISH_EMB_MODEL=embeddinggemma-2:latest, and a generated local client key, because the server API accepts only its openai/ollama provider values. The sidecar accepts an input string or list and returns indexed normalized 768-dimensional vectors at /v1/embeddings, with /health for sidecar readiness. It uses the repository int8 ONNX files and CPUExecutionProvider. This is a launcher-managed local implementation with the repository's model identity; it is not Ollama or MLX, and no Ollama equivalence or production semantic-accuracy claim is made. It never silently falls back to q4.

The classifier contract is explicit in status output: bare comment text, stripped and truncated to 600 characters by the existing server, with L2-normalized 768-dimensional embeddings. The launcher does not assert that an external provider has the same semantic distribution as the repository model.

## Embedded model download and offline use

No embedded model is downloaded by default. Model acquisition requires start --download, FISH_EMBEDDED_ALLOW_DOWNLOAD=1, or the explicit first-run GUI/terminal confirmation. FISH_EMBEDDED_MODEL_DIR selects a directory; FISH_EMBEDDED_OFFLINE=1 forbids network access. FISH_EMBEDDED_VARIANT=int8 is the only validated launcher variant; q4 is not a default or silent fallback.

The launcher manifest is copied from embedded/fish_embedded/embedder.py: model_quantized.onnx (495,165 bytes), model_quantized.onnx_data (313,724,928 bytes), and tokenizer.json (32,170,510 bytes), with exact SHA-256 verification. Downloads stream progress, retry transient network failures three times with backoff, discard mismatches, and report the model path and expected sizes. The existing embedded package remains the source of model files and inference semantics.

## Frozen/PyInstaller integration

The single integration function is fish_launcher.entry.child_command(role, token, marker). Development children run python -m fish_launcher --serve-api ... or --serve-embedder ...; frozen children run the frozen sys.executable with the same hidden mode. --serve-api resolves the existing server/server_api.py through FISH_SERVER_SCRIPT, FISH_RESOURCE_ROOT, _MEIPASS, the package root, or the executable directory, then runs that module with runpy.

The launcher has not been run from a PyInstaller bundle in this workspace. A bundle should collect tkinter/Tcl for the first-run window, numpy, server/server_api.py, fish_embedded, model/semantic_lgb.json, and, for embedded mode, onnxruntime and tokenizers; 3号 can inject the final resource root with FISH_RESOURCE_ROOT or the API module with FISH_SERVER_SCRIPT. Do not use sys.executable server/server_api.py in a frozen build.

## Evidence from this workspace

Commands run on Friday, December 11, 2026, macOS 27.2.1 arm64, Python 3.13.18:

    python3.13 -m compileall -q launcher
    PYTHONPATH=launcher .venv/bin/python -m unittest discover -s launcher/tests -v
    PYTHONPATH=launcher .venv/bin/python -m unittest launcher.tests.test_launcher.TestLocalApiSmoke.test_mock_embedding_local_api_start_score_reuse_conflict_stop -v

The full suite passed 30 tests. It includes mock-labeled provider, sidecar health/protocol, model retry/SHA, first-run, ownership, port conflict, duplicate-start, stop refusal, status/doctor JSON, Apple/NVIDIA/CPU/unknown hardware tests, plus the local API lifecycle smoke. The smoke starts the existing API with a temporary FISH_DATA_DIR and non-default port, calls /health, posts /v1/score, verifies duplicate-start reuse, stops the launcher-owned process, and checks that no API PID remains. Its embedding endpoint is a deterministic local mock and must not be treated as real model or GPU evidence.

The coordinator separately recorded one real macOS Ollama 0.40.21 observation: embeddinggemma-2:latest returned finite normalized 768-dimensional vectors and /api/ps reported nonzero size_vram with an mlx runner after inference. That is a single local macOS observation only; Windows, Linux, NVIDIA/other GPU, PyInstaller, Ollama installation/runtime download, and embedded ONNX inference with downloaded weights were not run here and are not claimed.

## Handoff

1号 can keep the existing API unchanged; the launcher sets FISH_CONFIG, FISH_API_KEY, FISH_API_BASE, FISH_EMB_PROVIDER, FISH_EMB_MODEL, FISH_EMB_KEY, FISH_MODEL_PATH, FISH_HOST, and FISH_PORT before invoking it. The env/config mapping is compatible with API fixed head 9c9d5697feb72cf91596628dd15b15e0988c8957; this workspace did not checkout or launch that SHA, so compatibility is covered by launcher env-contract tests rather than a server process run at that exact commit. 3号 should wire the console entry point/frozen resource collection around fish_launcher.entry.child_command, include the existing API and model assets, and test the hidden --serve-api path in the actual PyInstaller one-folder build. The current branch intentionally does not modify server/server_api.py, server/config.example.json, model assets, or embedded inference code.
