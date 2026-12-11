# 固定源码清单

此打包工作基于 base `3b99c1b5046663fc446b238fe7a69b8073d8c6db`。
API `server/server_api.py` 与 `server/config.example.json` 已直接集成在本源码树，构建和默认 launcher 从本树读取；没有独立 API checkout。

| Source | 固定 SHA | 用途 |
|---|---|---|
| API | `9c9d5697feb72cf91596628dd15b15e0988c8957` | 已集成源码的唯一 HTTP API/provider 契约 |
| Launcher provenance/evidence | `8cf1b8031d785ce455827f58b67134f409b70fc0` | launcher 固定源码及其只读证据快照 |
| Launcher runtime behavior | `368e1257073dde435a2a21681eb01da6f7921cb6` | runtime 代码；含 TLS 信任根与 embedded 持久化修复 |

API source SHA: `9c9d5697feb72cf91596628dd15b15e0988c8957`
Launcher runtime tree SHA-256: `82a3df0ac9ff40b3f44bdbd16fce2d6a3ee931494d9d15f29e5bbc1923d95358`

`8cf1b80` 是 `368e125` 的直接子提交，只增加 `launcher/evidence/verify-368e125-macos-arm64.json` 证据记录；`launcher/fish_launcher/` 在两个 commit 之间逐字节相同，因此 runtime 与 provenance pin 指向同一份运行时代码。runtime 修复 commit 为 `491d1d6aa6ebc51400963343238b6d9e524f654e`（保留 embedded launcher 模式并打包已验证的 TLS 信任根），`368e125` 只额外调整隔离的 frozen smoke builder 与 Tk 导入。Evidence 文件不作为产品资源打包；不包含 ONNX 模型权重。launcher runtime 文件树 SHA-256 记录在 `packaging/launcher-runtime-tree.sha256`，每个冻结包还记录所有 source pin、最终 packaging `SOURCE_SHA` 和 `SHA256SUMS`。

| Integrated API file | Git blob SHA | SHA-256 of LF-normalized content |
|---|---|---|
| `server/server_api.py` | `ec2cc3e722a21a7a27947ad43275ef44204e1394` | `20a378e05a2179df5ab83a0d656af1f02960b1ee01dd29d0a3f7277ba1103d62` |
| `server/config.example.json` | `7ad7f78df38c12f23991a591146c527afe9b86ca` | `91da73b4951e8e5545460adece85881fec75eadd258cfdddf99bd56ab1c28488` |

`server/tests/test_server_api.py` is included with the integrated source. Frozen bundles write `SHA256SUMS` and its outer `.sha256` sidecar as UTF-8/ASCII with LF line endings, including on Windows.

最终 packaging SHA 是包含本清单的打包分支提交 SHA；构建脚本拒绝 dirty worktree，并为每个目标平台分别生成带该 SHA 的 one-folder 目录。GitHub Actions artifacts 是 CI 验证产物，不代表正式 release。
