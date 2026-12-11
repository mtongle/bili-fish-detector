# fish-detector · HTTP 服务端（纯语义单模型，OpenAI-compatible embeddings）

把 `scorer.py` 的同一套模型包成 HTTP 服务：嵌入通过显式 provider 配置走 OpenAI-compatible endpoint，服务端内调、
批 32、批间 200ms。模型是 `model/semantic_lgb.json`（gemma_bare 768 维 →
LightGBM 31/300，纯 numpy 树推理），**单模型、无 `use_level` / `apply_veto`**。

- 只输出概率 `p_fish`，不做判鱼 / 折叠 / 放行建议
- 无 tone / 昵称 / 等级 / bagu / veto 特征
- 运行时只依赖 `numpy`（HTTP 用 stdlib）

---

## 端点

### `POST /v1/score`

请求头：`X-API-Key: <key>`、`Content-Type: application/json`

```json
{
  "comments": [
    {"id": "322492848785", "text": "本鲸来啦，主人今天想看什么视频呢（摇尾巴）"}
  ]
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `comments[].id` | 否 | 原样回传；缺省填 `idx-0`、`idx-1`… |
| `comments[].text` | 是 | 评论正文；嵌入只取 `strip()` 后前 600 字（与训练一致） |
| 其它字段 | 否 | `uname/sign/level/verify/vip/isReply/like/ctime/video_title/parent_text/parent_uname/hint` 均接受但模型不使用 |
| `use_level` / `apply_veto` | 否 | **已移除**；请求里出现会返回 `400` |

响应 `200`：

```json
{
  "results": [
    {"id": "322492848785", "p_fish": 0.476038, "model": "semantic_lgb"}
  ],
  "warnings": [],
  "_timing": {"embed_ms": 100.8, "total_ms": 102.5, "server_ms": 102.5}
}
```

- `model` 固定为 `"semantic_lgb"`
- `_timing` 仅用于观测，可忽略

错误码：`400` 请求体/字段非法（含旧参数）· `401` `X-API-Key` 无效 · `413` 超过
`max_comments` 或请求体 >8MB · `502` 嵌入服务不可用 · `500` 其他内部错误。

### `GET /health`

不鉴权（供容器 healthcheck）。返回模型加载状态、维度、树数量、嵌入配置、缓存条数。它表示 HTTP liveness 与模型 bundle 已加载，不证明 embedding provider 可用。

`GET /health?deep=1` 会实际调用一次嵌入服务并绕过向量 LRU；探测结果缓存 30s，
失败时 `status` 变 `degraded`。这是 live embedding readiness probe。

```json
{
  "status": "ok",
  "version": "2.0.0",
  "uptime_s": 4.4,
  "model": {"loaded": true, "tag": "semantic_lgb", "dim": 768, "trees": 300,
            "max_depth": 14, "path": ".../model/semantic_lgb.json",
            "threshold_recommended": 0.9},
  "load_s": 0.03,
  "embedding": {"provider": "openai", "api_base": "http://new-api:3000/v1",
                "model": "embeddinggemma-2:latest",
                "bundle_model": "embeddinggemma-2:latest",
                "model_matches_bundle": true, "feature_convention": "gemma_bare",
                "batch_size": 32,
                "batch_delay_ms": 200, "cache_entries": 0},
  "requests": 0
}
```

---

## curl 示例

```bash
curl -s http://127.0.0.1:8790/v1/score \
  -H "X-API-Key: $FISH_API_KEY" -H "Content-Type: application/json" \
  -d '{"comments":[{"id":"c1","text":"这个视频真好看，学到了很多"},
                   {"id":"c2","text":"本鲸来啦，主人今天想看什么视频呢（摇尾巴）"}]}'
```

---

## 部署

> **部署入口状态**：本页后续的直接运行/旧 Compose 示例来自源码部署方式。跨平台用户部署统一走 [PACKAGING.md](../PACKAGING.md) 中的 launcher 包装。API 契约固定使用 `embedding_provider` 与 `FISH_EMB_PROVIDER`；打包分支的 launcher provenance/evidence pin 与 runtime pin 均为 `112ddc1fa6670209b9c9465b6e0cd7e1488e4c4b`；runtime tree SHA-256 为 `1b875e2b31f53a07013f14128c8d9084255e7c1f535d8225495efc3d507f49b2`。

### 开发态内部冒烟：本机直接跑

```bash
# 1) 装依赖
pip install -r server/requirements.txt

# 2) 配置两个密钥（都可直接给 key，或给 key 文件路径）
export FISH_API_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"  # 给调用方
export FISH_EMB_KEY=/path/to/.emb-api-key                                            # new-api key

# 3) 启动（默认 0.0.0.0:8790；config.json 缺省时读 server/config.example.json）
python server/server_api.py
```

自检：`curl -s localhost:8790/health`，再跑一致性验收：

```bash
python server/verify_consistency.py --api-key "$FISH_API_KEY" --n 100
```

### 开发态旧 Compose 冒烟（不是用户 Compose）

```bash
# 1) 准备密钥文件（server/secrets/ 已被 .gitignore 忽略）
mkdir -p server/secrets
printf '%s' '<new-api-key>'  > server/secrets/fish_emb_key
printf '%s' '<调用方-key>'   > server/secrets/fish_api_key
chmod 600 server/secrets/*

# 2) 构建并启动（默认接 1panel-network，可用 FISH_NETWORK 覆盖）
docker compose -f server/docker-compose.yml up -d --build

# 3) 验证
curl -s localhost:8790/health
curl -s localhost:8790/v1/score -H "X-API-Key: <调用方-key>" \
  -H "Content-Type: application/json" -d '{"comments":[{"text":"测试"}]}'
```

> 镜像构建上下文是 `fish-detector/` 根目录（`dockerfile: server/Dockerfile`），
> 模型与 `embedded/fish_embedded/trees.py` 随镜像打进 `/app/`。不想用文件挂载时，
> 直接 `FISH_EMB_KEY=xxx FISH_API_KEY=yyy docker compose ... up -d` 即可，`secrets/` 留空。

### API 配置项

| 配置 | 环境变量 | 默认 |
|---|---|---|
| `embedding_provider` | `FISH_EMB_PROVIDER` | `openai` |
| `api_base` | `FISH_API_BASE` | `http://new-api:3000/v1` |
| `embedding_model` | `FISH_EMB_MODEL` | `embeddinggemma-2:latest` |
| `embedding_batch_size` | — | 32 |
| `embedding_batch_delay_ms` | — | 200 |
| `model_path` | `FISH_MODEL_PATH` | `model/semantic_lgb.json` |
| `max_comments` | `FISH_MAX_COMMENTS` | 500 |
| `host` / `port` | `FISH_HOST` / `FISH_PORT` | `0.0.0.0` / `8790` |
| 服务密钥 | `FISH_API_KEY` | 必填，否则拒绝启动 |
| 嵌入密钥 | `FISH_EMB_KEY` | `openai` 必填；`ollama` 可省略 |

模型路径相对**包根目录**（Docker 内即 `/app`）。

### Ollama OpenAI-compatible endpoint

Ollama 可作为显式 provider 使用其 OpenAI-compatible API：设置
`embedding_provider: "ollama"`（或 `FISH_EMB_PROVIDER=ollama`），并显式设置
`api_base`/`FISH_API_BASE` 为以 `/v1` 结尾的 base，例如
`http://127.0.0.1:11434/v1`。请求仍发往 `{api_base}/embeddings`，不会探测或改写路径。
模型必须精确为 `embeddinggemma-2:latest`；tag 和 768 维输出满足调用协议，
但不证明 Ollama 的向量与训练时 `gemma_bare` 特征语义等价。服务保留当前 classifier
bundle，不会自动替换模型。
`FISH_API_KEY` 始终必填；`FISH_EMB_KEY` 对 `openai` 必填，对 `ollama` 可省略，
若提供则作为 Bearer token 发送。

对 `openai` provider，若配置的 model tag 与 bundle 元数据不同，服务会继续启动，
并在启动日志和 `/health` 的 `embedding.model_matches_bundle` 中显示不匹配；
所有上游响应仍必须提供 768 维有限数值向量。

---

## 一致性验收（真实执行）

`server/verify_consistency.py`：从 corpus 抽 100 条已标注行（fish 50 / human 50，seed=42），
服务端 `/v1/score` vs 训练侧直算（`ml/model.semantic_lgb.joblib` booster）逐条比较：

| 模型 | 参考实现 | max\|Δp\| | mean\|Δp\| | >0.01 条数 | 延迟 |
|---|---|---|---|---|---|
| semantic_lgb | `booster.predict`（new-api 嵌入） | **4.98e-07** | 2.50e-07 | 0 | 5.27s（100 条冷启动） |

差值全部来自响应里 `p_fish` 的 6 位小数四舍五入，远小于 0.01 门槛。
明细见 `server/verify_consistency.json`。

## 文件

```
server/
├── server_api.py           # 服务本体（stdlib http.server，无 web 框架依赖）
├── config.example.json     # 配置样例（真实 config.json 已 gitignore）
├── requirements.txt        # numpy
├── Dockerfile              # python:3.12-slim，EXPOSE 8790
├── docker-compose.yml      # 1panel-network（external，可配）
├── verify_consistency.py   # 一致性验收脚本
├── verify_consistency.json # 验收结果
└── secrets/.gitkeep        # 密钥目录占位（内容不入库）
```
