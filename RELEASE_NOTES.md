# v0.1 发布说明与安装指南（候选）

状态：**release candidate**。本文描述的标签、附件和 Release 只在最终源码 SHA 通过完整 CI 与独立评审后创建；在此之前不发布、不打标签。组件版本见 [README.md](README.md)。

## 这个版本包含什么

- 原生一键包：Windows x64（zip）、macOS arm64（tar.gz）、macOS x64（tar.gz）、Linux x64（tar.gz）。解压后运行 `start.bat` / `start.command` / `start.sh`；`stop.*` 停止，`doctor.*` 诊断。自带 Python 运行时，用户不需要安装 Python、Node 或编译工具。
- Docker：仓库根目录的 `Dockerfile` + `docker-compose.yml`，非 root、CPU、持久化 `/data` 与 `/models` 卷。
- Chrome/Edge MV3 扩展：`bili-fish-browser-extension.zip`（解压后加载 `unpacked` 目录）。
- Tampermonkey 用户脚本：`bili-fish-detector.user.js`，另附 `bili-fish-userscript-0.1.0.zip`（含 README、LICENSE、第三方许可清单）。
- 顶层 `SHA256SUMS`、`release-manifest.json` 与源码归档。

所有附件由同一源码 SHA 构建；归档内的 `SOURCE_SHA`、`SOURCE_MANIFEST.md` 与 `SHA256SUMS` 可用于交叉核对。

## 安装：原生包

1. 下载与你系统匹配的归档与同名 `.sha256`，先校验：

       shasum -a 256 -c fish-detector-<sha>-macos-arm64.tar.gz.sha256
       # Windows: certutil -hashfile <zip> SHA256 后与 .sha256 比较
2. 解压（macOS/Linux 使用 `tar -xzf`，保留可执行权限；Windows 解压内层 zip）。
3. 启动：
   - macOS：双击 `start.command`（首次可能被 Gatekeeper 拦截）
   - Windows：双击 `start.bat`（可能出现 SmartScreen 提示）
   - Linux：`./start.sh`
4. 首次启动会在用户数据目录（macOS/Linux：`~/.fish-detector`，Windows：`%LOCALAPPDATA%\fish-detector`）生成服务 API Key，并按终端或设置窗口的提示选择 provider。
5. 检查：在包目录运行 `./fish-detector status --json`（Windows：`fish-detector.exe status --json`）。`api_ready` 与 `embedding_ready` 都为 true 才能稳定评分；浅层 `/health` 200 不代表 embedding 可用。
6. 停止：`stop.command` / `stop.bat` / `stop.sh`。

未签名/未公证：当前没有 Windows 代码签名或 Apple 公证凭据。系统可能显示“未知开发者/未验证发布者”。本项目不指导绕过系统安全设置；如组织策略禁止未签名软件，请不要安装。

## 安装：Docker Compose

需要 Docker Engine 与 Docker Compose。在源码根目录：

    FISH_SOURCE_SHA="$(git rev-parse HEAD)" docker compose up --build -d
    docker compose logs -f fish-detector
    docker compose down

使用宿主机 Ollama 时显式选择 provider：

    FISH_EMB_PROVIDER=ollama FISH_API_BASE=http://host.docker.internal:11434/v1 \
      FISH_EMB_MODEL=embeddinggemma-2:latest docker compose up --build

容器绑定 `0.0.0.0`；本机原生服务默认只绑定 `127.0.0.1:8790`。不要把服务 API Key 写入 Compose、镜像或日志。详细 provider 与密钥说明见 [PACKAGING.md](PACKAGING.md)。

## 安装：Chrome/Edge 扩展

1. 解压 `bili-fish-browser-extension.zip`，得到包含 `manifest.json` 的目录。
2. 打开 `chrome://extensions`（Edge：`edge://extensions`），启用“开发者模式”。
3. “加载已解压的扩展程序”，选择该目录。
4. 点击工具栏扩展图标打开设置：启用助手、允许主动评分、是否显示分数、自动处理方式与阈值、本机 API 基址、服务 API Key。
5. 打开 B 站视频页，右下角面板可手动折叠/隐藏/恢复；需要评分时点击“评分已加载评论”。

默认只提供手动操作；评分和自动处理默认关闭。仅支持 `https://www.bilibili.com/video/*`，只访问 `http://127.0.0.1` / `http://localhost`。

## 安装：Tampermonkey 用户脚本

1. 安装 Tampermonkey 或 Violentmonkey（需要 `GM_xmlhttpRequest` 支持）。
2. 新建脚本，粘贴 `bili-fish-detector.user.js` 全部内容并保存，或直接拖入管理器。
3. 视频页右下角面板 → “设置与隐私”，或管理器菜单 → “本地评论助手：设置与隐私”。
4. 设置项与扩展一致；密钥保存在管理器存储中，保存后输入框清空。

用户脚本的浏览器内验证使用隔离浏览器 + GM 兼容层（见 `userscript/scripts/browser-harness.cjs`），不等于在官方 Tampermonkey 扩展中的安装验证；正式使用前请在自己的浏览器配置中按上述步骤安装确认。

## 设置项（两个客户端一致）

| 设置 | 默认 | 说明 |
|---|---|---|
| 启用评论助手 | 开 | 总开关；关闭后恢复本工具做过的全部临时操作 |
| 允许主动请求本机模型评分 | 关 | 仍需在视频页点击评分 |
| 在页面显示模型估计分数 | 开 | 可单独关闭，不影响自动处理 |
| 允许按阈值自动处理 | 关 | 处理方式：不自动处理 / 折叠正文 / 临时隐藏 |
| 阈值 | 0.90 | 0–1，达到或超过才处理；建议 0.90 |
| API 基址 | `http://127.0.0.1:8790` | 只允许 loopback，可带端口 |
| 服务 API Key | 空 | 密码框；留空保留、输入替换、可勾选清除 |

保存设置会恢复旧操作并清除旧分数；新加载的评论需要再次主动点击评分。

## 验证资产

在下载目录执行：

    shasum -a 256 -c SHA256SUMS          # macOS
    sha256sum -c SHA256SUMS              # Linux
    python packaging/native/verify_archive.py <archive> --source-sha <sha>

原生包内另有 `SHA256SUMS`、`SOURCE_SHA`、`BASE_SOURCE_SHA`、`API_SOURCE_SHA`、`LAUNCHER_SOURCE_SHA`、`LAUNCHER_RUNTIME_SOURCE_SHA` 与 `THIRD_PARTY_LICENSES/`。插件 ZIP 内包含 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`。

## 已知限制

- 原生包未签名、未公证；安装提示属于预期行为。
- 没有自动安装 Ollama，也没有内置 GPU 执行；CPU 推理已验证，GPU 仅做检测，不等于 GPU 执行。
- 可选 embedded 模型默认不下载；首次选择后约 346 MB，逐文件 SHA-256 校验。模型权重受 Gemma Terms of Use 等上游条款约束。
- 分类准确率证据来自离线评测；插件只展示模型估计，不代表平台判定。
- `/health` 浅层探针只表示进程与分类器已加载；`/health?deep=1` 才验证 embedding。
- 插件依赖页面开放 Shadow DOM；结构变化、登录限制和未来改版可能导致部分评论被跳过。
- 从更早 launcher 启动且仍在运行的实例没有 `run/api-identity.json`；升级后首次 `status` 会报告 `running_identity_unknown`，请先执行 `stop` 再 `start` 以写入身份记录。

## 平台与许可

本软件是独立、非官方项目，与哔哩哔哩无关联、未获授权或赞助。使用前请查阅平台当前有效的协议与规则，并自行承担账号与可用性风险。详见 [README.md](README.md) 的“许可、免责与平台条款”和 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。仓库源码为 MIT（Copyright (c) 2026 mtongle）；分发时保留 `LICENSE` 与许可通知。
