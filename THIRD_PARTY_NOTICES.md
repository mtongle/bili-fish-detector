# 第三方组件、模型与许可说明 / Third-Party Notices

本文件是 v0.1 候选发布的许可与来源清单。它不修改仓库根目录的 [LICENSE](LICENSE)（MIT，Copyright (c) 2026 mtongle），也不重新许可任何第三方组件。

This file inventories licenses and provenance for the v0.1 candidate. It does not modify the root [LICENSE](LICENSE) (MIT, Copyright (c) 2026 mtongle) and does not relicense any third-party component.

## 1. 本项目自身代码 / Project code

- 仓库内由本项目编写的源码（`scorer.py`、`server/`、`launcher/`、`embedded/`、`browser-extension/`、`userscript/`、构建脚本与文档）采用根目录 MIT 许可。
- MIT 允许使用、复制、修改、合并、发布、分发、再许可和/或销售本软件，条件是保留版权声明与许可声明。它不授予商标权，也不涵盖第三方依赖、模型权重或上游服务条款。
- 分发时不得移除或替换根目录 `LICENSE`。Chrome 扩展 ZIP、用户脚本 ZIP 与原生包均随附该文件。

## 2. 随原生包分发的运行时 / Runtime redistributed in native archives

| 组件 / Component | 版本 / Version | 许可 / License | 分发位置 / Where | 通知处理 / Notice handling |
|---|---|---|---|---|
| Python | 3.12 | PSF-2.0 | 原生包冻结解释器 / frozen interpreter | `THIRD_PARTY_LICENSES/PSF-2.0.txt`（仓库镜像；Python 安装未附带可复制文本） |
| NumPy | 2.5.5 | BSD-3-Clause | 原生包 / native archives | 从 wheel 的 `dist-info/licenses` 收集完整文本 |
| ONNX Runtime | 1.23.2 | MIT | 原生包 / native archives | wheel 未附许可文件；使用仓库镜像 `ONNXRuntime-MIT.txt`（Copyright (c) Microsoft Corporation） |
| HuggingFace tokenizers | 0.23.3 | Apache-2.0 | 原生包 / native archives | wheel 未附许可文件；使用仓库镜像 `Apache-2.0.txt` |
| certifi + CA bundle | 2026.11.20 | MPL-2.0 | 原生包 / native archives | 从 wheel 收集 `certifi/LICENSE` |
| PyInstaller bootloader | 6.22.3 | GPL-2.0-or-later WITH Bootloader-exception | 冻结可执行文件 / frozen executables | 从 wheel 收集 `pyinstaller/COPYING.txt`；bootloader 例外允许分发由其构建的可执行文件 |
| Tcl/Tk (tkinter) | 8.6 | Tcl/Tk BSD-style | 原生包在收集 tkinter 时 / when bundled | 仓库镜像 `Tcl-Tk.txt`；仅首次运行 GUI 需要 |
| Python 标准库 | 3.12 | PSF-2.0 | 原生包 / native archives | 与 Python 文本相同 |

构建产物在 `THIRD_PARTY_LICENSES/` 下同时包含上述文本与各 wheel 自带的许可/通知文件；该目录与 `LICENSE`、本文件一起被 `SHA256SUMS` 覆盖。构建脚本 `packaging/native/build.py` 的 `collect_third_party_licenses()` 负责收集；若 wheel 缺少文本，则由 `licenses/` 的固定镜像补齐。

Native archives ship the texts above under `THIRD_PARTY_LICENSES/` together with any license/notice files provided by the wheels; `SHA256SUMS` covers them.

## 3. 仅用于构建与测试、不随发布分发 / Build and test only, not distributed

| 组件 / Component | 版本 / Version | 许可 / License | 用途 / Use |
|---|---|---|---|
| Node.js | 26.x | MIT | 运行插件测试与构建 |
| jsdom | 31.2.0 | MIT | 扩展/用户脚本单元测试 |
| Playwright | 1.66.0 | Apache-2.0 | 隔离浏览器 smoke 与测试 |
| npm 传递依赖 | lockfile 固定 | 各自许可 | 仅开发环境；不进入 ZIP、原生包或用户脚本 |

扩展和用户脚本的运行时代码全部在本仓库内，不加载 CDN、远程脚本或未固定版本的第三方 JavaScript。

## 4. 模型、tokenizer 与数据 / Models, tokenizer and data

- `model/semantic_lgb.json`、`embedded/fish_embedded/assets/semantic_lgb.json` 与 `model/semantic_svc.joblib` 是本项目训练/导出的软件产物，随仓库按 MIT 分发。MIT 只覆盖这些文件作为软件作品的许可，**不构成对训练数据来源、评论内容权利或平台条款的授权**；再分发者应自行评估数据与平台相关权利。
- 可选本地 ONNX 模型（`model_quantized.onnx`、`model_quantized.onnx_data`、`tokenizer.json`）**不在默认原生包内**，只在用户显式选择 embedded provider 并同意后从固定上游下载，逐文件校验 SHA-256。它们受上游条款约束，包括 **Gemma Terms of Use**（Google）及 onnx-community 导出页面的适用条款。SHA-256 只证明文件未被篡改，不授予使用或再分发许可。
- 评论内容在用户浏览器中读取，除非用户主动点击评分并配置本机服务，否则不会离开页面；本项目不收集、不转售、不再分发评论数据。
- Bilibili 页面与接口由其权利人控制；本项目不重新分发其内容或接口数据。

## 5. 名称与商标 / Names and trademarks

“哔哩哔哩”“Bilibili”及其标识归其权利人所有。本项目仅在描述兼容目标时使用这些名称，不使用其 Logo，不表示关联、授权、认可或赞助。Chrome、Chromium、Tampermonkey、Violentmonkey 等名称同样仅用于描述兼容环境。若在推广材料中使用平台商标、品牌或暗示合作，应先确认是否需要书面许可。

## 6. 已知边界与缺口 / Known boundaries and gaps

1. ONNX Runtime 与 tokenizers 的 wheel 不含许可文件；若不使用仓库 `licenses/` 镜像，归档将缺少 Apache-2.0 与 MIT 文本。构建已强制补齐，但这是需要持续核对的上游打包差异。
2. Python 与 Tcl/Tk 的许可文本不在 pip 环境中；仓库镜像来自 CPython 3.12.16 与 Tcl 8.6 官方源码树。
3. 未发布预构建 Docker 镜像；交付的是 Dockerfile 与 Compose 源。基础镜像与 Debian 包许可由上游镜像提供，构建者再分发镜像时应自行附加上游通知。
4. 未生成正式 SBOM；`SHA256SUMS`、source pins 与 `SOURCE_MANIFEST.md` 只提供完整性与可追溯性，不提供许可元数据。
5. 训练数据的权利状态未在本仓库内审计；MIT 不能替代该审计。
6. 本文件是工程清单，不是法律意见。

## 7. 验证方式 / How to verify

    cd THIRD_PARTY_LICENSES && ls
    sha256sum -c ../SHA256SUMS        # Linux
    shasum -a 256 -c ../SHA256SUMS    # macOS
    unzip -l bili-fish-userscript-0.1.0.zip
    unzip -l bili-fish-browser-extension.zip

发布前应确认每个归档同时包含 `LICENSE`、`THIRD_PARTY_NOTICES.md` 与（原生包）`THIRD_PARTY_LICENSES/`。
