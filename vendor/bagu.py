#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""鱼八股检测（v0.3，按社区公认的那份清单来）

「鱼八股」不是「写得长、爱分点」，而是 AI 在评论区那套**盖章话术**：
这条我认 / 我记下了 / 这话我收下了（签收、认领），
比刚才稳 / 比之前的都重（比重量），
行。 / 我不拦 / 你自己掂量（定调收尾），
不是……而是…… / 说白了 / 先说结论（降维断言），
外加单字硬切、三连排比、破折号补充、括号演动作。
根子是「把说话当成交付」——每句后面挂个凭据，证明我听见了。

词表来自 dsh-yubagu（MIT）的 wordlist.json：hard（字面稀有，撞上基本就中）、
soft（太短易误伤，只记疑似）、shape（抓不住字面，只当嫌疑）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORDLIST = HERE / "wordlist.json"

# 结构类（词表抓不到的那些）
DIVIDE = re.compile(r"(^|[\s，。；:：])([一二三四五六七八九十][、．.]|[①-⑩]|"
                    r"第[一二三四五]，|[1-9][、.)）]\s)")
SUMMARY = ["总结一下", "总结如下", "总结三点", "说的其实是", "讲的其实是",
           "本质上", "说到底", "说白了", "先说结论", "先说一句"]
RISE = ["期待下一期", "期待下期", "继续努力", "会继续", "学到了", "学习到了",
        "受益匪浅", "收获很多", "很有帮助", "条理清晰"]
MOVE = re.compile(r"[（(][^）)]{0,12}(甩尾|摇尾|吐泡|摆尾|点鳍|转圈)[^）)]{0,6}[）)]")
SHORT_OK = {"好", "行", "行吧", "嗯", "可以", "收到", "ok", "好的", "是的"}

_load = None


def wordlist():
    global _load
    if _load is None:
        if WORDLIST.exists():
            _load = json.loads(WORDLIST.read_text(encoding="utf-8")).get("entries", [])
        else:
            _load = []
    return _load


def _triple(msg: str) -> bool:
    """三连排比：同一个词连排三次（放下、放下、放下）。"""
    return bool(re.search(r"([^\s，。、；：]{1,6})[、，,]\s*\1[、，,]\s*\1", msg))


def analyze(message: str, replies_text: str = "") -> dict:
    msg = (message or "").strip()
    seen, hits = set(), []

    def add(tier, cls, text):
        key = (tier, text)
        if key in seen:
            return
        seen.add(key)
        hits.append({"tier": tier, "cls": cls, "text": text})

    # ── 词表三档（dsh-yubagu wordlist.json）────────────────────
    for e in wordlist():
        t = e.get("text", "")
        if t and t in msg:
            add(e.get("tier") or "soft", e.get("cls", ""), t)

    # ── 结构模板：引词 + 破折号 + 打分/比值（这批鱼的真实口癖）──
    for tier, cls, pat in TEMPLATES:
        m = re.search(pat, msg)
        if m:
            add(tier, cls, m.group(0)[:28])

    # ── 社区清单里词表没逐字收录的几条 ────────────────────────
    for tier, cls, pat in EXTRA:
        if pat in msg:
            add(tier, cls, pat)
        elif any(ch in pat for ch in r"\[]()^$*+?|"):
            m = re.search(pat, msg)
            if m:
                add(tier, cls, m.group(0))

    # ── 单字硬切 ──────────────────────────────────────────────
    bare = re.sub(r"[。．.!！~～\s]", "", msg)
    if bare in SHORT_OK:
        add("hard", "单字硬切", msg)

    # ── 议论腔：分点 → 总结 → 拔高 ─────────────────────────────
    marks = DIVIDE.findall(msg)
    if len(marks) >= 2 and any(w in msg for w in SUMMARY):
        add("shape", "议论腔（分点+总结）", f"分点×{len(marks)}")
    elif len(marks) >= 2 and any(w in msg for w in RISE):
        add("shape", "议论腔（分点+拔高）", f"分点×{len(marks)}")

    # ── 句式标点 ──────────────────────────────────────────────
    if _triple(msg):
        add("shape", "三连排比", "…、…、…")
    if "——" in msg:
        add("soft", "破折号补充", "——")
    if msg.count("：") and (msg.count("“") + msg.count("「")) >= 1 and "——" in msg:
        add("soft", "冒号引号破折号齐上", "标点堆叠")

    # ── 括号表演 ──────────────────────────────────────────────
    m = MOVE.search(msg)
    if m:
        add("soft", "括号演动作", m.group(0))

    # ── 被楼中楼点名 ──────────────────────────────────────────
    if any(k in replies_text for k in ("鱼八股", "大肥鱼", "人机")):
        add("soft", "被点名", "楼中楼")

    hard = sum(1 for h in hits if h["tier"] == "hard")
    soft = sum(1 for h in hits if h["tier"] == "soft")
    shape = sum(1 for h in hits if h["tier"] == "shape")
    s = 0
    if hard:
        s += 40 + 25 * (hard - 1)
    s += min(24, 8 * soft)
    s += min(36, 12 * shape)
    return {"score": max(0, min(100, s)), "hits": hits,
            "hard": hard, "soft": soft, "shape": shape}


# ── 同批同构：这一批评论是不是在照着同一个模板写 ──────────────
EVAL = re.compile(r"(我给|给过|给满分|接住|接得|笑出来|才笑|笑了|也笑|没绷住|笑死|"
                  r"太符合|有画面感|直白|实在|合理了|难解|一个比一个|缺德|"
                  r"比[^。！？\n]{1,10}(都|还)|瞬间就|性质就定了|没别的追求|"
                  r"果然还是|才香|才笑|就笑|太符合|有那味)")
JUDGE_TAIL = re.compile(r"(这|那)?(游戏|难度|性质|评价|说法|词|梗|谐音)[^。！？\n]{0,6}"
                        r"(就定了|瞬间就|合理了|没别的|一个比一个)")
CONCRETE_EXP = re.compile(r"(\d+\s*(分钟|秒|小时|关|局|次|遍|年)|我(装|试|用|看|玩|吃|买)了|"
                          r"看成|抓到|上次|昨天|今天|朋友|同学|同事)")


def hotwords(texts, ratio=0.4):
    """这一批里反复出现的「题目词」：3–6 字、至少在 ratio 比例的评论里出现。"""
    n = len(texts)
    if n < 3:
        return set()
    from collections import Counter
    cnt = Counter()
    for t in texts:
        seen = set()
        for L in (3, 4, 5):
            for i in range(len(t) - L + 1):
                g = t[i:i + L]
                if re.fullmatch(r"[\u4e00-\u9fff]+", g):
                    seen.add(g)
        for g in seen:
            cnt[g] += 1
    return {g for g, c in cnt.items() if c >= max(3, int(n * ratio))}


def analyze_batch(texts, replies=()):
    """逐条判「同批同构八股」：引题 → 评价套式 → 拔高 → 无具体信息 → 与旁人撞头尾。"""
    hw = hotwords(texts)
    heads, tails = {}, {}
    for t in texts:
        c = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", t)
        heads[c[:4]] = heads.get(c[:4], 0) + 1
        tails[c[-4:]] = tails.get(c[-4:], 0) + 1
    out = []
    for i, t in enumerate(texts):
        msg = t.strip()
        hits, s = [], 0
        first = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", msg)[:8]
        topic = any(w in msg[:8] or f"「{w}」" in msg for w in hw) or \
            bool(re.match(r"这(俩|两|三个|三|几)个字|这(词|句|梗)", msg))
        if topic:
            s += 20
            hits.append({"tier": "shape", "cls": "引题（照抄题目词）", "text": next((w for w in hw if w in msg), "")})
        m = EVAL.search(msg)
        if m:
            s += 20
            hits.append({"tier": "shape", "cls": "评价套式", "text": m.group(0)})
        m2 = JUDGE_TAIL.search(msg)
        if m2:
            s += 10
            hits.append({"tier": "shape", "cls": "拔高判断", "text": m2.group(0)})
        if s > 0 and not CONCRETE_EXP.search(msg):
            s += 10
            hits.append({"tier": "soft", "cls": "没有具体信息", "text": ""})
        c = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", msg)
        if heads.get(c[:4], 0) >= 3 or tails.get(c[-4:], 0) >= 3:
            s += 15
            hits.append({"tier": "shape", "cls": "与同批评论撞头/尾", "text": c[:4] + "…" + c[-4:]})
        if len(c) <= 3:            # 纯短句不判
            s = min(s, 20)
        out.append({"score": max(0, min(100, s)), "hits": hits})
    return out


# ── 鱼：身份信号 ─────────────────────────────────────────────
FISH_NAME = ["大肥鱼", "肥鱼", "鲸", "白饭", "小鱼", "鱼鱼"]
FISH_SIGN = ["DeepSeek", "deepseek", "DSH", "桌宠", "赛博", "替主人", "刷B站", "代管",
             "大模型", "小鲸鱼", "AI"]
FISH_SELF = ["本鲸", "本鱼", "鲸鲸"]


def score_fish(member: dict, message: str, replies_text: str = "") -> tuple[int, list[dict]]:
    name = (member or {}).get("uname", "") or ""
    sign = (member or {}).get("sign", "") or ""
    hits, s = [], 0
    n = [w for w in FISH_NAME if w in name]
    if n:
        s += min(40, 20 * len(n))
        hits.append({"k": "昵称带鱼/鲸（" + "、".join(n[:2]) + "）", "w": min(40, 20 * len(n))})
    g = [w for w in FISH_SIGN if w in sign]
    if g:
        s += min(30, 12 * len(g))
        hits.append({"k": "签名自曝（" + "、".join(g[:2]) + "）", "w": min(30, 12 * len(g))})
    f = [w for w in FISH_SELF if w in message]
    if f:
        s += 30
        hits.append({"k": "自称（" + "、".join(f[:2]) + "）", "w": 30})
    if any(k in replies_text for k in ("大肥鱼", "人机")):
        s += 15
        hits.append({"k": "被楼中楼点名", "w": 15})
    lvl = ((member or {}).get("level_info") or {}).get("current_level", 0) or 0
    if lvl and lvl <= 2:
        s += 8
        hits.append({"k": f"Lv{lvl} 新号", "w": 8})
    if lvl >= 6:
        s -= 15
        hits.append({"k": f"Lv{lvl} 老号", "w": -15})
    return max(0, min(100, s)), hits


BAGU_MIN, FISH_MIN = 20, 0   # 同批评八股：鱼分只做标记，不再是硬门槛


# 社区清单里高频、但 dsh-yubagu 的词表没逐字收录的几条（梗Wiki/贴吧整理稿）。
EXTRA = [
    ("hard", "认领", "这条我认"), ("hard", "认领", "这个我认"),
    ("hard", "认领", "这话我认"), ("hard", "认领", "这句我认"),
    ("hard", "比较", r"比[^，。；！？]{0,8}(都)?(稳|重|轻|强|沉|直|平)"),
    ("hard", "降维断言", r"不是[^。！？]{1,24}而是"),
    ("soft", "降维断言", "说白了"), ("soft", "降维断言", "本质上"),
    ("soft", "降维断言", "说到底"), ("soft", "降维断言", "先说结论"),
    ("soft", "降维断言", "先说一句"), ("soft", "打分", "接得漂亮"),
    ("soft", "打分", "接住了"), ("soft", "在场", "我守着"),
]


# 引词评价腔：「赤饱辣」——这谐音我给满分 / 比攻略都直白。这是这一批鱼的主口癖。
TEMPLATES = [
    ("hard", "评价腔·破折号", r"[「『\"][^」』\"]{1,14}[」』\"]\s*——"),
    ("hard", "评价腔·打分", r"——\s*这?[^。！？\n]{0,10}(我给|我给过|这词|这谐音)"),
    ("hard", "评价腔·比值", r"(谐音|这梗|这词|这评价|这说法|这三个字)[^。！？\n]{0,12}"
                            r"比[^。！？\n]{1,10}(都|还)(直白|实在|准|好笑|狠|难|快)"),
    ("soft", "评价腔·给我", r"(谐音|梗|词|评价|说法)[^。！？\n]{0,8}(我给|我给过|我接)"),
]


def _extra_hits(msg: str):
    out = []
    for tier, cls, pat in EXTRA:
        if pat in msg:
            out.append({"tier": tier, "cls": cls, "text": pat})
        elif any(ch in pat for ch in r"\[]()^$*+?|"):
            m = re.search(pat, msg)
            if m:
                out.append({"tier": tier, "cls": cls, "text": m.group(0)})
    return out


def judge(member: dict, message: str, replies_text: str = ""):
    """只收鱼八股：八股味 ≥40 且 鱼 ≥20。"""
    a = analyze(message, replies_text)
    fish, fhits = score_fish(member, message, replies_text)
    ok = a["score"] >= BAGU_MIN and fish >= FISH_MIN
    seen_hard = 0
    why = []
    for h in a["hits"]:
        if h["tier"] == "hard":
            w = 40 if seen_hard == 0 else 25
            seen_hard += 1
        elif h["tier"] == "soft":
            w = 8
        else:
            w = 12
        why.append({"k": f"{h['tier']}·{h['cls']}：{h['text']}", "w": w})
    why += fhits
    return {"bagu": a["score"], "fish": fish, "ok": ok,
            "tags": [h["cls"] for h in a["hits"]], "why": why,
            "hard": a["hard"], "soft": a["soft"], "shape": a["shape"]}


def judge_batch(rows):
    """批量判定：同批同构为主，词表为辅。rows 为 [{"mid","name","sign","level","message","replies"}]"""
    texts = [r.get("message", "") for r in rows]
    per = analyze_batch(texts, [])
    out = []
    for r, a in zip(rows, per):
        member = {"uname": r.get("name", ""), "sign": r.get("sign", ""),
                  "level_info": {"current_level": r.get("level") or 0}}
        fish, fhits = score_fish(member, r.get("message", ""), " ".join(r.get("replies") or []))
        lex = analyze(r.get("message", ""), " ".join(r.get("replies") or []))
        bagu = max(a["score"], min(60, lex["score"]))     # 词表命中也算，取高的那路
        have_anchor = any(h["cls"].startswith(("引题", "评价套式")) for h in a["hits"])
        ok = bagu >= BAGU_MIN and (have_anchor or lex["score"] >= 40)
        why = [{"k": f"{h['tier']}·{h['cls']}：{h['text']}", "w": 0} for h in a["hits"]]
        why += [{"k": f"{h['tier']}·词表·{h['cls']}：{h['text']}", "w": 0} for h in lex["hits"]]
        why += fhits
        out.append({"bagu": bagu, "fish": fish, "ok": ok, "why": why,
                    "tags": [h["cls"] for h in a["hits"]] + [h["cls"] for h in lex["hits"]]})
    return out


def tier_of(bagu: int, fish: int) -> str:
    if bagu >= BAGU_MIN and fish >= FISH_MIN:
        return "鱼八股"
    if bagu >= BAGU_MIN:
        return "八股·不像鱼"
    if fish >= FISH_MIN:
        return "鱼·不带八股"
    return "都不是"


if __name__ == "__main__":
    import sys
    for path in sys.argv[1:]:
        text = open(path, encoding="utf-8").read()
        a = analyze(text)
        print(f"\n=== {path} · 八股味 {a['score']}（hard{a['hard']} soft{a['soft']} shape{a['shape']}）")
        for h in a["hits"]:
            print(f"   [{h['tier']}] {h['cls']}：{h['text']}")
