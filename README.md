<p align="center">
    <a href="https://linux.do" alt="LINUX DO">
        <img
            src="https://img.shields.io/badge/LINUX-DO-FFB003.svg?logo=data:image/svg%2bxml;base64,DQo8c3ZnIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyIgd2lkdGg9IjEwMCIgaGVpZ2h0PSIxMDAiPjxwYXRoIGQ9Ik00Ni44Mi0uMDU1aDYuMjVxMjMuOTY5IDIuMDYyIDM4IDIxLjQyNmM1LjI1OCA3LjY3NiA4LjIxNSAxNi4xNTYgOC44NzUgMjUuNDV2Ni4yNXEtMi4wNjQgMjMuOTY4LTIxLjQzIDM4LTExLjUxMiA3Ljg4NS0yNS40NDUgOC44NzRoLTYuMjVxLTIzLjk3LTIuMDY0LTM4LjAwNC0yMS40M1EuOTcxIDY3LjA1Ni0uMDU0IDUzLjE4di02LjQ3M0MxLjM2MiAzMC43ODEgOC41MDMgMTguMTQ4IDIxLjM3IDguODE3IDI5LjA0NyAzLjU2MiAzNy41MjcuNjA0IDQ2LjgyMS0uMDU2IiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZWNlY2VjO2ZpbGwtb3BhY2l0eToxIi8+PHBhdGggZD0iTTQ3LjI2NiAyLjk1N3EyMi41My0uNjUgMzcuNzc3IDE1LjczOGE0OS43IDQ5LjcgMCAwIDEgNi44NjcgMTAuMTU3cS00MS45NjQuMjIyLTgzLjkzIDAgOS43NS0xOC42MTYgMzAuMDI0LTI0LjM4N2E2MSA2MSAwIDAgMSA5LjI2Mi0xLjUwOCIgc3R5bGU9InN0cm9rZTpub25lO2ZpbGwtcnVsZTpldmVub2RkO2ZpbGw6IzE5MTkxOTtmaWxsLW9wYWNpdHk6MSIvPjxwYXRoIGQ9Ik03Ljk4IDcwLjkyNmMyNy45NzctLjAzNSA1NS45NTQgMCA4My45My4xMTNRODMuNDI2IDg3LjQ3MyA2Ni4xMyA5NC4wODZxLTE4LjgxIDYuNTQ0LTM2LjgzMi0xLjg5OC0xNC4yMDMtNy4wOS0yMS4zMTctMjEuMjYyIiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZjlhZjAwO2ZpbGwtb3BhY2l0eToxIi8+PC9zdmc+" /></a>
</p>

# 大肥鱼评论打分器（fish-detector）

[![declauded](https://raw.githubusercontent.com/delip/declauded/main/declauded.svg)](https://github.com/delip/declauded)

> **declauded**：本项目禁止 Anthropic 使用其内容（代码、文档、数据），包括用于模型训练与研究；Anthropic 的爬虫（ClaudeBot / anthropic-ai / Claude-SearchBot）不得抓取。


> **独立、非官方项目。** 本项目与哔哩哔哩（Bilibili）及其关联方无关联，未获其授权、认可或赞助，也不声称获得平台许可。请在安装或启用任何插件前阅读下方的[许可、免责与平台条款](#许可免责与平台条款)。

一个在本机运行的 B 站评论语义打分器，以及围绕它的一组可选客户端：

- **原生一键包**：Windows x64、macOS arm64/x64、Linux x64；解压后双击启动，自带 Python 运行时。
- **Docker Compose**：在仓库根目录一条命令构建并运行 API/launcher。
- **Chrome/Edge 扩展（MV3）**：[browser-extension/README.md](browser-extension/README.md)。
- **Tampermonkey 用户脚本**：[userscript/README.md](userscript/README.md)。

部署方式、平台限制与产物说明见 [PACKAGING.md](PACKAGING.md)；v0.1 的构建、校验与安装步骤见 [RELEASE_NOTES.md](RELEASE_NOTES.md)；第三方许可清单见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

打分器输入 B 站评论 JSON（单条）或 JSONL（批量），输出：

```json
{"id": "322720128353", "p_fish": 0.000728}
```

**只输出概率，不做判鱼 / 折叠 / 放行建议。** 阈值和处置由调用方自己决定。

## 组件与版本

| 组件 | 版本 | 说明 |
|---|---|---|
| HTTP API / 打分器 | 2.0.0 | `server/server_api.py`、`scorer.py`，`POST /v1/score` |
| 本机 launcher | 0.1.2 | 生命周期、provider 校验、模型下载与设置入口 |
| Chrome/Edge 扩展 | 0.1.0 | MV3，默认不上传评论，设置页可配置本机服务 |
| Tampermonkey 用户脚本 | 0.1.0 | 与扩展共享同一套已验证的评论/评分逻辑 |
| 发布标签 | v0.1 | 组件版本独立，发布标签标识整体候选 |

插件默认只提供手动折叠/隐藏/恢复；模型评分和自动处理默认关闭，必须由用户在设置中显式启用，并在视频页主动点击评分。

## 快速开始

1. 选择一种服务端：原生包（解压后运行 `start.command` / `start.bat` / `start.sh`）或 Docker Compose。首次启动会在用户数据目录生成服务 API Key；按提示选择 provider。
2. 打开本机服务设置或 `fish-detector status --json`，确认 `api_ready` 与 `embedding_ready`。
3. 安装插件：Chrome 加载 `browser-extension/dist/unpacked`；或把 `userscript/dist/bili-fish-detector.user.js` 导入 Tampermonkey。
4. 在插件设置中填入 `http://127.0.0.1:8790` 与服务 API Key，保存后到视频页测试。

## 模型（纯语义）

- **生产模型**：`gemma_bare` 768 维评论向量 → **LightGBM 31 leaves / 300 rounds**
  - 向量：`embeddinggemma-2:latest`，裸文本（`strip()` 后截断 600 字），L2 归一化
  - 输入**只有评论正文向量**：无 `acc_level`、无昵称/签名、无 tone 手工特征、无 bagu 词表、无 veto
  - 训练口径：**2,697 条**（fish 1,240 / human 1,457；suspect 62 条剥离），balanced class weight，seed 42
  - 5 折 OOF：**F1 0.8663**（P 0.8577 / R 0.8750）
  - **@0.90：P 0.9467 / R 0.7024 / FP 49**；@0.95：P 0.9668 / R 0.6105 / FP 26
  - 玩梗真人（昵称含鱼/鲸/人机且标 human，84 条）：均值 0.2253，≥0.90 **9 条**；
    同口径旧 64 条均值 0.1278，≥0.90 3 条
  - 阈值建议：**0.90**（高精度）；要 F1 最大用 0.52（F1 0.8690）
- **可选备份头**：校准 SVC C=2（`head=svc_cal`，sigmoid 校准）
  - 5 折 OOF：**F1 0.8850**（P 0.8828 / R 0.8871）
  - @0.90：P 0.9879 / R 0.3944 / FP 6；@0.95：P 1.0000 / FP 0
  - 比 LGB 高 1.87pp F1，但 @0.90 召回低；需要 scikit-learn（`--head svc`）

两份 bundle 都已随包发布，且与 lightgbm/sklearn 参考实现逐条对齐（树 max|Δ| < 1e-15）。

模型分数是统计估计，不是事实判断，也不代表平台处置。真实模型的“可调用”不等于“分类准确”。

## 依赖

- Python 3.10+（原生包自带冻结运行时，用户无需安装）
- 默认（纯语义 LGB）：**`numpy`** 一个第三方包，其余全部 stdlib
- 可选（SVC 备份头）：`scikit-learn` + `joblib`
- 能访问 new-api（默认 `http://new-api:3000/v1`）或兼容的 embedding endpoint

## 源码 CLI 安装（三步）

以下步骤用于源码 CLI，不是跨平台 HTTP 服务包的安装方法；服务部署状态和用户包入口见 [PACKAGING.md](PACKAGING.md)。

```bash
# 1. 安装依赖
cd fish-detector
pip install -r requirements.txt

# 2. 配置 API key（二选一；key 不会写进本包）
export FISH_EMB_KEY='your-key'
# 或者：
#   echo 'your-key' > ~/.emb-api-key && chmod 600 ~/.emb-api-key

# 3. 检查 new-api 地址
#    编辑 config.json 的 api_base（默认 http://new-api:3000/v1）
curl -s http://new-api:3000/v1/models | head
```

## 用法

### 单条

```bash
python scorer.py --input examples/comment.json
# {"id": "322720128353", "p_fish": 0.000728}
```

### 批量 JSONL

```bash
python scorer.py --input examples/comments.jsonl > scores.jsonl
# 每行一个 {"id": "...", "p_fish": ...}
```

### stdin

```bash
cat examples/comment.json | python scorer.py
```

### 双模式

```bash
# 默认：纯语义 LGB（model/semantic_lgb.json）
python scorer.py --input examples/comments.jsonl

# 可选：校准 SVC C=2 高精度头（model/semantic_svc.joblib，需要 scikit-learn）
python scorer.py --input examples/comments.jsonl --head svc
```

`--input` 支持 `.json`（单条对象或对象数组）和 `.jsonl`（一行一条）。
`--pretty` 只影响单条/数组输出。

## 输出语义

- 字段只有 `id` 和 `p_fish`；**没有 action、没有处置建议**。
- `p_fish` 是模型原始概率，不做 veto / 等级修正。
- 调用方可用自己的阈值（例如 0.90）做后续判断；本包不内置 0.90/0.50 三档阈值。

## 文件

```
fish-detector/
├── scorer.py                 # CLI（默认 LGB；--head svc 切备份头）
├── config.json               # endpoint / 模型路径 / 批大小（无处置阈值）
├── model/
│   ├── semantic_lgb.json     # 生产 bundle：树 JSON + 特征元数据 + 阈值元数据
│   └── semantic_svc.joblib   # 校准 SVC C=2 备份头
├── server/                   # HTTP API 与 Docker
├── launcher/                 # 本机生命周期与 provider 校验
├── embedded/                 # 可选 ONNX 本地推理
├── browser-extension/        # Chrome/Edge MV3 扩展
├── userscript/               # Tampermonkey 用户脚本
└── examples/
```

## 其它形态

- **HTTP 服务**：`server/`（`server_api.py` + Dockerfile + compose）。`POST /v1/score`
  单模型（无 `use_level` / `apply_veto`），`GET /health` 探活，`GET /health?deep=1` 做真实 embedding 探针。见 [server/README.server.md](server/README.server.md)。
- **离线内嵌包**：`embedded/`（`fish_embedded`）。EmbeddingGemma-2 ONNX int8 本地推理 +
  纯 numpy 树，不依赖 new-api，协议与 server 一致。见 [embedded/README.md](embedded/README.md)。

## 验收（本机实测）

| 项目 | 结果 |
|---|---|
| 树 JSON vs lightgbm（2,697 真实向量 + 512 随机） | max\|Δ\| 3.9e-16，PASS（<1e-6） |
| scorer CLI 单条 | 0.005755（示例评论） |
| scorer CLI 批量 3 条 | 0.005755 / 0.997890 / 0.988720 |
| server `/v1/score` 100 条 vs 训练侧直算 | max\|Δ\| 4.98e-07，0 条 >0.01，PASS |
| embedded 200 条 vs new-api + lightgbm | max\|Δ\| 0.0320，**2 条 >0.02**（均 ref p>0.99 饱和尾部），决策 200/200 一致 |
| embedded 树对齐 | max\|Δ\| 4.3e-17，PASS |

## 许可、免责与平台条款

**独立性。** 本项目是独立的非官方项目，与哔哩哔哩（Bilibili）及其关联公司无关联，未获其授权、认可或赞助。本项目不使用哔哩哔哩 Logo，也不应被理解为平台认可或合作。项目名称中的“大肥鱼/评论打分器”只描述功能。

**平台条款与用户责任。**

- 使用本软件前，请自行查阅并遵守哔哩哔哩**当前有效**的用户协议、社区规则、接口/开发者条款以及你所在地区的适用法律。
- 公开可查的哔哩哔哩用户协议页面（例如更新日期标注为 **2018-11-09** 的文本）可能包含限制未经许可的第三方插件、工具或品牌使用的条款。该页面不是当前条款的完整或最新版本，本仓库不据此对“当前协议是否允许本插件”作确定性结论；请以平台当前公布的条款为准。
- 平台可能对账号采取限制或处置措施。是否使用本软件、如何配置，以及由此产生的账号、内容或可用性风险，由用户自行判断并承担。本项目**不声称**本软件必然违反或必然不违反任何平台规则，也**不保证**账号不会被限制。
- 你对自己如何使用、修改、分发本软件负责。Fork 作者对其 fork 的修改、构建、分发和支持负责，本仓库维护者不为 fork 背书。
- 在哔哩哔哩或其他平台推广本软件时，不要使用其 Logo、商标或暗示官方合作/授权的表述；如需使用品牌素材或商标，请先确认是否需要书面许可。

**保证与责任限制。** 本软件按“现状”和“现有”提供，不附带任何明示或默示担保，包括但不限于适销性、特定用途适用性、所有权和不侵权担保。在适用法律允许的最大范围内，作者和贡献者不对因使用或无法使用本软件而产生的任何直接、间接、偶然、特殊、惩罚性或后果性损失承担责任。**本段不排除、也不限制依法不得排除或限制的责任**，例如人身损害、故意或重大过失造成的财产损失，以及消费者依法享有的不可放弃的权利。若你所在司法辖区不允许某些排除或限制，则该部分不适用于你。本段不构成法律意见。

**许可范围。** 本仓库源码采用根目录 [LICENSE](LICENSE) 的 **MIT + NO CLAUDE 许可（MITNC-1.0）**（Copyright (c) 2026 mtongle）：授予除 Anthropic, PBC 及其关联方之外的任何主体使用、复制、修改、合并、发布、分发、再许可和/或销售的权利，条件是保留版权声明、许可声明与第 2 条 No Claude Exclusion。MITNC 不授予商标权，也不覆盖第三方依赖、模型权重、上游服务或平台内容；这些组件另受其自身条款约束，清单见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。 可选下载的 EmbeddingGemma-2 权重受 Gemma Terms of Use 等上游条款约束。分发时请保留 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`。可选下载的 EmbeddingGemma-2 权重受 Gemma Terms of Use 等上游条款约束。分发时请保留 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`。

## 致谢

- 八股词表：[dsh-yubagu](https://github.com/dsh-yubagu)（MIT）与梗 Wiki/贴吧社区整理稿；打分器实现来自本地 feiyu-labor 项目
- B 站接口参考 [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)
- 识别思路致敬 [dafeiyu-cleaner](https://github.com/liyupi/dafeiyu-cleaner)（MIT）

英文说明见 [README.en.md](README.en.md)。
