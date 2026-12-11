# 固定源码清单

此打包工作基于 base `3b99c1b5046663fc446b238fe7a69b8073d8c6db`。

| Source | 固定 SHA | 用途 |
|---|---|---|
| API | `9c9d5697feb72cf91596628dd15b15e0988c8957` | 唯一 HTTP API/provider 契约 |
| Launcher provenance/evidence | `cb30d4129966a03ecea24de6babb80998ac29b81` | launcher 固定源码及其只读证据快照 |
| Launcher runtime behavior | `0a8a378d181c6af59e1b7899130060ffc32cc799` | runtime 代码；在 provenance commit 中没有变化 |

`cb30d41` 是 `0a8a378` 的直接子提交，只增加 launcher README 和 `launcher/evidence/` 记录。Evidence 文件不作为产品资源打包；不包含 ONNX 模型权重。launcher runtime 文件树 SHA-256 记录在 `packaging/launcher-runtime-tree.sha256`，每个冻结包还记录所有 source pin、最终 packaging `SOURCE_SHA` 和 `SHA256SUMS`。

最终 packaging SHA 是包含本清单的打包分支提交 SHA；构建脚本拒绝 dirty worktree，并为每个目标平台分别生成带该 SHA 的 one-folder 目录。GitHub Actions artifacts 是 CI 验证产物，不代表正式 release。
