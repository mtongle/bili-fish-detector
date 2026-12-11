# 固定源码清单

此打包工作基于 base `3b99c1b5046663fc446b238fe7a69b8073d8c6db`。
API `server/server_api.py` 与 `server/config.example.json` 已直接集成在本源码树，构建和默认 launcher 从本树读取；没有独立 API checkout。

| Source | 固定 SHA | 用途 |
|---|---|---|
| API | `9c9d5697feb72cf91596628dd15b15e0988c8957` | 已集成源码的唯一 HTTP API/provider 契约 |
| Launcher provenance/evidence | `112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b` | launcher 固定源码；provenance 与 runtime 指向同一修复 commit |
| Launcher runtime behavior | `112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b` | runtime 代码；含 config-conflict fail-closed 与 Ollama tag 契约对齐修复 |

API source SHA: `9c9d5697feb72cf91596628dd15b15e0988c8957`
Launcher runtime tree SHA-256: `1b875e2b31f53a07013f14128c8d9084255e7c1f535d8225495efc3d507f49b2`

`112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b` 是本次修复 commit：launcher 只用持久化的 pid record 与 `run/api-config.json` 判断已运行实例身份，provider、api_base、model、host/port 或 embedded sidecar port 不一致时以 `config_conflict` 要求显式 stop/start，不会 spawn sidecar 或改写配置；`status` 分别报告运行身份与请求身份，不再按调用者环境声称 provider。pinned API 只接受 `embeddinggemma-2:latest`，因此 `--allow-unverified-model` 与 `allow_unverified_model` 在探测、写配置或启动 API 之前以 `unsupported_option` 失败，其他 Ollama tag 以 `model_identity` 失败。provenance 与 runtime pin 现在指向同一个 commit；`launcher/evidence/verify-368e125-macos-arm64.json` 仍是对更早 `368e125` runtime 的历史证据，不是对当前 runtime 的声明。当前 runtime 由 packaging workflow 在最终 head 上执行 source launcher、四平台 frozen、Docker/root Compose 与跨平台 checksum 校验。Evidence 文件不作为产品资源打包；不包含 ONNX 模型权重。launcher runtime 文件树 SHA-256 记录在 `packaging/launcher-runtime-tree.sha256`，每个冻结包还记录所有 source pin、最终 packaging `SOURCE_SHA` 和 `SHA256SUMS`。

| Integrated API file | Git blob SHA | SHA-256 of LF-normalized content |
|---|---|---|
| `server/server_api.py` | `ec2cc3e722a21a7a27947ad43275ef44204e1394` | `20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62` |
| `server/config.example.json` | `7ad7f78df38c12f23991a591146c527afe9b86ca` | `91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488` |

`server/tests/test_server_api.py` is included with the integrated source.

v0.1 candidate also records root `LICENSE` blob `886cb6c1e3e1318e5cb30090137c554c3a95604d` (MIT, Copyright (c) 2026 mtongle) and ships `THIRD_PARTY_NOTICES.md` plus `licenses/` mirrors with every release artifact. Frozen bundles write `SHA256SUMS` and its outer `.sha256` sidecar as UTF-8/ASCII with LF line endings, including on Windows.

最终 packaging SHA 是包含本清单的打包分支提交 SHA；构建脚本拒绝 dirty worktree，并为每个目标平台分别生成带该 SHA 的 one-folder 目录。GitHub Actions artifacts 是 CI 验证产物，不代表正式 release。
