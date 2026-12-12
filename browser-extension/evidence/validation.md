# 验证记录（v0.1 候选）

验证日期：2026-12-11。测试使用合成评论文本与本地协议 mock；没有使用、保存或上传真实用户评论正文。

## 源码与改动

- 扩展来自已独立评审的 PR #3 分支 `d69e356c39e4eb36213cb6c691c8d6160fc0d648`，集成进统一树后新增：
  - 独立的“在页面显示模型估计分数”开关（`showScores`），与自动处理解耦；
  - 设置页“填入默认设置”操作；
  - `LICENSE` 与 `THIRD_PARTY_NOTICES.md` 随 unpacked 目录和 ZIP 分发。
- 与用户脚本共享 `shared.js`、`selectors.js`、`controller.js`；用户脚本只新增 GM 存储、GM 网络与设置面板层。

## 命令与结果

- 语法：`node --check` 覆盖全部 `src/*.js`、`scripts/*.cjs`、`test/*.cjs`，通过。
- 单元与 DOM 测试：`cd browser-extension && npm test`，**29/29 通过**。新增覆盖：默认 `showScores=true`、`showScores` 必须为布尔、关闭分数显示时自动处理仍生效、重新开启后旧自动操作被恢复。
- 构建：`npm run build` 重新解析 manifest，拒绝额外权限/host/matches，校验 ZIP 完整性，并核对 unpacked 内含 `manifest.json`、`LICENSE`、`THIRD_PARTY_NOTICES.md`。
- 隔离 Chromium smoke：`npm run smoke`，Google Chrome for Testing **160.0.8195.19**，macOS 27.2.1 arm64，独立临时 profile，通过。验证默认开关、设置保存/回填、分数关闭时不显示但自动隐藏仍生效、重新启用后恢复并重新评分、手动 hide/restore/collapse、Key 不出现在页面；测试结束关闭浏览器并删除临时 profile。
- 协议 mock：Node HTTP `/v1/score`，只验证请求/响应协议、鉴权头、批次与 ID 映射，不运行模型。分数是固定 0.99/0.93 的合成值，不代表分类准确率。

## 浏览器范围

- MV3 unpacked load/UI smoke：Chrome for Testing 160.0.8195.19（macOS arm64），通过。
- 未验证 Chrome 稳定发行版、Edge、Windows、Linux 或真实登录态；这些由最终 CI/实机另行记录。
- 页面结构选择器来自对公开视频页开放 Shadow DOM 的观察；未登录页面可见评论有限，不证明分页、全部回复或未来页面版本。
