# fish-detector · HTTP 服务端

把 `scorer.py` 的同一套模型（806 / 807）包成 HTTP 服务，嵌入仍走 new-api，
服务端内调、批 32、批间 200ms，对 ≤100 条批量请求冷启动实测约 5s。

- 只输出概率 `p_fish`，不做判鱼 / 折叠 / 放行建议
- 两个模型常驻内存：**806** = fusion（38 维语气特征 + 768 维嵌入），
  **807** = fusion + `acc_level`（39 维语气特征，多一个账号等级）

---

## 端点

### `POST /v1/score`

请求头：`X-API-Key: <FISH_API_KEY>`、`Content-Type: application/json`

```json
{
  "comments": [
    {
      "id": "322492848785",
      "text": "本鲸来啦，主人今天想看什么视频呢（摇尾巴）",
      "video_title": "严苛的宿管几乎要了我的命",
      "parent_text": "",
      "parent_uname": "",
      "level": 2
    }
  ],
  "use_level": true,
  "apply_veto": false
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `comments[].id` | 否 | 原样回传；缺省填 `idx-0`、`idx-1`… |
| `comments[].text` | 是 | 评论正文；嵌入只取 `strip()` 后前 600 字（与训练一致） |
| `comments[].video_title` | 否 | 视频标题（context 特征） |
| `comments[].parent_text` / `parent_uname` | 否 | 父评论（回复场景，`isReply=true` 时参与 context 特征） |
| `comments[].level` | 否 | B 站账号等级 0-6，**仅 `use_level=true` 时使用** |
| `comments[].uname/sign/verify/vip/isReply/like/ctime/hint` | 否 | 与 corpus 行同名字段，语气特征不读昵称/签名 |
| `use_level` | 否 | `true` → 807（含 acc_level）；`false`/缺省 → 806 |
| `apply_veto` | 否 | `true` → 叠加 `model/veto_rules.json` 的账号 veto（与 CLI 行为一致）；默认 `false`，只输出裸模型概率 |

响应 `200`：

```json
{
  "results": [
    {"id": "322492848785", "p_fish": 0.965243, "model": "807"}
  ],
  "warnings": [],
  "_timing": {"embed_ms": 99.6, "total_ms": 139.7, "server_ms": 139.8}
}
```

- `model` 字段标明本条用的哪个模型（`"807"` / `"806"`）
- `use_level=true` 且某条缺 `level` 时，该条按 `level=0` 处理，并在 `warnings` 里给出
  `"N/M 条缺少 level，已按 0 处理（807 模型的 acc_level 特征）"`
- `_timing` 仅用于观测，可忽略

错误码：`400` 请求体/字段非法 · `401` `X-API-Key` 无效 · `413` 超过 `max_comments`
或请求体 >8MB · `502` 嵌入服务不可用 · `500` 其他内部错误。

### `GET /health`

不鉴权（供容器 healthcheck）。返回模型加载状态、维度、嵌入配置、缓存条数。

`GET /health?deep=1` 额外真调一次嵌入（结果缓存 30s），失败时 `status` 变 `degraded`。

```json
{
  "status": "ok",
  "models": {
    "806": {"loaded": true, "dim": 806, "tone_features": 38, "threshold": 0.9},
    "807": {"loaded": true, "dim": 807, "tone_features": 39, "threshold": null}
  },
  "embedding": {"api_base": "http://new-api:3000/v1", "model": "embeddinggemma-2:latest",
                "batch_size": 32, "batch_delay_ms": 200, "cache_entries": 0}
}
```

---

## curl 示例

806（默认，不传 level）：

```bash
curl -s http://127.0.0.1:8790/v1/score \
  -H "X-API-Key: $FISH_API_KEY" -H "Content-Type: application/json" \
  -d '{"comments":[{"id":"c1","text":"这个视频真好看，学到了很多","level":5}]}'
```

807（`use_level=true`，带账号等级）：

```bash
curl -s http://127.0.0.1:8790/v1/score \
  -H "X-API-Key: $FISH_API_KEY" -H "Content-Type: application/json" \
  -d '{"comments":[{"id":"c2","text":"本鲸来啦，主人今天想看什么视频呢（摇尾巴）","level":2}],"use_level":true}'
```

---

## use_level 语义

| | 806 | 807 |
|---|---|---|
| 特征 | 38 tone + 768 emb = 806 | 38 tone + **acc_level** + 768 emb = 807 |
| 需要 `level` | 否（传了也不用） | 是；缺省按 0（B 站 0 级 ≈ 新号），并给 warning |
| 适用 | 调用方拿不到账号等级 | 能拿到等级，807 在 1210 定稿上 F1 0.881（@0.95 P 0.945 / R 0.790） |

`acc_level` 是「Lv2 鱼号 vs Lv5/6 真人」的账号身份 shortcut，等级缺失时不要用 807。

---

## 部署

### 方式一：本机直接跑（三步）

```bash
# 1) 装依赖（容器里已有 python3.12 时）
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

### 方式二：Docker Compose（三步）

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
> 模型随镜像打进 `/app/model/`。不想用文件挂载时，直接
> `FISH_EMB_KEY=xxx FISH_API_KEY=yyy docker compose ... up -d` 即可，`secrets/` 留空。

### 配置项（`server/config.example.json`，均可用环境变量覆盖）

| 配置 | 环境变量 | 默认 |
|---|---|---|
| `api_base` | `FISH_API_BASE` | `http://new-api:3000/v1` |
| `embedding_model` | `FISH_EMB_MODEL` | `embeddinggemma-2:latest` |
| `embedding_batch_size` | — | 32 |
| `embedding_batch_delay_ms` | — | 200 |
| `model_806` / `model_807` | `FISH_MODEL_806` / `FISH_MODEL_807` | `model/fusion806.joblib` / `model/fusion.joblib` |
| `max_comments` | `FISH_MAX_COMMENTS` | 500 |
| `host` / `port` | `FISH_HOST` / `FISH_PORT` | `0.0.0.0` / `8790` |
| 服务密钥 | `FISH_API_KEY` | 必填，否则拒绝启动 |
| 嵌入密钥 | `FISH_EMB_KEY` | 必填，否则拒绝启动 |

模型路径相对**包根目录**（Docker 内即 `/app`）。

---

## 一致性验收（真实执行）

`server/verify_consistency.py`：从 corpus 抽 100 条已标注行（fish 50 / human 50，seed=42），
服务端 `/v1/score` vs 训练侧直算逐条比较：

| 模型 | 参考实现 | max\|Δp\| | mean\|Δp\| | >0.01 条数 | 冷启动延迟 |
|---|---|---|---|---|---|
| 806 | `fusion_train.predict_fusion` | 4.99e-07 | 2.36e-07 | 0 | ≈5.2s（100 条冷启动） |
| 807 | `acclv_experiment` 同款直算 | 4.96e-07 | 2.61e-07 | 0 | 0.02s（命中缓存） |

差值全部来自响应里 `p_fish` 的 6 位小数四舍五入，远小于 0.01 门槛。
明细见 `server/verify_consistency.json`。

## 文件

```
server/
├── server_api.py           # 服务本体（stdlib http.server，无 web 框架依赖）
├── config.example.json     # 配置样例（真实 config.json 已 gitignore）
├── requirements.txt        # numpy / joblib / lightgbm / scikit-learn
├── Dockerfile              # python:3.12-slim，EXPOSE 8790
├── docker-compose.yml      # 1panel-network（external，可配）
├── verify_consistency.py   # 一致性验收脚本
├── verify_consistency.json # 验收结果
└── secrets/.gitkeep        # 密钥目录占位（内容不入库）
```
