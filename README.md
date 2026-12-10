# 大肥鱼评论打分器（fish-detector）

独立部署包：输入 B 站评论 JSON（单条）或 JSONL（批量），输出：

```json
{"id": "322720128353", "p_fish": 0.381234}
```

**只输出概率，不做判鱼 / 折叠 / 放行建议。** 阈值和处置由调用方自己决定。

## 模型

- **融合模型**：`std` 标准化 + LightGBM
  - 向量：`embeddinggemma-2:latest`，`gemma_bare` 约定（裸文本截断 600 字），768 维，L2 归一化
  - 手工特征：tone 38 维（text 26 + bagu_text 3 + context 9）+ **acc_level 1 维**
    （acc_level 从账号组单拎出来拼到 tone 侧，共 39 维；不含昵称/签名）
  - 训练口径：1,862 条（fish 544 / human 1318；suspect 42 条剥离，其中 4 条为 1210 灰区定稿）；
    总输入 **807 维 = 768 + 38 + 1**
  - 效果：F1 0.8183→0.8810（+6.27pp），7 条已知难例全部解（4 条 suspect/human 降到 0.50 以下，
    漏网鱼 p 0.381→0.999）；**代价是玩梗真人**：0.90 均值 0.1136→0.2347、≥0.90 4→15。
    b @0.95：P 0.9451 / R 0.7904 / F1 0.8609 / meme≥0.95 12 条，7 条难例仍全解。
    建议按 **0.95** 使用；若对玩梗真人零容忍，用 806 版（`ml/model.fusion.joblib`，不随包分发）。
- **acc_level 说明**：从输入行 `level` 读取（0–6），缺失按 0 处理。它是 807 模型的关键特征
  （LGB gain 占比 45.4%），本质是「Lv2 鱼号 vs Lv5/6 真人」的账号身份 shortcut；
  换高等级鱼号或低等级真人可能失效。
- **可选账号 veto**：`model/veto_rules.json` 的 R9 规则
  - 触发条件：`p >= 0.90` 且 `acc_level >= 5` 且昵称长度 `>= 9` 且昵称无鱼词
  - 触发后 `p_fish = p * 0.2`（0.90→0.18，0.99→0.198）
  - 在 807 模型上，7 条已知难例的 p 已低于 0.90，R9 不触发；规则保留作为
    高等级长昵称样本的额外保守 guard。806 模型上的效果是 FP 17→14、真鱼误伤 0。

## 依赖

- Python 3.10+
- `numpy`、`joblib`、`lightgbm`
- 能访问 new-api（默认 `http://new-api:3000/v1`）

## 安装（三步）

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
# {"id": "322720128353", "p_fish": 0.381234}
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

`--input` 支持 `.json`（单条对象或对象数组）和 `.jsonl`（一行一条）。
`--pretty` 只影响单条/数组输出。

## 输出语义

- 字段只有 `id` 和 `p_fish`；**没有 action、没有处置建议**。
- `p_fish` 是经过 veto 规则修正后的最终概率。
- 调用方可用自己的阈值（例如 0.90）做后续判断；本包不内置 0.90/0.50 三档阈值。
- 批量输入按行输出；JSON 数组输入输出 JSON 数组。

## 文件

```
fish-detector/
├── scorer.py              # CLI
├── config.json            # endpoint / 模型路径 / 批大小（无处置阈值）
├── requirements.txt
├── model/
│   ├── fusion.joblib      # fusion std+LGB（deploy 格式，numpy scaler）
│   └── veto_rules.json    # 账号 veto 规则（R9 启用，R1 保留但关闭）
├── tone_features.py       # 38 维 tone 特征提取（冻结副本）
├── vendor/
│   ├── bagu.py            # 八股文本打分器（冻结副本）
│   └── wordlist.json
└── examples/
    ├── comment.json
    └── comments.jsonl
```

## 其它形态

- **HTTP 服务**：`server/`（`server_api.py` + Dockerfile + compose）。`POST /v1/score`
  支持 `use_level` 在 806 / 807 之间切换，`GET /health` 探活。见 `server/README.server.md`。
- **离线内嵌包**：`embedded/`（`fish_embedded`）。EmbeddingGemma-2 ONNX int8 本地推理 +
  纯 numpy LightGBM，不依赖 new-api，协议与 server 一致。见 `embedded/README.md`，
  验收报告在 `ml/report.embedded.md`。

## 说明

- `vendor/bagu.py` + `vendor/wordlist.json` 是八股文本打分器的**冻结副本**，只用于
  计算 3 个 `bagu_text` 特征；不调用、不修改外部 feiyu-labor 工具。
- `tone_features.py` 是实验特征提取器的冻结副本，不依赖 `ml/` 目录。
- API key 只从 `FISH_EMB_KEY` 或 `~/.emb-api-key` 读取，**不在包内**。
- 本包不集成 blocker，也不集成 feiyu-labor。

## 致谢

- 八股词表：[dsh-yubagu](https://github.com/dsh-yubagu)（MIT）与梗 Wiki/贴吧社区整理稿；打分器实现来自本地 feiyu-labor 项目
- B 站接口参考 [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)
- 识别思路致敬 [dafeiyu-cleaner](https://github.com/liyupi/dafeiyu-cleaner)（MIT）
