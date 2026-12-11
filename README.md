# 大肥鱼评论打分器（fish-detector）

> **部署入口**：跨平台原生包、Docker Compose、外部 embedding endpoint 与可选本地模型的快速开始见 [PACKAGING.md](PACKAGING.md)。原生包通过 GitHub Actions 构建并提供带 source SHA 的 CI artifact；当前没有正式 release 或公开 Docker 镜像。

源码打分器：输入 B 站评论 JSON（单条）或 JSONL（批量），输出：

```json
{"id": "322720128353", "p_fish": 0.000728}
```

**只输出概率，不做判鱼 / 折叠 / 放行建议。** 阈值和处置由调用方自己决定。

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
  - 玩梗真人：均值 0.2697，≥0.90 **1 条**
  - 比 LGB 高 1.87pp F1，但 @0.90 召回低；需要 scikit-learn（`--head svc`）

两份 bundle 都已随包发布，且与 lightgbm/sklearn 参考实现逐条对齐（树 max|Δ| < 1e-15）。

## 依赖

- Python 3.10+
- 默认（纯语义 LGB）：**`numpy`** 一个第三方包，其余全部 stdlib
- 可选（SVC 备份头）：`scikit-learn` + `joblib`
- 能访问 new-api（默认 `http://new-api:3000/v1`）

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
├── requirements.txt          # numpy；SVC 头可选装 scikit-learn/joblib
├── model/
│   ├── semantic_lgb.json     # 生产 bundle：树 JSON + 特征元数据 + 阈值元数据
│   └── semantic_svc.joblib   # 校准 SVC C=2 备份头
└── examples/
    ├── comment.json
    └── comments.jsonl
```

## 其它形态

- **HTTP 服务**：`server/`（`server_api.py` + Dockerfile + compose）。`POST /v1/score`
  单模型（无 `use_level` / `apply_veto`），`GET /health` 探活。见 `server/README.server.md`。
- **离线内嵌包**：`embedded/`（`fish_embedded`）。EmbeddingGemma-2 ONNX int8 本地推理 +
  纯 numpy 树，不依赖 new-api，协议与 server 一致。见 `embedded/README.md`。

## 验收（本机实测）

| 项目 | 结果 |
|---|---|
| 树 JSON vs lightgbm（2,697 真实向量 + 512 随机） | max\|Δ\| 3.9e-16，PASS（<1e-6） |
| scorer CLI 单条 | 0.005755（示例评论） |
| scorer CLI 批量 3 条 | 0.005755 / 0.997890 / 0.988720 |
| server `/v1/score` 100 条 vs 训练侧直算 | max\|Δ\| 4.98e-07，0 条 >0.01，PASS |
| embedded 200 条 vs new-api + lightgbm | max\|Δ\| 0.0320，**2 条 >0.02**（均 ref p>0.99 饱和尾部），决策 200/200 一致 |
| embedded 树对齐 | max\|Δ\| 4.3e-17，PASS |

## 说明

- `acc_level`、昵称语义、tone 语气词表均已从生产模型移除；历史融合模型归档在
  `ml/archive/fusion/`（不随包分发）。
- API key 只从 `FISH_EMB_KEY` 或 `~/.emb-api-key` 读取，**不在包内**。
- 本包不集成 blocker，也不集成 feiyu-labor。

## 致谢

- 八股词表：[dsh-yubagu](https://github.com/dsh-yubagu)（MIT）与梗 Wiki/贴吧社区整理稿；打分器实现来自本地 feiyu-labor 项目
- B 站接口参考 [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)
- 识别思路致敬 [dafeiyu-cleaner](https://github.com/liyupi/dafeiyu-cleaner)（MIT）
