# fish-detector — Bilibili comment scorer and local clients

> **Independent, unofficial project.** This project is not affiliated with, endorsed by, sponsored by, or authorized by Bilibili or its affiliates, and it does not claim platform approval. Read [License, disclaimer and platform terms](#license-disclaimer-and-platform-terms) before installing or enabling any client.

A local comment scorer for Bilibili comments plus optional clients around it:

- **Native one-click archive** for Windows x64, macOS arm64/x64, and Linux x64. Unpack and start; a frozen Python runtime is included.
- **Docker Compose** entry from the repository root.
- **Chrome/Edge MV3 extension** — see [browser-extension/README.md](browser-extension/README.md).
- **Tampermonkey userscript** — see [userscript/README.md](userscript/README.md).

Deployment, platform limits and artifact details are in [PACKAGING.md](PACKAGING.md). Build, verification and installation steps for v0.1 are in [RELEASE_NOTES.md](RELEASE_NOTES.md). Third-party licenses are inventoried in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The Chinese README is [README.md](README.md).

The scorer accepts Bilibili comment JSON (single object) or JSONL (batch) and emits:

```json
{"id": "322720128353", "p_fish": 0.000728}
```

**It emits a probability only. It does not decide that a comment is a bot, collapse it, or recommend an action.** Thresholds and handling belong to the caller.

## Components and versions

| Component | Version | Notes |
|---|---|---|
| HTTP API / scorer | 2.0.0 | `server/server_api.py`, `scorer.py`, `POST /v1/score` |
| Local launcher | 0.1.2 | Lifecycle, provider validation, model download, setup entry |
| Chrome/Edge extension | 0.1.0 | MV3, no upload by default, settings page for the local service |
| Tampermonkey userscript | 0.1.0 | Shares the reviewed comment/scoring logic with the extension |
| Release tag | v0.1 | Component versions are independent |

Plugins provide manual collapse/hide/restore only. Model scoring and automatic handling are off by default; the user must enable them in settings and explicitly click score on the video page.

## Quick start

1. Choose a service: a native archive (run `start.command`, `start.bat`, or `start.sh`) or Docker Compose. First start creates a service API key in the user data directory and asks for a provider.
2. Check the local service: `fish-detector status --json` must report `api_ready` and `embedding_ready`.
3. Install a client: load `browser-extension/dist/unpacked` as an unpacked extension, or import `userscript/dist/bili-fish-detector.user.js` into Tampermonkey.
4. In the client settings, set `http://127.0.0.1:8790` and the service API key, save, then test on a video page.

## Model (semantic only)

- **Production model**: `gemma_bare` 768-dim comment vector → **LightGBM, 31 leaves / 300 rounds**
  - Embedding: `embeddinggemma-2:latest`, bare text (stripped, truncated to 600 characters), L2-normalized
  - Input is the comment text vector only: no `acc_level`, nickname, signature, tone features, bagu word list, or veto
  - Training corpus: 2,697 comments (fish 1,240 / human 1,457; 62 suspect rows removed), balanced class weight, seed 42
  - 5-fold OOF: **F1 0.8663** (P 0.8577 / R 0.8750); @0.90 P 0.9467 / R 0.7024 / FP 49
- **Optional backup head**: calibrated SVC C=2 (`--head svc`), 5-fold OOF F1 0.8850; requires scikit-learn

Both bundles ship with the package and match the lightgbm/sklearn reference row by row (tree max|Δ| < 1e-15).

Model scores are statistical estimates, not findings of fact and not platform action. A real model being callable is not evidence of classification accuracy.

## Dependencies

- Python 3.10+ (native archives bundle a frozen runtime)
- Default semantic LGB path: `numpy` is the only third-party runtime package
- Optional SVC head: `scikit-learn` + `joblib`
- A reachable new-api-compatible embedding endpoint (default `http://new-api:3000/v1`)

## Source CLI

```bash
pip install -r requirements.txt
export FISH_EMB_KEY='your-key'   # or ~/.emb-api-key with mode 0600
python scorer.py --input examples/comment.json
python scorer.py --input examples/comments.jsonl > scores.jsonl
```

`--input` accepts `.json` (object or array) and `.jsonl`. `--pretty` affects single/array output only.

## Output semantics

- Only `id` and `p_fish` are returned. There is no action or recommendation.
- `p_fish` is the raw model probability; no veto or level adjustment is applied.
- Callers choose their own threshold (for example 0.90). No 0.90/0.50 tiers are built in.

## Other forms

- **HTTP service**: `server/` with `POST /v1/score`, `GET /health`, and `GET /health?deep=1` for a real embedding probe. See [server/README.server.md](server/README.server.md).
- **Offline embedded package**: `embedded/` runs EmbeddingGemma-2 ONNX int8 plus the pure-numpy tree without new-api. See [embedded/README.md](embedded/README.md).

## License, disclaimer and platform terms

**Independence.** This is an unofficial, independent project. It is not affiliated with, endorsed by, sponsored by, or authorized by Bilibili or its affiliates. It uses no Bilibili logos and must not be presented as approved or partnered.

**Platform terms and user responsibility.**

- Before using this software, review and comply with Bilibili's **currently effective** user agreement, community rules, API/developer terms, and the laws that apply to you.
- Publicly available Bilibili agreement pages (for example, a page displaying an update date of **2018-11-09**) may contain terms restricting unapproved third-party plug-ins, tools, or brand use. Such a page is not a complete or current statement of the agreement. This repository does not conclude that the plugin does or does not violate current rules; check the platform's current published terms.
- Bilibili may restrict or act on accounts. Whether to use this software, how to configure it, and any account, content, or availability risk are your judgment and responsibility. This project **does not claim** that the software violates or complies with any platform rule, and **does not guarantee** that an account will not be restricted.
- You are responsible for how you use, modify, and distribute the software. Fork authors are responsible for their own changes, builds, distribution, and support; this repository does not endorse forks.
- When promoting the software on Bilibili or elsewhere, do not use its logos, trademarks, or language implying official partnership or authorization. Confirm whether written permission is required before using brand assets or marks.

**Warranty and liability.** The software is provided "as is" and "as available", without any express or implied warranty, including merchantability, fitness for a particular purpose, title, and non-infringement. To the maximum extent permitted by applicable law, the authors and contributors are not liable for any direct, indirect, incidental, special, punitive, or consequential loss arising from use of or inability to use the software. **This does not exclude or limit liability that cannot lawfully be excluded or limited**, such as personal injury, property loss caused intentionally or by gross negligence, and non-waivable consumer rights. If your jurisdiction does not allow a particular exclusion or limitation, that part does not apply to you. This is not legal advice.

**License scope.** Repository source is **MIT + NO CLAUDE (MITNC-1.0)** under [LICENSE](LICENSE) (Copyright (c) 2026 mtongle): use, copy, modify, merge, publish, distribute, sublicense, and/or sell is granted to everyone except Anthropic, PBC and its affiliates, provided the copyright notice, permission notice and Section 2 (No Claude Exclusion) are retained. MITNC grants no trademark rights and does not cover third-party dependencies, model weights, upstream services, or platform content, which carry their own terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Optional EmbeddingGemma-2 weight downloads are subject to upstream terms including the Gemma Terms of Use. Keep `LICENSE` and `THIRD_PARTY_NOTICES.md` with distributed copies. Optional EmbeddingGemma-2 weight downloads are subject to upstream terms including the Gemma Terms of Use. Keep `LICENSE` and `THIRD_PARTY_NOTICES.md` with distributed copies.

## Acknowledgements

- Bagu word list: [dsh-yubagu](https://github.com/dsh-yubagu) (MIT) and community wiki/forum compilations; scorer implementation originates from the local feiyu-labor project
- Bilibili API reference: [bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)
- Detection idea inspired by [dafeiyu-cleaner](https://github.com/liyupi/dafeiyu-cleaner) (MIT)
