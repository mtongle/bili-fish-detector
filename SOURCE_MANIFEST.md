# 固定源码清单

此打包工作基于 base `3b99c1b5046663fc446b238fe7a69b8073d8c6db`。
API `server/server_api.py` 与 `server/config.example.json` 已直接集成在本源码树，构建和默认 launcher 从本树读取；没有独立 API checkout。

| Source | 固定 SHA | 用途 |
|---|---|---|
| API | `9c9d5697feb72cf91596628dd15b15e0988c8957` | 已集成源码的唯一 HTTP API/provider 契约 |
| Launcher provenance/evidence | `311c09e5183032e27b82266e37932a97b1751e32` | launcher 固定源码；provenance 与 runtime 指向同一修复 commit |
| Launcher runtime behavior | `311c09e5183032e27b82266e37932a97b1751e32` | runtime 代码；含身份记录互证、config-conflict fail-closed、q4 复用前校验与保存 endpoint 保留 |

API source SHA: `9c9d5697feb72cf91596628dd15b15e0988c8957`
Launcher runtime tree SHA-256: `74ac41a13e179e9abb9b5c180a0e7c71e8649492694606b8a2f4e4ab79a652d8`

`311c09e5183032e27b82266e37932a97b1751e32` 是 v0.1 候选的 launcher 固定 commit：launcher 用 pid record、`run/api-identity.json` 与 `run/api-config.json` 三者互证判断已运行实例身份；身份记录缺失或与 pid/token 不一致时报告 `running_identity_unknown` 且不声明 `embedding_ready`。provider、api_base、model、host/port 或 embedded sidecar port 不一致时以 `config_conflict` 要求显式 stop/start，不会 spawn sidecar 或改写配置；`status` 分别报告运行身份与请求身份，不再按调用者环境声称 provider。pinned API 只接受 `embeddinggemma-2:latest`，因此 `--allow-unverified-model` 与 `allow_unverified_model` 在探测、写配置或启动 API 之前以 `unsupported_option` 失败，其他 Ollama tag 以 `model_identity` 失败。provenance 与 runtime pin 现在指向同一个 commit；`launcher/evidence/verify-368e125-macos-arm64.json` 仍是对更早 `368e125` runtime 的历史证据，不是对当前 runtime 的声明。当前 runtime 由 packaging workflow 在最终 head 上执行 source launcher、四平台 frozen、Docker/root Compose 与跨平台 checksum 校验。Evidence 文件不作为产品资源打包；不包含 ONNX 模型权重。launcher runtime 文件树 SHA-256 记录在 `packaging/launcher-runtime-tree.sha256`，每个冻结包还记录所有 source pin、最终 packaging `SOURCE_SHA` 和 `SHA256SUMS`。

| Integrated API file | Git blob SHA | SHA-256 of LF-normalized content |
|---|---|---|
| `server/server_api.py` | `ec2cc3e722a21a7a27947ad43275ef44204e1394` | `20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62` |
| `server/config.example.json` | `7ad7f78df38c12f23991a591146c527afe9b86ca` | `91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488` |

`server/tests/test_server_api.py` is included with the integrated source.

v0.1 candidate also records root `LICENSE` blob `886cb6c1e3e1318e5cb30090137c554c3a95604d` (MIT, Copyright (c) 2026 mtongle) and ships `THIRD_PARTY_NOTICES.md` plus `licenses/` mirrors with every release artifact. Frozen bundles write `SHA256SUMS` and its outer `.sha256` sidecar as UTF-8/ASCII with LF line endings, including on Windows.

最终 packaging SHA 是包含本清单的打包分支提交 SHA；构建脚本拒绝 dirty worktree，并为每个目标平台分别生成带该 SHA 的 one-folder 目录。GitHub Actions artifacts 是 CI 验证产物，不代表正式 release。
