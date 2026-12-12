# 打包与部署

## 当前交付状态

本 v0.1 候选在统一分支上集成了 Chrome/Edge MV3 扩展与 Tampermonkey 用户脚本（源码位于 `browser-extension/` 与 `userscript/`），两者共享同一套已验证的评论发现与评分协议；插件默认关闭模型评分，仅在用户显式启用并主动点击时把评论正文发送到用户配置的 loopback 服务。当前仍是 draft PR，未创建标签或 Release。

本统一分支从 packaging source `9c8ad090a84012c6beb9244626c7a7b3a1d428ef` 集成 API commit `9c9d5697feb72cf91596628dd15b15e0988c8957`；其源文件直接位于 `server/`，默认源码 launcher、native build 与 Docker 都读取同一份文件。API lineage 基线仍记录为 `3b99c1b5046663fc446b238fe7a69b8073d8c6db`，不代表该旧 API 是默认源码。launcher provenance/evidence pin 与 runtime behavior pin 均为 `311c09e5183032e27b82266e37932a97b1751e32`：该修复 commit 让 launcher 在复用已运行 API 前比较持久化身份（provider、api_base、model、host/port、embedded sidecar port），不一致时返回 `config_conflict` 并要求显式 stop/start；`status` 以运行实例为准报告身份与语义；同时按 pinned API 契约禁用非默认 Ollama tag 的 override，在探测、写配置或启动 API 前返回 `unsupported_option` 或 `model_identity`。该 commit 还让 launcher 写入并交叉核对 `run/api-identity.json`（PID、启动 token、provider、endpoint、model、host/port）；身份记录缺失或不一致时 `status` 返回 `running_identity_unknown` 且不声明 `embedding_ready`，不会复用该进程。embedded q4 变体在复用与探测前失败；已保存的自定义 Ollama endpoint 在重启时保留，不再被重置为 11434。冻结包必须包含 `certifi==2026.11.20`，并把 `certifi/cacert.pem` 收集到 `_internal/certifi/cacert.pem`，否则缺少平台 CA 根的冻结解释器无法通过 HTTPS 下载模型。每个构建产物记录最终 packaging source SHA。CI 生成带 SHA-256 校验的短期 GitHub Actions artifact；候选阶段不创建正式 release，授权后由 `Release v0.1` workflow 在固定标签上重新构建并生成附件，仍不发布公开镜像。

HTTP API 契约由 server/server_api.py 定义：GET /health、带 X-API-Key 的 POST /v1/score、原有字段、状态码和错误语义。API provider 选择字段是 embedding_provider，环境覆盖项是 FISH_EMB_PROVIDER。CI 内部 mock 只验证 API 和打包连通性，不验证真实 embedding 或真实模型推理。

## 快速开始

原生入口运行 PyInstaller one-folder 包内冻结的 `fish-detector` launcher；开发/Docker 入口使用 `fish-detector start|stop|status|doctor`。安装目录可只读，配置与运行状态写入用户数据目录。

源码 checkout 可执行 `PYTHONPATH=launcher python -m fish_launcher start`，显式配置 provider、endpoint 和密钥即可。launcher 的默认资源定位会找到本树 `server/server_api.py`，不需要 `FISH_SERVER_SCRIPT`、`FISH_API_SOURCE_ROOT` 或外部 API checkout。`python packaging/source_smoke.py` 用明确标注的 synthetic embedding endpoint 验证此默认路径，并将 path、health version/provider/model、score 与 PID 清理记录到 `build/source-smoke-evidence.json`。

### 原生包

构建目标为 Windows x64、macOS arm64、macOS x64、Linux x64。当前提供带 packaging commit SHA 的 GitHub Actions artifact，包可用性以对应 commit 的全部 checks 为准。下载 artifact 后，Windows 解压内层 zip，macOS/Linux 解压内层 tar.gz（保留可执行权限）；核对旁边的 `.sha256` 和包内 `SHA256SUMS`。通过 start.bat、start.command 或 start.sh 启动；通过对应的 stop.* 停止，通过 doctor.* 检查配置与运行环境。目录中的 Python runtime 和依赖由 PyInstaller one-folder 包提供，用户不需安装 Python、Node 或开发依赖。启动器会将状态、随机服务 API key、PID 与日志写到用户数据目录；安装目录可以只读，也可以包含空格或中文。

### Docker Compose

Docker Engine 与 Docker Compose 是前置依赖。先设置可达的 `FISH_API_BASE` 与 `FISH_EMB_KEY`（可为 key 文件路径，容器路径须可读），再从仓库根目录执行：

    FISH_SOURCE_SHA="$(git rev-parse HEAD)" docker compose up --build -d
    docker compose logs -f fish-detector
    docker compose down

使用宿主机 Ollama 时，可在有 Docker 的机器上显式选择 provider：

    FISH_EMB_PROVIDER=ollama FISH_API_BASE=http://host.docker.internal:11434/v1 FISH_EMB_MODEL=embeddinggemma-2:latest docker compose up --build

Compose 使用非 root 用户、CPU 默认、持久化 `/data` 配置/key/log/PID 和 `/models` 可选模型卷，不请求 `privileged`。`FISH_CONFIG` 是 API 配置文件路径；Compose 将其设为 launcher 数据目录里的 `/data/config.json`。launcher 首次启动生成随机服务 `FISH_API_KEY`，以 0600 权限保存在 `/data/secrets/api_key`，再注入 API 子进程。查看当前 key 时可在本机终端执行 `docker compose exec -T fish-detector cat /data/secrets/api_key`；不要写入 Compose、镜像或日志。OpenAI-compatible provider 需要显式设置 `FISH_EMB_KEY` 和可达的 `FISH_API_BASE`；Compose 默认 endpoint 是 `new-api`。Compose 将 `FISH_EMB_PROVIDER` 作为 API 兼容变量传入 launcher，并在未设置 `FISH_EMBEDDING_PROVIDER` 时用它选择 launcher provider；显式 `FISH_EMBEDDING_PROVIDER` 优先。launcher 负责把最终选择映射到 API child 的 `FISH_EMB_PROVIDER`，并将 endpoint/model/key 环境变量覆盖 launcher 管理的 API config。容器绑定 `0.0.0.0`；本机原生服务默认绑定 `127.0.0.1:8790`。容器可通过 `host.docker.internal` 连接宿主机 Ollama 或其他兼容端点；Linux Compose 配置 host-gateway 映射。Docker 本身是前置依赖。当前镜像不提供容器内 NVIDIA GPU 模式；macOS Docker Desktop 不提供容器到宿主机 NVIDIA GPU 直通。

Compose healthcheck 保持浅层 `GET /health`：它表示 HTTP liveness 与 classifier bundle 已加载，不表示 embedding provider 可用，也不表示 `/v1/score` 已就绪。`GET /health?deep=1` 才是 live embedding readiness probe；它实际调用 provider（结果最多缓存 30 秒），失败时返回 `degraded`。CI 单独验证 deep probe，容器 healthcheck 语义不变。

## Provider 与模型

API 默认 provider 是 openai：使用 OpenAI 兼容的 embeddings endpoint（包括 new-api），通过 FISH_EMB_PROVIDER、FISH_API_BASE、FISH_EMB_MODEL 选择 endpoint/model，并为 openai 配置 FISH_EMB_KEY。该值从 API 配置文件读取后可被环境变量覆盖。应用默认不下载本地模型。

Ollama 是显式可选 API provider：设置 FISH_EMB_PROVIDER=ollama，并通过 FISH_API_BASE 和 FISH_EMB_MODEL 指向模型服务。endpoint 优先级为 `FISH_API_BASE` > `FISH_OLLAMA_BASE` > 持久化 `api_base` > 默认 `http://127.0.0.1:11434/v1`；已保存的自定义地址在重启时不会被重置为 11434，旧配置里的 OpenAI 占位地址（`http://new-api:3000/v1`）仍按未设置处理。API provider 必须验证实际 embedding 是 768 维、有限值；API 会在打分前做 L2 归一化。验证失败应报错，不能回退到伪造向量。openai provider 必须有 FISH_EMB_KEY；Ollama 可以不提供 key。当前官方库的 embeddinggemma-2:latest 是 740m、约 1.3 GB、768 维。请勿用旧版 embeddinggemma 或第三方同名 tag 声称与训练模型兼容。

native launcher selector 使用 `FISH_EMBEDDING_PROVIDER`；API config key 是 `embedding_provider`，API 环境覆盖项是 `FISH_EMB_PROVIDER`。固定 launcher 负责把 openai/ollama 选择映射给 API，并把 embedded 映射到本地 sidecar。Compose 将 `FISH_EMB_PROVIDER` 兼容映射到 launcher selector；显式设置 `FISH_EMBEDDING_PROVIDER` 时它优先。

768 维只证明形状兼容，不代表语义兼容。本项目训练权重的元数据记录 emb_model=embeddinggemma-2:latest、emb_convention=gemma_bare：对评论 strip、截断 600 字、不加 task prefix。EmbeddingGemma 2 的模型卡建议按任务加 instruction prefix；Ollama tag 或其预处理只要不同，就可能产生显著分数漂移。维度、有限值和归一化检查不能替代与训练语义/分数的实际对齐验收。见 [Ollama 官方模型页](https://ollama.com/library/embeddinggemma-2) 和 [ONNX 模型卡](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX)。

本地 embedded ONNX provider 只能在用户显式选择后启用，例如 `FISH_EMBEDDING_PROVIDER=embedded fish-detector start --download`。首次选择后才允许下载约 346 MB int8 权重和 tokenizer，并逐文件校验固定 SHA-256；下载/校验失败时服务不能报告 ready。默认 native/Docker 构建和默认启动不下载、也不包含模型权重。模型文件保存在 launcher 数据目录的 `models/` 或 Docker 的 `fish-models` volume。

## 配置、密钥与日志

- API 配置选择规则：设置 `FISH_CONFIG` 时使用指定文件；否则使用 `server/config.json`；所选文件不存在时回退到 `server/config.example.json`。launcher 显式把 `FISH_CONFIG` 指向其数据目录管理的 API 配置文件。
- FISH_DATA_DIR 由 launcher 管理可写状态。macOS/Linux 默认 ~/.fish-detector（可使用 XDG 等价路径）；Windows 默认 %LOCALAPPDATA%\fish-detector。环境变量可覆盖数据目录。
- launcher 首次启动生成随机服务 API key，并以仅当前用户可读写的权限保存（POSIX 0600）；默认监听 127.0.0.1:8790。FISH_HOST、FISH_PORT 显式覆盖默认值。Docker Compose 显式设容器内 host 为 0.0.0.0 以供端口映射访问。
- `fish-detector status --json` 查看进程/API/embedding 状态，`doctor` 检查配置/provider，`stop` 优雅停止；日志、PID、key 路径由 launcher 管理。launcher provenance pin 记录在 `packaging/launcher-source.sha`，runtime pin 和 evidence pin 分别在对应 `packaging/*-source.sha` 文件。
- Windows/Mac/Linux wrapper 只转交给同一 launcher 命令，不单独创建 PID、key 或日志路径。

用户数据目录中 `config.json` 是 launcher 管理的配置，`logs/server.log` 与 `logs/launcher.log` 是运行日志，`secrets/api_key` 是首次生成的服务 key；`run/server.pid` 与可选 `run/embedder.pid` 由 launcher 所有权检查保护。launcher 还为 API 写入 `run/api-identity.json`，记录 pid、随机启动 token、provider、endpoint、model、host 与 port；`status` 要求 PID 记录与该身份记录互相印证，缺失或不一致时报告 `running_identity_unknown` 且不声明 `embedding_ready`，也不会复用该进程。修改 PID 文件不能单独把 OpenAI 实例改标为 embedded。`FISH_CONFIG` 可指定另一个可写配置文件；`FISH_DATA_DIR` 覆盖其余状态目录。Windows key 使用当前用户 ACL，macOS/Linux 使用 0600。first-run 设置只选择用户明确指定的 provider；embedded 下载还需明确同意或 `start --download`。

## 平台与验证矩阵

| 平台 | 构建入口 | 当前证据 | 支持状态 |
|---|---|---|---|
| Windows x64 | GitHub `windows-latest` | 固定 launcher one-folder start/status/score/stop，synthetic provider | 对应 commit CI checks 记录结果 |
| macOS arm64 | GitHub `macos-15`，本机 arm64 | 本机已执行冻结 one-folder lifecycle smoke；synthetic provider | 对应 commit CI checks 记录四平台结果 |
| macOS x64 | GitHub `macos-15-intel` | 固定 launcher one-folder start/status/score/stop，synthetic provider | 对应 commit CI checks 记录结果 |
| Linux x64 | GitHub `ubuntu-latest` | 固定 launcher one-folder 与 Docker launcher smoke，synthetic provider | 本机无 Docker；Docker 证据来自 CI |
| Linux arm64 | 暂无 runner | PyInstaller 支持 Linux aarch64；ONNX Runtime wheels 需按 Python 版本、Linux ABI 和发行版核实；缺少本仓库 runner/实机证据 | 未验证，不承诺支持 |

PyInstaller 不是跨平台编译器，必须在目标操作系统/架构构建。PyInstaller 与 ONNX Runtime 提供 Linux aarch64 构建依赖，但 ABI/glibc 组合和本项目运行仍未验证；Linux arm64 不承诺支持。macOS arm64 使用当前可用的 `macos-15` runner，x64 使用 `macos-15-intel`。native jobs 在四个平台运行真实冻结 launcher `start/status/stop`，provider 使用合成 Ollama tags 和向量，验证隐藏 `--serve-api` 子进程与 API 协议。Docker jobs 以相同 API checkout 运行直接 API contract smoke 和根 Compose launcher 默认入口 smoke，覆盖 env provider、生成 API key、shallow/deep health、401/score、重复启动、停止和 PID 清理。mock 不代表真实 Ollama、ONNX 或 GPU 推理。

默认构建依赖固定为 NumPy 2.5.5、PyInstaller 6.22.3、ONNX Runtime 1.23.2、tokenizers 0.23.3；四个平台都实际 import ONNX Runtime 并检查 `CPUExecutionProvider` 存在。provider 可用性检查不等于模型加载或推理验证。macOS x64 没有 1.32.0 wheel，因此采用有四平台 cp312 wheel 的 1.23.2；launcher evidence 中真实 int8 ONNX 使用 1.32.0，不能当成冻结包中 1.23.2 的真实模型推理证据。

## 构建、校验与产物

目标平台上从集成分支的干净 checkout 构建；API 源码已在同一 `server/` 目录中，不需要另行 checkout：

    python -m pip install -r packaging/requirements-native.txt
    python -m pip install .
    python packaging/native/build.py
    python packaging/native/smoke.py dist/fish-detector-<packaging-sha>-<platform>-<arch>

构建脚本核对集成 API commit pin `packaging/api-source.sha`、`server/server_api.py` 与 `server/config.example.json` 的 SHA-256 和 launcher runtime tree attestation，并要求干净 worktree。默认构建直接使用本树 API，不从 `FISH_API_SOURCE_ROOT` 读取外部源码。launcher 固定 vendored 于 `launcher/`，运行时树 hash 还会与 `packaging/launcher-runtime-tree.sha256` 比较。所有平台使用同一 packaging source SHA；产物名为 `fish-detector-<source-sha>-<platform>-<arch>`，包内包含完整 source manifest、API/base/launcher/runtime/evidence pin 和 LF 格式 `SHA256SUMS`。清单列出每个 regular file 与解析后指向 regular file 的 symlink/hardlink，以文件内容计算 SHA-256；目录链接不产生内容行，但 archive verifier 会安全解析并确认目标存在。Verifier 拒绝绝对路径、越出 bundle root 的链接、循环和悬空目标，并检查清单覆盖全部 regular file 与 file links。构建还生成 LF 格式 `.sha256` 的 zip/tar.gz 归档。Windows runner 与 Linux runner 均解包并校验 Windows 归档；不需要依赖 CRLF 兼容选项。GitHub Actions artifact 名也包含 source SHA，artifact/checksum 位于该 PR commit 对应的 Packaging workflow run；统一分支的 matrix 通过 workflow_dispatch 在 head gate 放行后启动；不创建正式 release 或公开镜像。

冻结 launcher smoke 使用合成 embedding endpoint，只验证打包、资源定位、provider 适配、API 鉴权与生命周期；不会验证真实大模型推理。打包测试清除 `FISH_SERVER_SCRIPT` 和 `FISH_API_SOURCE_ROOT` 后启动，并检查包内 API 来源。Docker CI 直接使用 unified checkout 的 `server/server_api.py` 与 `server/config.example.json`，不 checkout 外部 API、不 bind mount API 源；它运行直接 API smoke 和 root Compose launcher smoke。本机若无 Docker，不能把 CI 结果称为本机 Docker 验证。

Docker smoke 需要 Docker Engine 与 Compose。从 unified checkout 根目录执行两个脚本；默认读取本树 API/config。只在需要显式锁定 API source pin 时设置 `FISH_SMOKE_API_SHA`：

    export FISH_SMOKE_API_SHA=9c9d5697feb72cf91596628dd15b15e0988c8957
    python packaging/internal/docker_smoke.py
    python packaging/internal/docker_launcher_smoke.py

根 Dockerfile 构建时由 `packaging/prepare_api.py` 校验本树 API pin、两个 API 文件 SHA-256 和 launcher runtime tree hash，并生成 `/app/SOURCE_MANIFEST.json`；它不下载 API 源或模型权重。launcher smoke 核对 manifest 中 packaging SHA 与 API/config 摘要、确认容器没有设置 `FISH_SERVER_SCRIPT`/`FISH_API_SOURCE_ROOT`，并验证 API 子进程由统一 launcher 启动。Docker 中使用随镜像 Python 运行时安装的同一 `fish-detector` console script；PyInstaller 冻结入口用于原生包。Docker 日志/inspect/脱敏 config 诊断（含 direct API 和 root Compose 测试）在失败路径也保存为 CI artifact。

## 签名、许可与已知限制

当前没有 Windows/macOS 签名或 Apple 公证凭据，最终包若构建仍为未签名。系统可能显示发行者/开发者未验证；本项目不指导绕过操作系统安全设置。签名/公证需要维护者提供对应平台凭据。

仓库源代码使用根目录 `LICENSE` 的 MIT（Copyright (c) 2026 mtongle）；该许可证不自动涵盖第三方依赖和外部模型权重。原生包、扩展 ZIP 与用户脚本 ZIP 都随附 `LICENSE` 和 `THIRD_PARTY_NOTICES.md`；原生包另含 `THIRD_PARTY_LICENSES/`（Python、NumPy、ONNX Runtime、tokenizers、certifi、PyInstaller bootloader、Tcl/Tk 的文本或固定镜像）。用户应查阅平台当前条款并自行承担账号与可用性风险；插件是独立非官方项目，未获平台授权或赞助。权重不放进默认包；单独下载/再分发时须核对并保留模型仓库、模型卡及适用的上游许可/NOTICE。模型下载使用固定 SHA-256 校验，这不替代模型使用/再分发许可审查。Python、NumPy、ONNX Runtime、tokenizers、PyInstaller 等依赖的许可也独立适用。

固定源码：base `3b99c1b5046663fc446b238fe7a69b8073d8c6db`、API `9c9d5697feb72cf91596628dd15b15e0988c8957`、launcher provenance/evidence 与 runtime behavior 均为 `311c09e5183032e27b82266e37932a97b1751e32`（runtime tree SHA-256 `74ac41a13e179e9abb9b5c180a0e7c71e8649492694606b8a2f4e4ab79a652d8`）。`launcher/evidence/verify-368e125-macos-arm64.json` 是对更早 `368e125` runtime 的历史证据，不是对当前 runtime 的声明；当前 runtime 由 packaging workflow 在最终 head 上执行 source launcher、四平台 frozen、Docker/root Compose 与跨平台 checksum 校验。历史 evidence 记录 macOS 上真实 int8 ONNX 首次网络下载、SHA 校验和 CPU 推理、首次设置 Tkinter GUI 显示，以及冻结包在无平台 CA 根时使用已验证 `certifi/cacert.pem` 的真实 HTTPS 下载与 embedded 模式持久化回归；它不证明网络重试/SHA 错误、Ollama/MLX 等价、分类精度、Windows/Linux/GPU。签名/公证无凭据，原生包未签名。
