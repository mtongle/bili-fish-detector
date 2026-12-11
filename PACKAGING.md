# 打包与部署

## 当前交付状态

本分支基于固定基线 3b99c1b5046663fc446b238fe7a69b8073d8c6db。该基线没有统一的 fish_launcher 或根目录 pyproject.toml。因此此提交提供冻结、Docker、Compose、CI 和文档骨架，并用当前服务做明确标注的内部冒烟；它不交付可供用户运行的原生包或最终 Docker 镜像。python packaging/native/build.py 与根目录 Dockerfile 会在缺少 launcher 时明确报 BLOCKED-ON-LAUNCHER。不会以旧的 server_api.py 入口替代 launcher，也没有创建发布或镜像。

唯一 HTTP API 契约继续由 server/server_api.py 定义：GET /health、带 X-API-Key 的 POST /v1/score、原有字段、状态码和错误语义不变。CI 内部 mock 只验证 API 和打包连通性，不验证真实 embedding 或真实模型推理。

## 快速开始

以下是 launcher 集成后用户包应提供的入口；在 launcher 到达本分支并通过 CI 前，原生包和 Compose 尚不能启动。

### 原生包

发布矩阵为 Windows x64、macOS arm64、macOS x64、Linux x64。下载与当前 release commit SHA 对应的平台目录，解压后通过 start.bat、start.command 或 start.sh 启动；通过对应的 stop.* 停止，通过 doctor.* 检查配置与运行环境。目录中的 Python runtime 和依赖由 PyInstaller one-folder 包提供，用户不需安装 Python、Node 或开发依赖。启动器会将状态、随机服务 API key、PID 与日志写到用户数据目录；安装目录可以只读，也可以包含空格或中文。

### Docker Compose

Docker Engine 与 Docker Compose 是前置依赖。集成完成后，从仓库根目录执行：

    docker compose up --build -d
    docker compose logs -f fish-detector
    docker compose down

使用宿主机 Ollama 时，可在有 Docker 的机器上显式选择 provider：

    FISH_EMB_PROVIDER=ollama FISH_API_BASE=http://host.docker.internal:11434/v1 FISH_EMB_MODEL=embeddinggemma-2:latest docker compose up --build

Compose 使用非 root 用户、CPU 默认、独立配置挂载和持久化数据/模型卷，不请求 privileged。FISH_CONFIG_FILE 选择只读 API 配置文件，FISH_DATA_DIR 是 launcher 管理的状态目录，二者用途不同。默认 OpenAI-compatible provider 需要显式设置 FISH_EMB_KEY 和可达的 FISH_API_BASE；Compose 默认沿用 new-api endpoint。Compose 将 FISH_CONFIG 指向被挂载的配置文件，然后由 FISH_EMB_PROVIDER、FISH_API_BASE、FISH_EMB_MODEL、FISH_EMB_KEY 环境变量覆盖该文件里的 provider 和 endpoint 配置。容器显式绑定 0.0.0.0；本机原生服务默认绑定 127.0.0.1:8790。容器可通过 host.docker.internal 连接宿主机上的 Ollama 或其他兼容端点；Linux Compose 通过 host-gateway 映射该主机名。当前不提供容器内 NVIDIA GPU 模式；在宿主机运行的 Ollama 可自行管理 GPU，但这不是容器 GPU 加速。macOS 上的 Docker Desktop 不提供容器到宿主机 NVIDIA GPU 的直通。

## Provider 与模型

API 默认 provider 是 openai：使用 OpenAI 兼容的 embeddings endpoint（包括 new-api），通过 FISH_EMB_PROVIDER、FISH_API_BASE、FISH_EMB_MODEL 选择 endpoint/model，并为 openai 配置 FISH_EMB_KEY。该值从 API 配置文件读取后可被环境变量覆盖。应用默认不下载本地模型。

Ollama 是显式可选 API provider：设置 FISH_EMB_PROVIDER=ollama，并通过 FISH_API_BASE 和 FISH_EMB_MODEL 指向模型服务。API provider 必须验证实际 embedding 是 768 维、有限值且 L2 归一化；验证失败应报错，不能回退到伪造向量。openai provider 必须有 FISH_EMB_KEY；Ollama 可以不提供 key。当前官方库的 embeddinggemma-2:latest 是 740m、约 1.3 GB、768 维。请勿用旧版 embeddinggemma 或第三方同名 tag 声称与训练模型兼容。

native launcher 的 provider selector 按 launcher 契约使用 FISH_EMBEDDING_PROVIDER；launcher 必须把 openai/ollama 选择传给 server API 的 FISH_EMB_PROVIDER。Docker Compose 直接传 FISH_EMB_PROVIDER，避免只向 launcher 传入另一个名称。launcher 当前未进入本分支，因此这层翻译和 embedded adapter 尚未集成。

768 维只证明形状兼容，不代表语义兼容。本项目训练权重的元数据记录 emb_model=embeddinggemma-2:latest、emb_convention=gemma_bare：对评论 strip、截断 600 字、不加 task prefix。EmbeddingGemma 2 的模型卡建议按任务加 instruction prefix；Ollama tag 或其预处理只要不同，就可能产生显著分数漂移。维度、有限值和归一化检查不能替代与训练语义/分数的实际对齐验收。见 [Ollama 官方模型页](https://ollama.com/library/embeddinggemma-2) 和 [ONNX 模型卡](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX)。

本地 embedded ONNX provider 只能在用户通过 launcher 显式选择后启用；server API 当前 provider PR 只支持 openai/ollama，因此 embedded 仍等待 launcher/provider 适配层集成。集成后，首次显式选择才可下载约 346 MB int8 权重与 tokenizer，并逐文件校验固定 SHA-256；下载或校验失败时服务不能报告已就绪。默认 native/Docker 构建和默认启动都不下载、也不包含这 346 MB 权重。模型文件应保存在配置的模型目录或 Docker 的 fish-models volume。

## 配置、密钥与日志

- API 配置优先级：FISH_CONFIG → server/config.json → server/config.example.json。FISH_CONFIG 指 API 配置文件；不要把 FISH_DATA_DIR/config.json 当作 API 配置约定。
- FISH_DATA_DIR 由 launcher 管理可写状态。macOS/Linux 默认 ~/.fish-detector（可使用 XDG 等价路径）；Windows 默认 %LOCALAPPDATA%\fish-detector。环境变量可覆盖数据目录。
- launcher 首次启动生成随机服务 API key，并以仅当前用户可读写的权限保存（POSIX 0600）；默认监听 127.0.0.1:8790。FISH_HOST、FISH_PORT 显式覆盖默认值。Docker Compose 显式设容器内 host 为 0.0.0.0 以供端口映射访问。
- fish-detector status 查看运行状态，doctor 检查配置/provider，stop 优雅停止；日志、PID、key 路径与具体用户数据目录由 launcher 管理。等 launcher 接口落地后，本节会补准确文件路径和 key 的安全读取方式。
- Windows/Mac/Linux wrapper 只转交给同一 launcher 命令，不单独创建 PID、key 或日志路径。

## 平台与验证矩阵

| 平台 | 构建入口 | 当前证据 | 支持状态 |
|---|---|---|---|
| Windows x64 | GitHub windows-latest | CI 内部 one-folder API mock smoke；最终 launcher 包未构建 | 待 launcher 与 runner CI 通过 |
| macOS arm64 | GitHub macos-15 | 本机 Python 3.12.16 下内部 one-folder API build 与 mock smoke 通过 | 待最终 launcher 包 CI 通过 |
| macOS x64 | GitHub macos-15-intel | 等待目标 runner 内部 smoke；最终 launcher 包未构建 | 待最终 launcher 包 CI 通过 |
| Linux x64 | GitHub ubuntu-latest | Docker 可在 GitHub runner 实测；本机没有 Docker | 待最终 launcher 包 CI 通过 |
| Linux arm64 | 暂无 runner | PyInstaller 支持 Linux aarch64；ONNX Runtime wheels 需按 Python 版本、Linux ABI 和发行版核实；缺少本仓库 runner/实机证据 | 未验证，不承诺支持 |

PyInstaller 不是跨平台编译器，必须在目标操作系统/架构上构建。PyInstaller 6.22.3 和 ONNX Runtime 1.32.0 发布了 Linux aarch64 构建依赖；ONNX Runtime 的 manylinux aarch64 wheel 需要匹配 Python ABI 与 glibc。它们说明 Linux arm64 有构建路径，不等于本项目有运行证据；见 [PyInstaller wheels](https://pypi.org/project/pyinstaller/6.22.3/#files) 与 [ONNX Runtime wheels](https://pypi.org/project/onnxruntime/1.32.0/#files)。GitHub hosted runner 不接受原计划的 macos-14 label，本次 CI 记录该调度失败后改用 macos-15 arm64 与 macos-15-intel x64。native job 在四个平台构建并启动内部 API smoke bundle，检查 /health、无 key 的 401 和有 key 的 /v1/score，并在 job summary 记录 source SHA 与包内 SHA256SUMS。Docker job checkout API provider PR #1 固定 head 65bfc9cf79d6e85e91d16940523e560e2fdfd29d，确认其 pinned config 声明 openai、Compose 环境变量将 provider 覆盖为 ollama、Ollama 不要求 key、openai 缺 key 会启动失败，并通过合成 embedding 验证 /health.embedding.provider 与 /v1/score，然后清理容器/网络/卷。它验证环境变量映射与 API 协议，不验证真实 Ollama 模型、GPU、EmbeddingGemma ONNX 或分类精度。

## 构建、校验与产物

最终原生包需要在各目标 runner 上运行以下命令；仓库带有 one-folder spec 和固定入口脚本：

    python -m pip install -r packaging/requirements-native.txt
    python -m pip install -e ./embedded
    python -m pip install .
    python packaging/native/build.py

构建前提是 launcher 合入本工作分支、根目录 pyproject.toml 定义 fish-detector console script，并在 PyInstaller collect 下包含实际 launcher 模块。所有平台都从同一个固定 source SHA 构建，产物应按 fish-detector-<source-sha>-<platform>-<arch> 命名并附 SHA256SUMS。在 #1 确认固定 source SHA 且 launcher 集成通过前，不会生成或发布用户 artifact/release。当前无 artifact 链接或可下载包。

当前 CI 冒烟可在 checkout 根目录手动复现：

    python -m pip install -r packaging/requirements-smoke.txt
    python -m PyInstaller --noconfirm --clean \
      --distpath "/tmp/fish detector smoke dist" \
      --workpath "/tmp/fish detector smoke build" \
      packaging/internal/server_smoke.spec
    python packaging/internal/smoke.py \
      --bundle "/tmp/fish detector smoke dist/fish-server-internal-smoke"

Docker 内部构建/冒烟脚本需要 Docker Engine、Compose，以及 API PR #1 固定 head 65bfc9cf79d6e85e91d16940523e560e2fdfd29d 的 server_api.py/config.example.json 路径；GitHub workflow 会提供该路径并执行真实容器 build。当前本机没有 Docker，未执行本机 Docker build。该内部测试不代表最终 launcher 镜像可构建。

## 签名、许可与已知限制

当前没有 Windows/macOS 签名或 Apple 公证凭据，最终包若构建仍为未签名。系统可能显示发行者/开发者未验证；本项目不指导绕过操作系统安全设置。签名/公证需要维护者提供对应平台凭据。

仓库源代码使用 MIT；该许可证不自动涵盖外部模型权重。EmbeddingGemma 2 ONNX 模型卡标注 Apache 2.0，权重不放进本项目默认包；单独下载/再分发时必须检查并保留模型仓库、模型卡与适用的上游许可/NOTICE。见 [模型卡](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX) 与 [Gemma Apache 2.0 条款](https://ai.google.dev/gemma/docs/gemma_4_license)。再分发者需自行核对最新条款。

当前仍阻塞于统一 launcher/provider 接口：原生最终包、最终 Docker/Compose 启动、数据目录/key/log 的准确路径和 embedded 显式下载入口需要 2 号实现并落地后才能完成集成。Docker provider smoke 基于 PR #1 固定 head 65bfc9cf79d6e85e91d16940523e560e2fdfd29d；API 代码尚未合入 master/本分支。没有本机 Docker；Linux arm64、签名/公证和真实大模型推理均未验证。
