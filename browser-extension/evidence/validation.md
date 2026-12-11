# 验证记录

验证日期：2026-12-11。测试输出可能使用合成评论文本；没有使用或保存真实用户评论正文。

代码从冻结基线 3b99c1b5046663fc446b238fe7a69b8073d8c6db 开始。只读检查 API 草案提交 9c9d5697feb72cf91596628dd15b15e0988c8957 与现有服务文档，使用 POST /v1/score、X-API-Key、comments[] 和 results[].id/p_fish 协议；未修改服务端或依赖未合并 API 代码。

## 命令与结果

- 语法：for f in browser-extension/src/*.js browser-extension/scripts/*.cjs browser-extension/test/*.cjs; do node --check "$f" || exit 1; done。所有 JavaScript 语法检查通过。
- Manifest：python3 -m json.tool browser-extension/src/manifest.json。MV3 manifest JSON 通过。
- 单元与 DOM 测试：cd browser-extension && npm test（严格 unhandled rejection 模式）。28/28 通过。覆盖默认关闭评分/自动处理、loopback URL 规整与拒绝绕过、sender/message 验证、按 ID 乱序映射、32 条批次拆分、延迟首批期间移除评论后丢弃过期后续批次、API 非法结果、无 Content-Length 的分块响应超过 128 KiB 后取消读取器、真实 ReadableStream 在 oversized Content-Length 下被取消并关闭、实际本机 HTTP Fetch 流在 oversized Content-Length 下提前关闭、HTTP 500 大响应和无结束响应提前关闭、4xx/5xx/redirect 取消失败不掩盖固定错误、成功读取/Fetch 拒绝/超时释放 active slot 和 timer、Key 不泄漏、open Shadow DOM 解析、MutationObserver 重复同步和异步插入、手动隐藏/恢复、score-only、阈值自动操作、配置变化/停用撤销操作、固定 API 错误提示、400/401/413/429/502/500、超时、断网、取消与设置写入。
- 构建：cd browser-extension && npm run build。构建已解压扩展和 ZIP；构建脚本重新解析 manifest，拒绝额外权限/host/matches，校验 ZIP 完整性及 manifest。
- 实际扩展 smoke：cd browser-extension && npm run smoke。Playwright 用独立临时 profile 在 Google Chrome for Testing 160.0.8195.19（macOS 27.2 arm64）加载 MV3 unpacked 扩展并通过。验证实际 service worker/options 页面、默认 AI/自动处理开关关闭、合成主评和回复发现、手动 hide/restore/collapse、一键恢复、仅用户点击后评分、按 ID 映射与阈值 hide、改设置后旧操作恢复以及 Key 不出现在页面。测试结束关闭浏览器并删除临时 profile。目标兼容 Chrome/Edge 120+；Edge、Chrome 120 和其他平台未验证。
- Chromium smoke 的本机 API 是仅用于协议测试的 Node HTTP mock，明确没有运行模型。响应未添加 Access-Control-Allow-Origin，MV3 service worker 仍以声明的 loopback host permission 成功读取响应；这只确认当前 Chromium 的扩展跨源请求路径。

## Bilibili 实页观察

使用 Orca embedded browser 检查 https://www.bilibili.com/video/BV1GJ411x7h7/，页面可访问并显示 Rick Astley 官方 MV 标题。bili-comments 存在开放 Shadow DOM。扫描观察到 bili-comment-thread-renderer、bili-comment-renderer、bili-comment-replies-renderer、bili-comment-reply-renderer 和 bili-rich-text；主评论层的 #body 直接包含 #main，#main 下包含 #header、#content、#footer，正文位于 #content > bili-rich-text 的开放 Shadow DOM #contents。回复层的 #body 包含 #main 与 #footer，#main 下有 bili-comment-user-info 和 bili-rich-text，正文同样位于开放 Shadow DOM #contents。

页面当次检查可见 2 条主评论；之前同一页面还暴露过 4 个回复 renderer，之后重查时回复 renderer 数为 0。未登录页面只暴露有限主评论/回复，无法据此证明评论翻页、所有回复、账号登录状态或无限滚动覆盖。没有尝试登录、绕过访问限制，也没有宣称合成 Chromium smoke 是 Bilibili 实页功能验证。

## 浏览器范围

MV3 unpacked load/UI smoke：Google Chrome for Testing 160.0.8195.19，macOS 27.2 arm64，隔离临时 profile，通过。Orca embedded browser：上述 Bilibili 实页 selector 检查，可访问。未验证 Edge、Chrome 稳定发行版、Windows 或 Linux。未连接真实本机模型服务；mock 分数不代表模型准确率。
