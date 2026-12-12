# 大肥鱼评论助手（Tampermonkey 用户脚本）

在 B 站视频页为已加载的评论添加紧凑的折叠、隐藏、恢复和单条评分按钮；模型评分默认关闭。打开管理器菜单中的「本地评论助手：设置与隐私」可启用「自动评分并折叠高分评论」，让新加载的评论自动发送到你配置的本机服务。

本脚本是独立的非官方项目，与哔哩哔哩无关联、未获其授权或赞助。完整免责声明与许可说明见仓库根目录 [README](../README.md)、[README.en.md](../README.en.md) 和 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。

## 安装

1. 安装支持 `GM_xmlhttpRequest` 的用户脚本管理器：Tampermonkey（Chrome/Edge/Safari/Firefox）或 Violentmonkey。脚本依赖管理器的沙箱存储与跨域请求能力，不能直接当普通网页脚本运行。
2. 在本仓库执行 `npm ci && npm run build`，得到 `userscript/dist/bili-fish-detector.user.js`；或使用 Release 附件中的同名文件。
3. 在管理器中新建脚本，粘贴 `bili-fish-detector.user.js` 的完整内容并保存；也可以把文件拖入管理器。脚本元数据已固定 `@match https://www.bilibili.com/video/*`，不会在其他站点运行。
4. 打开任意 B 站视频页，评论旁会出现紧凑按钮；不再显示常驻浮动面板。点击用户脚本管理器菜单中的「本地评论助手：设置与隐私」打开设置。

## 设置

- 启用评论助手：总开关；关闭后恢复本脚本做过的全部临时操作。
- 自动评分并折叠高分评论：默认关闭；开启后新加载的评论会自动发送到本机服务，分数达到阈值时折叠正文。每条评论只请求一次，批次之间有限速；服务报错时停止本轮自动请求。
- 在页面显示模型估计分数：可单独关闭；关闭后自动折叠仍可按阈值工作。
- 阈值：0–1，达到或超过才折叠；建议 0.90（高精度）。
- API 基址：只允许 `http://127.0.0.1` 或 `http://localhost`，可带端口。默认 `http://127.0.0.1:8790`。
- 服务 API Key：填写本机服务的 `FISH_API_KEY`（不是上游嵌入服务密钥）。密码框不回显；留空保留，输入新值替换，勾选清除。保存后输入框立即清空。

用户脚本管理器的存储按脚本隔离，不使用网页 `localStorage`。密钥只写入管理器存储，并只用于向上面配置的本机服务发送 `X-API-Key` 请求头；不会进入页面文本、页面消息、日志或导出。设置面板运行在页面内，输入密钥时请确认当前页面可信。

## 使用

- 「折叠」「隐藏」「恢复」只改本脚本自己插入的样式，不删除、举报或改写评论数据。
- 「评分」只发送该条评论正文（前 600 字与临时编号）；自动评分开启时由脚本按批发送新评论，每批最多 32 条。
- 关闭自动评分会停止新的自动请求，并恢复脚本之前自动做出的折叠和评分标记；手动操作不受影响。
- 修改任何设置、关闭助手或切换视频，会恢复旧操作并清除旧评分。
- 评分是模型估计，不是事实判断，也不代表平台处置；可能出错。

## 本机服务

默认连接本机 fish-detector 服务的 `POST /v1/score`。启动方式见根目录 [PACKAGING.md](../PACKAGING.md) 或 [RELEASE_NOTES](../RELEASE_NOTES.md)。服务未启动、鉴权失败、超时或协议不符时，页面显示固定诊断信息并保留评论，不会自动重试，也不会回退到其他地址。

本机服务可能按其自身配置调用上游嵌入服务；启用评分前请确认该服务的数据处理方式。

## 权限与边界

- `@grant GM_getValue / GM_setValue`：保存设置与服务密钥。
- `@grant GM_xmlhttpRequest` + `@connect 127.0.0.1 / localhost`：只向本机服务发送评分请求。不支持公网 endpoint，避免密钥被发送到不受信任的来源。
- `@grant GM_registerMenuCommand`：提供设置入口。
- `@match https://www.bilibili.com/video/*` + `@noframes`：只在视频页顶层运行。

不请求 Cookies、账号信息、浏览历史或标签页权限，不含遥测、广告、登录、付费或自动举报功能。评论结构、登录限制、分页和未来页面变化可能导致部分评论被跳过。

## 构建与验证

    npm ci
    npm test          # Node 单元测试：存储、协议、错误映射、设置界面
    npm run build     # 生成 dist/bili-fish-detector.user.js 与 ZIP
    npm run harness   # Playwright 隔离浏览器 + GM 兼容层；非真实管理器

`npm run harness` 用隔离的浏览器配置与 GM API 兼容层加载构建产物，验证真实脚本在真实浏览器 DOM 中的行为；它不代表在 Tampermonkey 官方扩展中的安装验证。若需要管理器级验证，请在独立的浏览器配置中安装 Tampermonkey 后按上面的安装步骤测试。
