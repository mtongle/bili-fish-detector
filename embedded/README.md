# fish-embedded · 离线内嵌包

大肥鱼评论识别的**本地推理**版本：EmbeddingGemma-2 用 ONNX int8 在本机跑，
LightGBM 用纯 numpy 树遍历（**运行时不依赖 lightgbm**），输出协议与
`server /v1/score` 完全一致。

- 806 / 807 两个模型都支持（807 需要 `level` 字段）
- 无网络、无远端 API；首次使用下载一次模型并做 sha256 校验，之后完全离线
- wheel ≈ **0.5 MB**（树 + scaler + 特征代码），模型 ≈ **346 MB**（另存）

## 安装

```bash
cd embedded
pip install -e .            # 开发态
# 或构建 wheel 后安装：pip wheel . --no-deps -w dist && pip install dist/fish_embedded-0.1.0-py3-none-any.whl
```

运行依赖：`numpy>=1.24`、`onnxruntime>=1.20`、`tokenizers>=0.20`（Python ≥ 3.10）。
`lightgbm/joblib/scikit-learn` 只在验收脚本里用（`pip install -e ".[verify]"`）。

## 快速开始

```python
from fish_embedded import Scorer

s = Scorer()                      # 默认 int8；首次会下载模型到 ~/.cache/fish-embedded
s.warmup()                        # 可选：提前加载 ONNX（约 1.3s）

# 806（与 server 的 use_level=false 对齐）
out = s.score([{"id": "1", "text": "这个视频真好看，学到了很多", "level": 5}])

# 807（use_level=true，需要 level；缺失按 0 并给 warning）
out = s.score([{"id": "2", "text": "本鲸来啦（摇尾巴）", "level": 2}], use_level=True)
# {"results": [{"id": "2", "p_fish": 0.402242, "model": "807"}], "warnings": []}

s.score_text("单条文本", level=3, use_level=True)   # -> 0.402242
```

请求字段与 server 一致：`id/text/video_title/parent_text/parent_uname/level/
uname/sign/verify/vip/isReply/like/ctime/hint`。可选 `apply_veto=True` 叠加
`veto_rules.json`（默认关闭，与 server 相同）。

## 模型文件

| 变体 | 文件 | 体积（含 tokenizer） | 说明 |
|---|---|---|---|
| `int8`（默认） | `model_quantized.onnx(.data)` | **346 MB** | 与 API 嵌入余弦 0.9998，验收通过 |
| `q4` | `model_q4.onnx(.data)` | 207 MB | 更小，但余弦 0.986，p_fish 偏差最大 0.51，**不满足 0.02 验收**，仅作备选 |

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

## 性能（本机 Xeon E5-2673 v3，8 线程，200 条混合长度评论）

| 指标 | 数值 |
|---|---|
| 加载（assets 0.06s + ONNX 1.3s） | ~1.4s |
| 200 条批量 | ~9.6s（48 ms/条） |
| 单条（含批处理开销） | ~120 ms |
| 纯树推理 | 0.13 ms/条（500 条 65ms） |

调参：`Scorer(threads=8, batch_size=32)`。线程数对单条影响很大（2 线程 289ms →
16 线程 73ms）；批量越大越省，因为权重读取被摊薄。

## 结构

```
embedded/
├── fish_embedded/
│   ├── api.py          # Scorer：归一化、拼特征、打分、veto、协议
│   ├── embedder.py     # ONNX int8/q4 + tokenizer + 长度分桶批处理
│   ├── trees.py        # LGB 树 → numpy 向量化遍历（sigmoid 求和）
│   ├── features.py     # 包装 _vendor/tone_features.py
│   ├── fetch.py        # 模型下载 / 校验 CLI
│   ├── assets/         # trees_806/807.json、scalers.npz、meta、veto
│   └── _vendor/        # tone_features.py + vendor/bagu.py 的冻结副本
├── scripts/
│   ├── export_assets.py   # joblib → trees/scalers/meta（换模型后重跑）
│   ├── sync_vendor.py     # 同步 tone_features.py / vendor/
│   ├── verify.py          # 200 条 p_fish 对齐（vs lightgbm+new-api）
│   └── verify_trees.py    # 树推理对齐（vs lightgbm，<1e-6）
└── tests/                 # unittest，模型缺失时自动跳过推理用例
```

## 维护

换模型后：`python scripts/export_assets.py` → 重跑 `verify_trees.py` 和 `verify.py`。
改了主包 `tone_features.py` / `vendor/`：`python scripts/sync_vendor.py`，
`tests/test_package.py` 会校验两份副本逐字节一致。

## 已知限制

- 只支持 `gemma_bare` 嵌入约定（正文 strip 后截 600 字），与训练一致
- 树推理支持 `<=` 数值分裂、`binary` objective；分类特征 / 线性树会直接报错
- 首次加载 ONNX 约 1.3s，建议应用启动时 `warmup()`
- q4 变体不满足精度验收，默认不要用
