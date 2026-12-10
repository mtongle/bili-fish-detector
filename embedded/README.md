# fish-embedded · 离线内嵌包（纯语义）

大肥鱼评论识别的**本地推理**版本：EmbeddingGemma-2 用 ONNX int8 在本机跑，
LightGBM 用纯 numpy 树遍历（**运行时不依赖 lightgbm**），输出协议与
`server /v1/score` 完全一致。

- 单模型：纯语义 LGB（`gemma_bare` 768 维向量 → 31 leaves / 300 trees）
- 无 tone / `acc_level` / 昵称 / bagu / veto；输入只需要评论文本
- 无网络、无远端 API；首次使用下载一次模型并做 sha256 校验，之后完全离线
- wheel ≈ **0.7 MB**（树 JSON），模型 ≈ **346 MB**（另存）

## 安装

```bash
cd embedded
pip install -e .            # 开发态
# 或构建 wheel 后安装：pip wheel . --no-deps -w dist && pip install dist/fish_embedded-0.2.0-py3-none-any.whl
```

运行依赖：`numpy>=1.24`、`onnxruntime>=1.20`、`tokenizers>=0.20`（Python ≥ 3.10）。
`lightgbm/joblib/scikit-learn` 只在验收脚本里用（`pip install -e ".[verify]"`）。

## 快速开始

```python
from fish_embedded import Scorer

s = Scorer()                      # 默认 int8；首次会下载模型到 ~/.cache/fish-embedded
s.warmup()                        # 可选：提前加载 ONNX（约 1.4s）

out = s.score([{"id": "1", "text": "这个视频真好看，学到了很多"}])
# {"results": [{"id": "1", "p_fish": 0.023738, "model": "semantic_lgb"}], "warnings": []}

s.score_text("单条文本")           # -> 0.023738
```

请求字段与 server 一致：`id/text/uname/sign/level/verify/vip/isReply/like/ctime/
video_title/parent_text/parent_uname/hint`；模型只读 `text`，其余字段忽略。

## 模型文件

| 变体 | 文件 | 体积（含 tokenizer） | 说明 |
|---|---|---|---|
| `int8`（默认） | `model_quantized.onnx(.data)` | **346 MB** | 与 API 嵌入余弦 0.9998，200 条 p 最大差 0.0041，验收通过 |
| `q4` | `model_q4.onnx(.data)` | 207 MB | 更小，但余弦 0.986，p_fish 偏差不满足 0.02 验收，仅作备选 |

```bash
# 首次联网：自动下载到 ~/.cache/fish-embedded/models/embeddinggemma-2/
python -m fish_embedded.fetch --variant int8

# 离线部署：在能联网的机器上预拉，整个目录拷到目标机
python -m fish_embedded.fetch --dir /opt/models/embeddinggemma-2-int8
export FISH_EMBEDDED_MODEL_DIR=/opt/models/embeddinggemma-2-int8

# 校验
python -m fish_embedded.fetch --check --dir /opt/models/embeddinggemma-2-int8
```

也支持把模型放进 `fish_embedded/assets/models/embeddinggemma-2/`（已 gitignore），
适合随应用一起打包。`FISH_EMBEDDED_OFFLINE=1` 可禁止自动下载（缺模型直接报错）。

## 性能（本机 8 线程，200 条混合长度评论）

| 指标 | 数值 |
|---|---|
| 加载（assets 0.06s + ONNX 1.3s） | ~1.4s |
| 200 条批量 | ~9.7s（48 ms/条） |
| 单条（含批处理开销） | ~120 ms |
| 纯树推理 | ~0.11 ms/条（500 条 56ms） |

调参：`Scorer(threads=8, batch_size=32)`。线程数对单条影响很大；批量越大越省，
因为权重读取被摊薄。

## 结构

```
embedded/
├── fish_embedded/
│   ├── api.py          # Scorer：归一化、ONNX 嵌入、树打分、协议
│   ├── embedder.py     # ONNX int8/q4 + tokenizer + 长度分桶批处理
│   ├── trees.py        # LGB 树 → numpy 向量化遍历（sigmoid 求和）
│   ├── fetch.py        # 模型下载 / 校验 CLI
│   └── assets/
│       └── semantic_lgb.json   # 树 + 特征元数据 + 阈值元数据（model/ 的副本）
├── scripts/
│   ├── export_assets.py   # 同步 model/semantic_lgb.json 到 assets，并对齐 lightgbm
│   ├── verify.py          # 200 条 p_fish 对齐（vs lightgbm + new-api）
│   └── verify_trees.py    # 树推理对齐（vs lightgbm，<1e-6）
└── tests/                 # unittest，模型缺失时自动跳过推理用例
```

## 维护

换模型后：先跑 `ml/train_semantic_prod.py` 生成新的 `model/semantic_lgb.json`，
再跑 `python scripts/export_assets.py`（同步 + 对齐），最后重跑
`verify_trees.py`、`verify.py` 和单测 (`python -m unittest discover -s tests -v`)。

## 已知限制

- 只支持 `gemma_bare` 嵌入约定（正文 strip 后截 600 字），与训练一致
- 树推理支持 `<=` 数值分裂、`binary` objective；分类特征 / 线性树会直接报错
- 纯语义模型不看账号等级/昵称：这是有意的设计取舍（等级是账号身份 shortcut）
- 首次加载 ONNX 约 1.4s，建议应用启动时 `warmup()`
- q4 变体不满足精度验收，默认不要用

## 验收（本机实测）

| 项目 | 结果 |
|---|---|
| 200 条 p_fish vs new-api + lightgbm | max\|Δ\| **0.0320**（mean 0.00176 / p95 0.00737），2 条 >0.02 均在 ref p>0.99 饱和尾部；决策 200/200 一致 |
| 树推理 vs lightgbm（真实 500 + 随机 500） | max\|Δ\| **2.2e-16 / 4.2e-16**，PASS |
| 本地 ONNX vs API 嵌入余弦 | mean **0.999813**，min 0.998783 |
| 单测 | 7/7 OK |

明细见 `verify_embedded.json`、`verify_trees.json`。
