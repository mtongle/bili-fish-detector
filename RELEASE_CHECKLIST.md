# v0.1 发布检查表

本检查表用于在**固定源码 SHA** 上完成候选、评审和发布。当前阶段只到第 6 步；合并、打标签和发布 Release 需要协调者/所有者明确授权，且独立评审通过。

## 0. 冻结候选

- [ ] 所有改动已提交，`git status` 干净；记录完整 40 位 SHA（下称 `$SHA`）。
- [ ] 候选分支指向 PR #4（`mtongle/fish-unified`），PR 保持 draft。
- [ ] 根 `LICENSE` 未改动：MIT，Copyright (c) 2026 mtongle，blob `886cb6c1e3e1318e5cb30090137c554c3a95604d`。
- [ ] `README.md`、`README.en.md`、`THIRD_PARTY_NOTICES.md`、`RELEASE_NOTES.md` 已包含在候选 SHA。
- [ ] 组件版本一致：扩展 `0.1.0`、用户脚本 `0.1.0`、launcher `0.1.2`、API `2.0.0`；发布标签 `v0.1`。

## 1. 本地验证（固定 SHA）

    python3.12 -m venv .venv
    .venv/bin/python -m pip install -r packaging/requirements-source.txt
    PYTHONPATH=launcher .venv/bin/python -m unittest discover -s server/tests -v
    PYTHONPATH=launcher .venv/bin/python -m unittest discover -s launcher/tests -v
    PYTHONPATH=packaging/native .venv/bin/python -m unittest discover -s packaging/native/tests -v
    .venv/bin/python packaging/source_smoke.py

    cd browser-extension && npm ci && npm test && npm run build && npm run smoke
    cd ../userscript && npm ci && npm test && npm run build && npm run harness

- [ ] Python 套件全部通过（server 30、launcher 52、archive verifier）。
- [ ] 扩展 29 个 Node 测试 + 隔离 Chromium smoke 通过（含设置显示开关）。
- [ ] 用户脚本 15 个 Node 测试 + 隔离浏览器 GM 兼容层 harness 通过。
- [ ] 记录实际浏览器/版本与“mock only”边界；不得把 mock 写成真实模型证据。

## 2. 原生包（本机可执行部分）

    .venv/bin/python -m pip install -r packaging/requirements-native.txt
    .venv/bin/python packaging/native/build.py
    .venv/bin/python packaging/native/smoke.py dist/fish-detector-$SHA-<os>-<arch>
    .venv/bin/python packaging/native/verify_archive.py dist/fish-detector-$SHA-<os>-<arch>.tar.gz --source-sha $SHA

- [ ] 本机架构包完整跑通 start/status/score/stop（合成 embedding endpoint）。
- [ ] 包内包含 `LICENSE`、`THIRD_PARTY_NOTICES.md`、`THIRD_PARTY_LICENSES/` 与全部 source pins。
- [ ] `SHA256SUMS` 覆盖所有 regular file 与文件链接。

## 3. 完整 CI（固定 SHA）

- [ ] Packaging workflow 在该 SHA 上七类 job 全绿：source contract、四个原生平台、Docker API/launcher、Windows checksum cross-check。
- [ ] Web clients job 全绿：扩展/用户脚本测试、构建、smoke/harness。
- [ ] 记录 run id、job 结论和 artifact id。

## 4. 下载并独立核对产物

    # 用 gh 或网页下载该 run 的全部 artifact 到 /tmp/v01-artifacts
    python packaging/release/assemble.py \
      --source-sha $SHA \
      --native-dir /tmp/v01-artifacts \
      --extension-zip browser-extension/dist/bili-fish-browser-extension.zip \
      --userscript userscript/dist/bili-fish-detector.user.js \
      --userscript-zip userscript/dist/bili-fish-userscript-0.1.0.zip \
      --source-archive /tmp/fish-detector-$SHA-source.tar.gz \
      --out /tmp/v01-release

- [ ] 四个平台归档都存在，且 `verify_archive.py --source-sha $SHA` 全部通过。
- [ ] 每个归档的 `SOURCE_SHA` 等于 `$SHA`。
- [ ] 扩展 ZIP 含 `manifest.json`、`LICENSE`、`THIRD_PARTY_NOTICES.md`；用户脚本含固定 `@version/@match/@connect`。
- [ ] 顶层 `SHA256SUMS` 与 `release-manifest.json` 生成；`sha256sum -c` 通过。

## 5. 最终验证（打包产物）

- [ ] 下载的 macOS arm64 包在本机解压、启动、状态、合成评分、停止。
- [ ] 下载的扩展 ZIP 用隔离 profile 加载，设置保存/重载/恢复行为通过。
- [ ] 下载的用户脚本用 harness 或真实管理器验证。
- [ ] 若平台允许，Windows/Linux 包由 CI 或对应实机做等价 smoke。

## 6. 独立评审

- [ ] 将固定 SHA、CI run、artifact 哈希、报告和已知边界交给独立 MiniMax Code 评审。
- [ ] 评审确认：无 P1/P2 阻塞项；README/许可/第三方通知与实际归档一致。
- [ ] 记录评审结论；不通过则修复并重新冻结 SHA，不得沿用旧证据。

## 7. 授权后发布（当前未授权）

- [ ] 所有者/协调者明确批准合并、打标签和发布。
- [ ] 合并到 `master`（仅必要 PR），确认合并后的树与评审过的候选 SHA 等价。
- [ ] 创建并推送标签 `v0.1`（附注标签，指向评审过的 SHA）。
- [ ] 触发 `Release v0.1` workflow（或等价手工流程），生成：
  - 四个原生归档 + `.sha256`
  - Chrome 扩展 ZIP
  - Tampermonkey `.user.js` + ZIP
  - 源码归档（`git archive`）
  - 顶层 `SHA256SUMS` + `release-manifest.json`
- [ ] Release 附件全部来自该次构建，不使用过期 CI 链接。
- [ ] 发布后重新下载附件并核对 `SHA256SUMS` 与 `release-manifest.json`。
- [ ] 记录发布 URL、tag object SHA、commit SHA 和附件哈希。

## 8. 回滚

- [ ] 保留上一候选的 SHA 与产物哈希。
- [ ] 若发布后发现阻断问题：撤销/删除 Release 与标签需所有者授权；将 PR 恢复为 draft 并记录原因。
- [ ] 不强制推送覆盖他人提交；不在未授权时改写已发布标签。

## 9. 插件可选排除

若不发布 Bilibili 插件：

- [ ] 用 `--without-plugins` 重新生成发布清单，只包含原生包、Docker/源码入口。
- [ ] 保留 `browser-extension/` 与 `userscript/` 源码在仓库中，不删除、不改许可。
- [ ] 在 Release 说明中明确本次未分发插件，避免用户误用旧版或第三方转载。
