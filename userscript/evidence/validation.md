# 用户脚本验证记录（v0.1 候选）

验证日期：2026-12-11。测试使用合成评论文本与本地协议 mock；没有使用、保存或上传真实用户评论正文。

## 构建产物

`userscript/scripts/build.cjs` 把 `browser-extension/src/{shared,selectors,controller}.js` 与 `userscript/src/{gm-storage,client,settings-ui,main}.js` 串成单一 `.user.js`，并执行静态门禁：

- `@version` 与 package.json 一致（0.1.0）；
- `@match https://www.bilibili.com/video/*`、`@noframes`；
- `@grant` 仅 GM_getValue / GM_setValue / GM_registerMenuCommand / GM_xmlhttpRequest；
- `@connect` 仅 127.0.0.1 与 localhost；
- 禁止裸 `require()`、`eval()`、`new Function()`、页面 localStorage/sessionStorage 和外部 CDN 引用。

ZIP 内含 `LICENSE`、`THIRD_PARTY_NOTICES.md`、`README.md` 和 `.user.js`。

## 命令与结果

- 单元测试：`cd userscript && npm test`，**15/15 通过**。覆盖：
  - GM 存储默认值、保存/保留/清除密钥、revision 轮换、模拟重启持久化；
  - 非 loopback endpoint 在请求前拒绝；
  - 401/5xx 固定错误码、错误 body 不解析；
  - content-length 与实际文本超过 128 KiB 均拒绝、分块进度超限中止；
  - 超时、网络错误、显式取消可区分；
  - 设置面板保存、密钥不回显、页面文本不含密钥、页面无 localStorage；
  - 设置变更使在途评分失效并恢复旧自动操作；
  - 非法字段显示固定错误且不改变状态。
- 浏览器 harness：`npm run harness`，Playwright Chromium 160.0.8195.19（macOS 27.2.1 arm64）。构建产物在**隔离 world** 中运行，GM 兼容层通过 CDP binding 在 Node 侧发 HTTP，不经过页面 CORS/混合内容路径。验证面板、设置面板保存、主动评分、X-API-Key、两个合成评论的 0.930 映射、关闭分数显示后不显示也不重新请求、手动 hide/restore、页面 DOM 不含密钥。
- harness 明确不是官方 Tampermonkey 安装验证：它模拟 GM 存储与 GM_xmlhttpRequest，但为隔离 world 与进程内存储；未验证管理器版本差异、同步、卸载清理或官方扩展的沙箱实现。

## 边界

- 真实管理器安装、跨重启持久化与卸载清理仍需在 Tampermonkey/Violentmonkey 的独立浏览器配置中人工确认。
- mock 分数不代表模型准确率；真实本机服务是否可调用是另一项验证。
