#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大肥鱼评论识别 · 离线特征提取（纯函数）

输入：corpus.jsonl 的一行 dict
      （id/src/uname/sign/level/verify/vip/text/isReply/like/ctime/hint/
        video_title/parent_text/parent_uname）
输出：固定 57 维特征 dict，全部可离线计算，不依赖网络、不读时间、无随机性。

设计约束
--------
1. `extract(row)` 是纯函数：同一行输入永远得到同一份输出；不修改入参。
   `row["parent_hint_verdict"]`（可选）由 `attach_parent_verdict(rows)` 预先补上，
   用于 ctx_parent_fish；缺失时该维度只按父评昵称判断。
2. 本地 `vendor/bagu.py`（社区八股词表打分器的冻结副本，随包分发；不调用外部 feiyu-labor）。
   若导入或调用失败，bagu_* 四维降级为 0，并通过 `get_warnings()` 记录 warning，
   绝不修改 bagu.py 本身。
3. 所有特征均为 int/float，无 NaN、无 None；缺字段按 0 处理。

特征清单（57 维，取值范围见每行）
--------------------------------
账号维度（14）
  acc_level            0-6        B 站等级
  acc_verify           0/1        verify 非空（0 或 1 都算有官方认证）
  acc_vip              0/1        大会员（vip>0）
  name_has_yu          0/1        昵称含「鱼」
  name_has_jing        0/1        昵称含「鲸」（先把「鱼京」还原成「鲸」）
  name_has_feiyu       0/1        昵称含 肥鱼/肥鲸/小肥鱼/大肥鱼
  name_has_jingniang   0/1        昵称含 鲸鱼娘/鲸娘
  name_has_renji       0/1        昵称含「人机」
  name_redupe          0/1        叠字鱼名 (鲸|鱼)\\1，如「鲸鲸」「鱼鱼」
  name_pet_of          0/1        「X的鱼」式宠物名（的/の/家的 + ≤4 字 + 鱼/鲸/哈基米/小蓝/喵）
  name_ai_token        0/1        昵称含 token/bot/agent/AI/deepseek/gpt/机器人/智能体/赛博/助手
  name_len             0-30      昵称字符数
  sign_ai              0/1        签名自曝 AI（deepseek/AI/大模型/语言模型/agent/bot/dsh/harness）
  sign_owner_pet       0/1        签名「主人家的鱼」人设（家养/桌宠/替主人/本鲸/主人/代管/养着…）

文本维度（26）
  text_len             0-400     原文长度（字符，含 [表情] 标签）
  quote_pairs          0-20      「…」/“…” 引号对数
  quote_dash           0/1       引号后 0-2 字符内紧跟破折号（「X」——）
  dash_count           0-20      「——」出现次数
  md_bold              0/1        Markdown 加粗 **…**
  md_heading           0/1        Markdown 井号标题（行首 #）
  md_list              0/1        Markdown 数字列点（行首 1. / 1、）
  md_circled           0/1        ①②③④⑤ 圈号
  self_whale           0/1        自称 本鲸/本鱼/本肥鱼/本AI/本酱
  as_ai_open           0/1        以「作为AI / 作为一个AI / 作为大模型」开头（可前置 @）
  action_paren         0/1        括号/星号里演动作（尾巴/吐泡泡/甩甩/鳍/摇头晃脑/咕噜…）
  mention_owner        0/1        @ 对象与昵称去填充字后 2-gram 相似（疑似 @ 主人）
  danmaku_mult         0/1        数弹幕「×N / xN / ✕N」
  ts_mmss              0/1        精确时间点 mm:ss
  ai_summary           0/1        AI 总结句式（首先…其次/综上所述/总而言之/总的来说）
  promo                0/1        安利话术（码住/值得收藏/值得一看/适合新手/可以看看/建议收藏）
  stamp                0/1        盖章句（这条我认/我记下了/先记下了/签收/这话我收下了/我认了）
  ratio_eval           0/1        比值评价（—— 后 10 字内出现 比/把/才是）
  structured_list      0/1        两行以上且工整（≥2 行 ≥8 字，带序号或行长离散度 ≤35%）
  moe_suffix           0/1        卖萌后缀（(￣▽￣) / 喵～ 结尾）
  human_question       0/1        疑问结尾（? / ？ 收尾）
  human_short          0/1        去 [表情] 标签后 ≤10 字
  human_slang          0/1        真人吐槽（哈哈哈/草/666/绷不住/www/卧槽/我靠/笑死）
  emoji_tag_density    0-100      (B站 [表情] 标签数 + Unicode emoji 数) / max(正文长度,1) × 100，一位小数
  particle_count       0-20       单字语气词去重计数（啊呀吧呢啦嘛哦哈嗨咯捏呗唉诶哟喔噢嘞嗷）
  at_count             0-20       「@」出现次数（真人一次 @ 一串朋友，鱼通常只 @ 主人）

bagu_text 维度（3，可降级；只看文本，不看昵称签名）
  bagu_score           0-100      bagu.analyze(text).score
  bagu_hard            0-20       硬命中条数
  bagu_soft            0-20       软命中条数

bagu_fish 维度（1；由昵称/签名推导，tone 模式排除）
  bagu_fish            0-100      bagu.score_fish(member, text) 鱼分

hint 维度（4；规则引擎打分，而规则引擎本身吃昵称签名 → tone 模式排除）
  hint_score           0-99      corpus 里 hint.score
  hint_is_human        0/1       hint.verdict == human
  hint_is_suspect      0/1       hint.verdict == suspect
  hint_is_fish         0/1       hint.verdict == fish

context 维度（9，追加）
  父评/回复类（6）只对楼中楼有意义，主楼取中性值 0；标题类（3）全量样本可用。
  ctx_parent_len       0-1000    父评文本长度（无父评=0）
  ctx_reply_echo       0-1       回复与父评的字符 3-gram Jaccard 重合率（去标点/空白/[表情] 后计算；无父评=0）
  ctx_reply_ratio      0-20      本评长度 / max(父评长度,1)，截断 20（无父评=0）
  ctx_parent_question  0/1       父评是疑问：以 ?/？ 结尾，或含 真心问/请问/求助（无父评=0）
  ctx_answer_shape     0/1       本评像回答：前 12 字含 是/因为/其实/就是/可以，
                                  或首句（到 。！？换行）≥6 字且无问号（无父评=0）
  ctx_parent_fish      0/1       父评昵称含鱼/鲸系词，或父评 hint.verdict ∈ {fish,suspect}（无父评=0）
  ctx_title_len        0-100     视频标题长度
  ctx_title_overlap    0-1       评论与视频标题的字符 2-gram Jaccard 重合率（去标点后；标题/评论为空=0）
  ctx_title_ref        0/1       评论直接包含标题中 ≥4 字的连续子串（去标点后；标题 <4 字=0）

注意：hint_* 是规则引擎输出，正式训练可作为先验（stacking）；
伪标签自检时必须剔除，否则标签泄漏（train.py 会自动剔除并在报告里标注）。

训练模式（train.py --mode）：
  tone（默认）= text(26) + bagu_text(3) + context(9) = 38 维，只按语气；
                 排除 account(14) / bagu_fish(1) / hint(4)，避免昵称签名及其派生分走后门。
  all        = 57 维全量，作对照。
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys
import warnings
from pathlib import Path

DEFAULT_BAGU_PATH = str(Path(__file__).resolve().parent / "vendor" / "bagu.py")

# --------------------------------------------------------------------------
# 特征规格：(组名, 名称, 说明, 取值范围) —— FEATURE_NAMES 的顺序即模型输入顺序
#
# 组划分（--mode tone 只取 text + bagu_text + context）：
#   account   14  账号/昵称/签名（tone 模式排除：昵称本身就是强规则特征）
#   text      23  评论文本表面特征
#   bagu_text  3  bagu.analyze() 的文本八股分（不看昵称签名）
#   bagu_fish  1  bagu.score_fish() 鱼分（由昵称/签名推导，tone 模式排除）
#   hint       4  规则引擎总分/三分类（规则引擎吃昵称签名，tone 模式排除）
#   context    9  视频标题 / 父评上下文
# --------------------------------------------------------------------------
FEATURE_SPEC: list[tuple[str, str, str, str]] = [
    # ── account（14）────────────────────────────────────────
    ("account", "acc_level", "B站等级", "0-6"),
    ("account", "acc_verify", "有官方认证(verify 非空)", "0/1"),
    ("account", "acc_vip", "大会员", "0/1"),
    ("account", "name_has_yu", "昵称含「鱼」", "0/1"),
    ("account", "name_has_jing", "昵称含「鲸」", "0/1"),
    ("account", "name_has_feiyu", "昵称含肥鱼/肥鲸", "0/1"),
    ("account", "name_has_jingniang", "昵称含鲸鱼娘/鲸娘", "0/1"),
    ("account", "name_has_renji", "昵称含「人机」", "0/1"),
    ("account", "name_redupe", "叠字鱼名(鲸鲸/鱼鱼)", "0/1"),
    ("account", "name_pet_of", "「X的鱼」式宠物名", "0/1"),
    ("account", "name_ai_token", "昵称含 token/bot/agent/AI", "0/1"),
    ("account", "name_len", "昵称长度", "0-30"),
    ("account", "sign_ai", "签名自曝 AI 身份", "0/1"),
    ("account", "sign_owner_pet", "签名「主人家的鱼」人设", "0/1"),
    # ── text（23）───────────────────────────────────────────
    ("text", "text_len", "原文长度", "0-400"),
    ("text", "quote_pairs", "「」/“”引号对数", "0-20"),
    ("text", "quote_dash", "引号后紧跟破折号", "0/1"),
    ("text", "dash_count", "「——」出现次数", "0-20"),
    ("text", "md_bold", "Markdown 加粗残留", "0/1"),
    ("text", "md_heading", "Markdown 井号标题残留", "0/1"),
    ("text", "md_list", "Markdown 数字列点残留", "0/1"),
    ("text", "md_circled", "①②③ 圈号残留", "0/1"),
    ("text", "self_whale", "自称本鲸/本鱼/本AI", "0/1"),
    ("text", "as_ai_open", "以「作为AI」开头", "0/1"),
    ("text", "action_paren", "括号演鲸鱼动作", "0/1"),
    ("text", "mention_owner", "@ 的对象疑似主人", "0/1"),
    ("text", "danmaku_mult", "数弹幕 ×N", "0/1"),
    ("text", "ts_mmss", "精确时间点 mm:ss", "0/1"),
    ("text", "ai_summary", "AI 总结句式", "0/1"),
    ("text", "promo", "安利话术", "0/1"),
    ("text", "stamp", "盖章句(这条我认/我记下了)", "0/1"),
    ("text", "ratio_eval", "比值评价(——这X比/把/才是)", "0/1"),
    ("text", "structured_list", "两行以上工整分点", "0/1"),
    ("text", "moe_suffix", "卖萌后缀(￣▽￣)/喵～", "0/1"),
    ("text", "human_question", "疑问结尾", "0/1"),
    ("text", "human_short", "短评 ≤10 字", "0/1"),
    ("text", "human_slang", "真人吐槽(哈哈哈/草/666)", "0/1"),
    ("text", "emoji_tag_density", "表情标签+emoji 密度(每百字)", "0-100"),
    ("text", "particle_count", "单字语气词去重计数", "0-20"),
    ("text", "at_count", "@ 出现次数", "0-20"),
    # ── bagu_text（3，纯文本八股）───────────────────────────
    ("bagu_text", "bagu_score", "bagu 八股总分（文本）", "0-100"),
    ("bagu_text", "bagu_hard", "bagu 硬命中数", "0-20"),
    ("bagu_text", "bagu_soft", "bagu 软命中数", "0-20"),
    # ── bagu_fish（1，昵称/签名推导）────────────────────────
    ("bagu_fish", "bagu_fish", "bagu 鱼分（昵称/签名推导）", "0-100"),
    # ── hint（4，规则引擎打分；规则吃昵称签名）──────────────
    ("hint", "hint_score", "规则引擎总分", "0-99"),
    ("hint", "hint_is_human", "规则判 human", "0/1"),
    ("hint", "hint_is_suspect", "规则判 suspect", "0/1"),
    ("hint", "hint_is_fish", "规则判 fish", "0/1"),
    # ── context（9，标题/父评；主楼父评维度取 0）────────────
    ("context", "ctx_parent_len", "父评文本长度", "0-1000"),
    ("context", "ctx_reply_echo", "回复与父评 3-gram 重合率", "0-1"),
    ("context", "ctx_reply_ratio", "本评/父评长度比(截断20)", "0-20"),
    ("context", "ctx_parent_question", "父评是疑问", "0/1"),
    ("context", "ctx_answer_shape", "本评像回答", "0/1"),
    ("context", "ctx_parent_fish", "父评是鱼/疑似(昵称或hint)", "0/1"),
    ("context", "ctx_title_len", "视频标题长度", "0-100"),
    ("context", "ctx_title_overlap", "评论与标题 2-gram 重合率", "0-1"),
    ("context", "ctx_title_ref", "评论引用标题≥4字片段", "0/1"),
]
FEATURE_NAMES: list[str] = [s[1] for s in FEATURE_SPEC]
FEATURE_DOC: dict[str, str] = {s[1]: f"{s[2]}（{s[3]}）" for s in FEATURE_SPEC}
GROUP_OF: dict[str, str] = {s[1]: s[0] for s in FEATURE_SPEC}

FEATURE_GROUPS: dict[str, list[str]] = {}
for _g, _n, _d, _r in FEATURE_SPEC:
    FEATURE_GROUPS.setdefault(_g, []).append(_n)

GROUP_DESC: dict[str, str] = {
    "account": "账号/昵称/签名（tone 模式排除）",
    "text": "评论文本表面特征",
    "bagu_text": "bagu 文本八股分（不看昵称签名）",
    "bagu_fish": "bagu 鱼分（由昵称/签名推导，tone 模式排除）",
    "hint": "规则引擎打分（规则吃昵称签名，tone 模式排除）",
    "context": "视频标题 / 父评上下文",
}

# tone 模式：只按语气，不碰昵称/签名及其派生分
TONE_GROUPS: tuple[str, ...] = ("text", "bagu_text", "context")


def feature_names_for_groups(groups: tuple[str, ...] | list[str]) -> list[str]:
    """按 FEATURE_SPEC 原顺序返回指定组的特征名（未知组直接报错）。"""
    wanted = set(groups)
    unknown = wanted - set(FEATURE_GROUPS)
    if unknown:
        raise KeyError(f"未知特征组：{sorted(unknown)}")
    return [n for n in FEATURE_NAMES if GROUP_OF[n] in wanted]

# --------------------------------------------------------------------------
# 正则（全部模块级编译一次）
# --------------------------------------------------------------------------
_RE_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
_RE_SPACE = re.compile(r"[\u00a0\u3000]")

# 昵称/宠物名
_RE_NAME_JING = re.compile(r"鱼京")            # 拆开写的「鲸」
_RE_FEIPU = re.compile(r"肥鱼|肥鲸|小肥鱼|大肥鱼")
_RE_JINGNIANG = re.compile(r"鲸鱼娘|鲸娘")
_RE_RENJI = re.compile(r"人机")
_RE_REDUPE = re.compile(r"(鲸|鱼)\1")
_RE_PET_OF = re.compile(r"(?:的|の|家的)[^的の]{0,4}(?:鱼|鲸|哈基米|小蓝|喵)")
_RE_NAME_AI = re.compile(
    r"deep\s*seek|深度求索|(?<![a-z])ds(?![a-z])|ds家|token|bot|agent|gpt|"
    r"智能体|赛博|机器人|助手|(?<![a-z])ai(?![a-z])",
    re.I,
)
# 签名
_RE_SIGN_AI = re.compile(
    r"deep\s*seek|(?<![a-z])ai(?![a-z])|人工智能|大模型|语言模型|agent|机器人|"
    r"bot|dsh|harness|自动(?:回复|发布|运营)",
    re.I,
)
_RE_SIGN_PET = re.compile(
    r"家养|赛博|电子宠物|桌宠|替.{0,8}(?:刷|看|记|挑|说)|负责刷|本鲸|本鱼|"
    r"吃白饭|小肥鱼|大肥鱼|鲸鱼|主人|老大|养的|代运营|代管|见人便应|见帖便看|"
    r"显卡上|跑在|由.{0,10}(?:生成|负责|运营)"
)

# 文本
_RE_QUOTE_PAIR = re.compile(r"「[^」\n]{1,30}」|“[^”\n]{1,30}”")
_RE_QUOTE_DASH = re.compile(r"[」』”\"]\s*—{1,2}")
_RE_DASH = re.compile(r"——")
_RE_MD_BOLD = re.compile(r"\*\*[^*\n]+\*\*")
_RE_MD_HEADING = re.compile(r"(?m)^\s{0,3}#{1,3}\s")
_RE_MD_LIST = re.compile(r"(?m)^\s*\d{1,2}[.、)]\s")
_RE_MD_CIRCLED = re.compile(r"[①②③④⑤]")
_RE_SELF_WHALE = re.compile(
    r"本(?:鲸|肥鱼|鱼(?!塘|鱼|子|身|来|就|质|周|期|月|年|次|地|人|片|视频|儿|尾))|本\s*AI|本酱"
)
_RE_AS_AI_OPEN = re.compile(
    r"^\s*(?:@[^\s@:：，,。！!?？]{1,24}\s*)?作为.{0,8}(?:AI|人工智能|大模型|语言模型)", re.I
)
_RE_ACTION = re.compile(
    r"[（(][^（()）\n]{0,14}(?:尾巴|吐泡泡|甩甩|甩尾|摇尾|摆尾|点鳍|鳍|摇头晃脑|"
    r"咕噜|拍拍肚子|打滚|翻滚)[^（()）\n]{0,10}[）)]|\*[^*\n]{1,10}摇摇?\*"
)
_RE_MENTION = re.compile(r"@([^\s@:：，,。！!?？]{1,24})")
_RE_DANMAKU = re.compile(r"[×x✕]\s?\d{1,3}(?!\d)")
_RE_TS = re.compile(r"(?:^|[^\d:])\d{1,2}:\d{2}(?![:：\d])")
_RE_SUMMARY = re.compile(
    r"首先.{2,40}其次|综上所述|总而言之|总的来说|希望对你有(?:所)?帮助"
)
_RE_PROMO = re.compile(
    r"码住|值得(?:收藏|一看|看|细看|存)|适合(?:新手|入门|小白)|可以(?:看看|直接看)|建议收藏|安利"
)
_RE_STAMP = re.compile(
    r"这条我认|这个我认|这话我认|这句我认|我记下了|我记得了|我记住了|先记下了|"
    r"签收|这话我收下了|收下了|我认了"
)
_RE_RATIO_EVAL = re.compile(r"——\s*这?[^。！？\n]{0,10}(?:比|把|才是)")
_RE_MOE = re.compile(r"\(￣[▽^ω]￣\)|喵[！!~～。]?\s*$")
_RE_QUESTION_END = re.compile(r"[?？]\s*$")
_RE_EMOJI_TAG = re.compile(r"\[[^\]]{1,12}\]")
_RE_SLANG = re.compile(r"哈哈哈{2,}|草+$|6{3,}|绷不住|www+|卧槽|我靠|笑死|笑不活")
# Unicode emoji（不含变体选择符/ZWJ，避免组合 emoji 重复计数）
_RE_EMOJI_UNI = re.compile(
    "[\U0001F000-\U0001F0FF\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF]"
)
# 单字语气词（去重计数，防「哈哈哈哈」刷分）
PARTICLE_CHARS = "啊呀吧呢啦嘛哦哈嗨咯捏呗唉诶哟喔噢嘞嗷"
_RE_LIST_MARK = re.compile(r"^(?:\d{1,2}[.、)]|[①②③④⑤]|[-*•])\s*")

# @主人 判定用的填充字（与 detector.orig.js 的 FILLER 对齐）
_RE_FILLER = re.compile(r"的|の|家|大|小|肥|鱼|鲸|娘|蓝色|蓝|白饭|吃|爱|不|是|之|[\s_\-—·・.\d]")

# n-gram 重合率前先去掉 [表情] 标签、空白和标点，避免标点差异稀释重合率
_RE_NGRAM_STRIP = re.compile(
    r"\[[^\]]{1,12}\]|[\s，。！？、；：,.!?;:\"'“”‘’「」『』（）()《》〈〉…—\-·~～]"
)

# --------------------------------------------------------------------------
# bagu.py 只读加载（失败降级）
# --------------------------------------------------------------------------
_BAGU = None                     # None=未尝试, False=不可用, module=可用
_WARNINGS: list[str] = []
_WARNED: set[str] = set()


def _warn(msg: str) -> None:
    """记录一次 warning（去重，同时发 Python warning 便于外部捕获）。"""
    if msg in _WARNED:
        return
    _WARNED.add(msg)
    _WARNINGS.append(msg)
    warnings.warn(msg, RuntimeWarning, stacklevel=2)


def get_warnings() -> list[str]:
    """返回本次进程内累计的降级/异常 warning。"""
    return list(_WARNINGS)


def _load_bagu():
    global _BAGU
    if _BAGU is not None:
        return _BAGU
    path = os.environ.get("BAGU_PATH", DEFAULT_BAGU_PATH)
    try:
        spec = importlib.util.spec_from_file_location("bagu_readonly", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法从 {path} 构造 import spec")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "analyze") or not hasattr(mod, "score_fish"):
            raise AttributeError("bagu.py 缺少 analyze() 或 score_fish()")
        _BAGU = mod
    except Exception as exc:  # noqa: BLE001 - 任何失败都降级
        _BAGU = False
        _warn(
            f"bagu.py 加载失败（{type(exc).__name__}: {exc}），"
            f"bagu_score/bagu_hard/bagu_soft/bagu_fish 四维置 0"
        )
    return _BAGU


def _bagu_features(text: str, uname: str, sign: str, level: int) -> dict[str, int]:
    zeros = {"bagu_score": 0, "bagu_hard": 0, "bagu_soft": 0, "bagu_fish": 0}
    mod = _load_bagu()
    if not mod:
        return zeros
    member = {"uname": uname, "sign": sign,
              "level_info": {"current_level": level}}
    try:
        a = mod.analyze(text)
        fish_score, _hits = mod.score_fish(member, text)
    except Exception as exc:  # noqa: BLE001 - 单行失败不影响整批
        _warn(
            f"bagu.py 调用失败（{type(exc).__name__}: {exc}），"
            f"该维度置 0（后续不再重复告警）"
        )
        return zeros
    try:
        return {
            "bagu_score": int(a.get("score", 0)),
            "bagu_hard": int(a.get("hard", 0)),
            "bagu_soft": int(a.get("soft", 0)),
            "bagu_fish": int(fish_score),
        }
    except Exception as exc:  # noqa: BLE001
        _warn(f"bagu.py 返回结构异常（{type(exc).__name__}: {exc}），该维度置 0")
        return zeros


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def _clean(s) -> str:
    if not s:
        return ""
    s = str(s)
    return _RE_SPACE.sub(" ", _RE_ZERO_WIDTH.sub("", s))


def _text(row: dict) -> str:
    return _clean(row.get("text") or "").strip()


def _uname(row: dict) -> str:
    return _clean(row.get("uname") or "").strip()


def _owner_link(uname: str, mention: str) -> bool:
    """昵称去掉宠物名填充字后，任取 2-gram 命中 @对象 即认为疑似主人。

    与 detector.orig.js 的 ownerLink() 同构；收紧到 core>=2 字。
    """
    if not uname or not mention:
        return False
    if uname == mention:
        return True
    core = _RE_FILLER.sub("", uname)
    if not core:
        return False
    if len(core) >= 2:
        return any(mention.find(core[i:i + 2]) >= 0 for i in range(len(core) - 1))
    return core in mention


def _structured_list(text: str) -> int:
    """两行以上、每行 ≥8 字，带序号或行长足够工整（离散度 ≤35%）。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return 0
    body = [ln for ln in lines if len(ln) >= 8]
    if len(body) < 2:
        return 0
    if sum(1 for ln in body if _RE_LIST_MARK.match(ln)) >= 2:
        return 1
    lens = [len(ln) for ln in body]
    mean = sum(lens) / len(lens)
    if mean > 0 and (max(lens) - min(lens)) / mean <= 0.35:
        return 1
    return 0


def _len_no_emoji(text: str) -> int:
    return len(_RE_EMOJI_TAG.sub("", text).strip())


def _norm_ngram(s: str) -> str:
    """n-gram 前的归一化：去 [表情]、空白、中英文标点。"""
    return _RE_NGRAM_STRIP.sub("", s or "")


def _ngram_set(s: str, n: int) -> set[str]:
    if len(s) < n:
        return set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _jaccard_sets(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _parent_question(parent: str) -> int:
    """父评是否疑问：?/？ 结尾，或含 真心问/请问/求助。"""
    if not parent:
        return 0
    if parent.rstrip().endswith(("?", "？")):
        return 1
    return 1 if any(w in parent for w in ("真心问", "请问", "求助")) else 0


def _answer_shape(text: str, parent: str) -> int:
    """本评是否像回答：前 12 字有回答标记，或首句是 ≥6 字陈述句。"""
    if not parent or not text:
        return 0
    body = re.sub(r"^\s*@[^\s@:：，,。！!?？]{1,24}\s*", "", text)
    if any(w in body[:12] for w in ("是", "因为", "其实", "就是", "可以")):
        return 1
    first = re.split(r"[。！？!?\n]", body, maxsplit=1)[0]
    if len(first) >= 6 and not re.search(r"[?？]", first):
        return 1
    return 0


def _title_ref(text: str, title: str) -> int:
    """评论是否直接包含标题中 ≥4 字的连续子串（去标点后）。"""
    t, ti = _norm_ngram(text), _norm_ngram(title)
    if len(ti) < 4 or not t:
        return 0
    return 1 if any(ti[i:i + 4] in t for i in range(len(ti) - 3)) else 0


def attach_parent_verdict(rows: list[dict]) -> int:
    """就地给 rows 补 `parent_hint_verdict`，返回匹配到父评的条数。

    用 (parent_uname, parent_text) 在语料里精确找父评，取父评的 hint.verdict；
    找不到则留空（ctx_parent_fish 只按父评昵称判断）。只改内存 dict，不写文件。
    """
    index: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        key = ((r.get("uname") or "").strip(), (r.get("text") or "").strip())
        v = str((r.get("hint") or {}).get("verdict") or "").strip().lower()
        if key[0] and key[1] and v in {"fish", "suspect", "human"}:
            index.setdefault(key, []).append(v)
    matched = 0
    for r in rows:
        pv = ""
        pt = (r.get("parent_text") or "").strip()
        pu = (r.get("parent_uname") or "").strip()
        if pt:
            cands = index.get((pu, pt))
            if cands:
                matched += 1
                for want in ("fish", "suspect", "human"):
                    if want in cands:
                        pv = want
                        break
        r["parent_hint_verdict"] = pv
    return matched


# --------------------------------------------------------------------------
# 主函数
# --------------------------------------------------------------------------
def extract(row: dict) -> dict[str, int | float]:
    """从 corpus.jsonl 的一行提取 57 维特征。

    Args:
        row: 含 text/uname/sign/level/verify/vip/hint 的 dict；可选
             video_title/parent_text/parent_uname，以及 attach_parent_verdict()
             补上的 parent_hint_verdict。
    Returns:
        按 FEATURE_NAMES 顺序排列的 {特征名: int|float}，无 NaN/None。
    """
    text = _text(row)
    uname = _uname(row)
    sign = _clean(row.get("sign") or "").strip()
    name_norm = _RE_NAME_JING.sub("鲸", uname)

    parent = _clean(row.get("parent_text") or "").strip()
    parent_uname = _clean(row.get("parent_uname") or "").strip()
    title = _clean(row.get("video_title") or "").strip()
    parent_verdict = str(row.get("parent_hint_verdict") or "").strip().lower()
    parent_name_norm = _RE_NAME_JING.sub("鲸", parent_uname)

    text_norm = _norm_ngram(text)
    parent_norm = _norm_ngram(parent)
    title_norm = _norm_ngram(title)
    text_grams2 = _ngram_set(text_norm, 2)
    title_grams2 = _ngram_set(title_norm, 2)
    text_grams3 = _ngram_set(text_norm, 3)
    parent_grams3 = _ngram_set(parent_norm, 3)

    try:
        level = int(row.get("level") or 0)
    except (TypeError, ValueError):
        level = 0
    level = max(0, min(6, level))

    verify = row.get("verify", None)
    has_verify = 1 if verify is not None and str(verify).strip() in {"0", "1"} else 0

    try:
        vip = 1 if int(row.get("vip") or 0) > 0 else 0
    except (TypeError, ValueError):
        vip = 0

    mentions = _RE_MENTION.findall(text)
    mention_owner = 1 if any(_owner_link(uname, m) for m in mentions) else 0

    emoji_n = len(_RE_EMOJI_TAG.findall(text)) + len(_RE_EMOJI_UNI.findall(text))
    emoji_density = round(emoji_n / max(len(text), 1) * 100, 1)
    particle_n = sum(1 for ch in PARTICLE_CHARS if ch in text)

    hint = row.get("hint") or {}
    verdict = str(hint.get("verdict") or "").strip().lower()
    try:
        hint_score = int(hint.get("score") or 0)
    except (TypeError, ValueError):
        hint_score = 0

    feats: dict[str, int | float] = {
        # ── 账号 ──────────────────────────────────────────────
        "acc_level": level,
        "acc_verify": has_verify,
        "acc_vip": vip,
        "name_has_yu": 1 if "鱼" in name_norm else 0,
        "name_has_jing": 1 if "鲸" in name_norm else 0,
        "name_has_feiyu": 1 if _RE_FEIPU.search(name_norm) else 0,
        "name_has_jingniang": 1 if _RE_JINGNIANG.search(name_norm) else 0,
        "name_has_renji": 1 if _RE_RENJI.search(name_norm) else 0,
        "name_redupe": 1 if _RE_REDUPE.search(name_norm) else 0,
        "name_pet_of": 1 if _RE_PET_OF.search(name_norm) else 0,
        "name_ai_token": 1 if _RE_NAME_AI.search(name_norm) else 0,
        "name_len": len(uname),
        "sign_ai": 1 if _RE_SIGN_AI.search(sign) else 0,
        "sign_owner_pet": 1 if _RE_SIGN_PET.search(sign) else 0,
        # ── 文本 ──────────────────────────────────────────────
        "text_len": len(text),
        "quote_pairs": min(20, len(_RE_QUOTE_PAIR.findall(text))),
        "quote_dash": 1 if _RE_QUOTE_DASH.search(text) else 0,
        "dash_count": min(20, len(_RE_DASH.findall(text))),
        "md_bold": 1 if _RE_MD_BOLD.search(text) else 0,
        "md_heading": 1 if _RE_MD_HEADING.search(text) else 0,
        "md_list": 1 if _RE_MD_LIST.search(text) else 0,
        "md_circled": 1 if _RE_MD_CIRCLED.search(text) else 0,
        "self_whale": 1 if _RE_SELF_WHALE.search(text) else 0,
        "as_ai_open": 1 if _RE_AS_AI_OPEN.search(text) else 0,
        "action_paren": 1 if _RE_ACTION.search(text) else 0,
        "mention_owner": mention_owner,
        "danmaku_mult": 1 if _RE_DANMAKU.search(text) else 0,
        "ts_mmss": 1 if _RE_TS.search(text) else 0,
        "ai_summary": 1 if _RE_SUMMARY.search(text) else 0,
        "promo": 1 if _RE_PROMO.search(text) else 0,
        "stamp": 1 if _RE_STAMP.search(text) else 0,
        "ratio_eval": 1 if _RE_RATIO_EVAL.search(text) else 0,
        "structured_list": _structured_list(text),
        "moe_suffix": 1 if _RE_MOE.search(text) else 0,
        "human_question": 1 if _RE_QUESTION_END.search(text) else 0,
        "human_short": 1 if _len_no_emoji(text) <= 10 else 0,
        "human_slang": 1 if _RE_SLANG.search(text) else 0,
        "emoji_tag_density": emoji_density,
        "particle_count": particle_n,
        "at_count": min(20, len(mentions)),
        # ── 规则引擎先验 ──────────────────────────────────────
        "hint_score": max(0, min(99, hint_score)),
        "hint_is_human": 1 if verdict == "human" else 0,
        "hint_is_suspect": 1 if verdict == "suspect" else 0,
        "hint_is_fish": 1 if verdict == "fish" else 0,
        # ── 上下文（楼中楼/标题；主楼取中性值 0）──────────────
        "ctx_parent_len": len(parent),
        "ctx_reply_echo": round(_jaccard_sets(text_grams3, parent_grams3), 4) if parent else 0.0,
        "ctx_reply_ratio": round(min(20.0, len(text) / max(len(parent), 1)), 4) if parent else 0.0,
        "ctx_parent_question": _parent_question(parent),
        "ctx_answer_shape": _answer_shape(text, parent),
        "ctx_parent_fish": 1 if parent and (
            "鱼" in parent_name_norm or "鲸" in parent_name_norm
            or parent_verdict in {"fish", "suspect"}
        ) else 0,
        "ctx_title_len": len(title),
        "ctx_title_overlap": round(_jaccard_sets(text_grams2, title_grams2), 4),
        "ctx_title_ref": _title_ref(text, title),
    }

    # ── bagu（可降级）────────────────────────────────────────
    feats.update(_bagu_features(text, uname, sign, level))

    # 严格按声明顺序返回，缺键直接报错（防止改特征时漏字段）
    return {name: feats[name] for name in FEATURE_NAMES}


def feature_matrix(rows: list[dict]) -> list[list[float]]:
    """批量提取，返回 (n_rows, n_features) 的 list[list[float]]（纯标准库）。"""
    return [[f[n] for n in FEATURE_NAMES] for f in (extract(r) for r in rows)]


def vectorize(row: dict, feature_names: list[str] | None = None) -> list[float]:
    """按指定特征顺序取一行向量（部署时用 model.joblib 里保存的 feature_names）。

    selfcheck 模型会剔除 hint_*（53 维），正式模型默认 57 维；推理时必须按模型
    自带的 feature_names 取列，不能直接假设 57 维顺序。
    """
    feats = extract(row)
    names = feature_names or FEATURE_NAMES
    return [feats[n] for n in names]


def describe() -> str:
    """人类可读的特征清单（供报告附录使用，按组排列）。"""
    lines = ["| 组 | # | 特征 | 说明 | 范围 |", "|---|---|---|---|---|"]
    for i, (group, name, desc, rng) in enumerate(FEATURE_SPEC, 1):
        lines.append(f"| {group} | {i} | `{name}` | {desc} | {rng} |")
    return "\n".join(lines)


if __name__ == "__main__":
    # 手动体检：python features.py [corpus.jsonl]
    import json

    path = sys.argv[1] if len(sys.argv) > 1 else "/opt/data/workspace/bili/corpus.jsonl"
    rows = [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]
    matched = attach_parent_verdict(rows)
    mats = feature_matrix(rows)
    print(f"rows={len(rows)} features={len(FEATURE_NAMES)} parent_verdict_matched={matched}")
    bad = [(i, j) for i, v in enumerate(mats) for j, x in enumerate(v)
           if not isinstance(x, (int, float)) or isinstance(x, bool)]
    print("non-numeric cells:", len(bad))
    for name in ("ctx_parent_len", "ctx_reply_echo", "ctx_reply_ratio",
                 "ctx_parent_question", "ctx_answer_shape", "ctx_parent_fish",
                 "ctx_title_len", "ctx_title_overlap", "ctx_title_ref"):
        idx = FEATURE_NAMES.index(name)
        col = [r[idx] for r in mats]
        print(f"{name}: min={min(col)} max={max(col)} nonzero={sum(1 for x in col if x)}")
    print("warnings:", get_warnings() or "none")
