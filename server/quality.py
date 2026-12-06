"""
搜索结果质量评估 —— 把「静默降级」变成可命名的信号。

背景
----
必应被限流时的行为不是返回 429，而是 HTTP 200 + 与查询无关的内容。
生态里至少有四处独立记录了这个现象：

- 本项目所参考的上游 bing-cn-mcp issue #4「bing升级反爬了，搜索结果文不对题」，
  2026-01 提出，至今 open，零回复。
- SearXNG issue #4964「bing: results are often unrelevant to the search query」，
  25 条评论，2026-12 仍在复现；维护者的答复是「换 AOL 引擎」。
- SearXNG issue #6358：qwant 同样「静默返回伪造结果，比拒绝访问更糟」。
- openserp 源码注释自己写明：Engines can return ... unrelated results.

没有任何一个实现去检测它。本模块补的就是这一层。

立场：报告，不拦截
------------------
- 测得的原始信号（相关性覆盖度、分页产出）总是完整给出；
- 只有证据足够强时才把 degraded 置 true；
- 判不准就置 None 并给出 reason —— 不假装知道。

三条信号
--------
1. relevance  ：查询词在结果语料里的覆盖度。降级结果的典型特征是
                「条数正常、内容完全无关」，覆盖度接近 0。
2. pagination ：请求了 N 页，但第 k 页（k < N）没有产出任何新 URL。
                说明「下一页」被静默吞掉了。
3. canary     ：怀疑降级时，用一条已知稳定的对照查询再搜一次。
                - 对照也坏了 → 整个引擎/IP 被降级（engine_degraded）
                - 对照正常   → 是这个查询本身冷门（query_niche）
                这是唯一能区分「查得偏」和「被封了」的手段。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# 少于这个条数不做相关性判断：样本太小，判定没有意义
MIN_RESULTS_FOR_JUDGMENT = 3

# 覆盖度低于此值视为可疑。刻意放宽——宁可漏报，不要误报。
# 语义匹配会让正常结果也缺几个词，阈值定太高会把好结果打成降级。
COVERAGE_LOW = 0.34

# 零覆盖结果的占比达到此值即判可疑。
# 校准依据（2026-12-06 真实样本 + 构造样本实测）：
#   健康真实基线 10 条 → 1 条零覆盖 = 10%
#   降级样本     4 条 → 4 条零覆盖 = 100%
# 取 0.6 落在两者中间，两侧都有充足余量。
# 这条信号补的是聚合覆盖度的盲区：10 条里 1 条相关 + 9 条垃圾时，
# 聚合覆盖度仍可能是满分（拼成一个语料，一条命中就算命中），
# 但零覆盖占比会到 0.9，直接暴露。
NOISE_HIGH = 0.6

# 中文长词的 bigram 命中比例（「常州大学」允许「常州」「大学」命中而「州大」不命中）
CJK_BIGRAM_RATIO = 0.6

# 金丝雀对照查询：结果中必须出现 python.org
CANARY_QUERY = "python programming language"
CANARY_MUST_CONTAIN = "python.org"

# 分隔符只收「绝不可能出现在有效 token 内部」的字符。
# 刻意不含 . : - _ / @ —— 它们出现在域名(cczu.edu.cn)、
# 操作符(site:)、复合词里，拆了反而破坏语义。
_SEP_RE = re.compile(r"[\s　,，、。;；!！?？()（）\[\]【】《》「」『』“”\"]+")
_OPERATOR_RE = re.compile(
    r"^(site|filetype|intitle|inurl|intext|locale|location|lang)[:：]", re.IGNORECASE
)
_TRIM = "\"'()[]{}<>，。,.;；:：、"


def _is_cjk(ch: str) -> bool:
    return "一" <= ch <= "鿿"


def _is_weak(term: str) -> bool:
    """弱信号词不参与覆盖度计算。

    - 纯数字：「2026」在任何一段无关文本里都可能出现，命中了就会把垃圾结果
      抬到合格线以上。
    - 单个 ASCII 字母/数字：从 "don't" 这类词拆出来的 "t" 几乎必然命中，
      属于纯噪声。中文单字不在此列——单字查询是合法的。
    """
    if not term:
        return True
    if all(c.isdigit() for c in term):
        return True
    return len(term) == 1 and term.isascii() and term.isalnum()


def split_terms(query: str) -> list[str]:
    """把查询拆成需要被结果覆盖的词。

    - 中英文标点都当分隔符（中文查询常常没有空格）
    - 过滤 site:/filetype: 这类操作符（限制范围，不是内容要求）
    - 过滤 -词 形式的排除词（出现反而是失败信号）
    """
    terms: list[str] = []
    for tok in _SEP_RE.split((query or "").strip()):
        tok = tok.strip(_TRIM)
        if not tok:
            continue
        if tok.startswith("-"):
            continue
        if _OPERATOR_RE.match(tok):
            continue
        if tok not in terms:
            terms.append(tok)
    return terms


def term_present(term: str, corpus: str) -> bool:
    """判断一个词是否出现在结果语料里。

    英文/数字走子串匹配；中文长词允许 bigram 覆盖，
    因为必应会做分词和同义改写，整词缺席不代表结果无关。
    """
    t = term.lower()
    if not t:
        return False
    c = corpus.lower()
    if t in c:
        return True

    cjk = [ch for ch in t if _is_cjk(ch)]
    if len(cjk) >= 3 and len(cjk) >= len(t) * 0.6:
        grams = {t[i : i + 2] for i in range(len(t) - 1)}
        if not grams:
            return False
        hits = sum(1 for g in grams if g in c)
        return hits / len(grams) >= CJK_BIGRAM_RATIO
    return False


def relevance(query: str, results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """查询词在结果语料里的覆盖度。

    覆盖度只用强词（非纯数字）计算。全部是强词时结果最可靠；
    全是弱词则判不了，如实跳过而不是给一个虚高的分数。
    """
    results = list(results)
    terms = split_terms(query)
    strong = [t for t in terms if not _is_weak(t)]

    base = {
        "terms": terms,
        "strong_terms": strong,
        "missing": [],
        "scored_results": len(results),
    }
    if not terms:
        return {"verdict": "skipped", "reason": "no_terms", "coverage": None, **base}
    if not strong:
        return {"verdict": "skipped", "reason": "no_strong_terms", "coverage": None, **base}
    if len(results) < MIN_RESULTS_FOR_JUDGMENT:
        return {
            "verdict": "skipped",
            "reason": "too_few_results",
            "coverage": None,
            **base,
        }

    corpuses = [
        f"{r.get('title', '')} {r.get('snippet', '')}" for r in results
    ]

    # 信号一：聚合覆盖度 —— 整批结果是否在回答这个查询
    corpus = " ".join(corpuses)
    matched: list[str] = []
    missing: list[str] = []
    for t in strong:
        (matched if term_present(t, corpus) else missing).append(t)
    coverage = len(matched) / len(strong)

    # 信号二：零覆盖结果占比 —— 这批里有多少条与查询毫无交集。
    # 聚合覆盖度的盲区正是「少数相关条目把整体抬高」，
    # 所以必须单独看每一条，而不是只看并集。
    zero = sum(
        1 for c in corpuses if not any(term_present(t, c) for t in strong)
    )
    noise_ratio = zero / len(corpuses)

    suspect = coverage < COVERAGE_LOW or noise_ratio >= NOISE_HIGH
    if coverage < COVERAGE_LOW:
        why = "low_coverage"
    elif noise_ratio >= NOISE_HIGH:
        why = "mostly_unrelated"
    else:
        why = None

    return {
        "verdict": "low" if suspect else "ok",
        "reason": why,
        "coverage": round(coverage, 3),
        "noise_ratio": round(noise_ratio, 3),
        **{**base, "missing": missing},
    }


def pagination(page_yields: list[int], pages_requested: int) -> dict[str, Any]:
    """分页产出。

    两种可疑形态：
      1. 中间某页新增 0 条 —— 「下一页」被吞，翻的还是同一页
      2. 实际折出的页数少于请求页数 —— 循环提前 break 了

    第 2 种无法与「结果真的耗尽」区分，所以只进 warnings，
    不单独构成 degraded 证据。
    """
    yields = list(page_yields)
    middle_zero = any(y == 0 for y in yields[:-1])
    short = pages_requested > 1 and len(yields) < pages_requested
    return {
        "requested": pages_requested,
        "yields": yields,
        "total": sum(yields),
        "stalled": middle_zero or short,
        "stalled_reason": (
            "middle_page_empty"
            if middle_zero
            else ("fewer_pages_than_requested" if short else None)
        ),
    }


def assess(
    query: str,
    results: Iterable[dict[str, Any]],
    *,
    pages_requested: int = 1,
    page_yields: list[int] | None = None,
) -> dict[str, Any]:
    """出初步结论，并标出是否需要金丝雀复核。

    注意 degraded 与 warnings 是两件事：
      degraded —— 拿到的结果本身可不可信
      warnings —— 过程有没有异常（比如翻页被吞），但结果仍可能可用
    """
    rel = relevance(query, results)
    pag = pagination(page_yields or [], pages_requested)

    warnings: list[str] = []
    if pag["stalled"]:
        warnings.append("pagination_stalled")

    # 相关性判不出来、同时翻页也异常 —— 值得花一次对照查询去确认
    needs_canary = rel["verdict"] == "low" or (
        rel["verdict"] == "skipped" and pag["stalled"]
    )

    return {
        "degraded": False,
        "reason": None,
        "needs_canary": needs_canary,
        "warnings": warnings,
        "signals": {"relevance": rel, "pagination": pag, "canary": {"checked": False}},
    }


def finalize(report: dict[str, Any], canary: dict[str, Any] | None = None) -> dict[str, Any]:
    """合并金丝雀结果，给最终判定。

    degraded 只有一个含义：**这批结果能不能用**。
    它不等同于「引擎坏没坏」——那是 reason 回答的问题。

      degraded=True  + reason=engine_degraded  → 引擎/出口被降级，换搜索源
      degraded=True  + reason=query_niche      → 结果与查询无关，但引擎正常，换关键词
      degraded=False                            → 结果可用
      degraded=None                             → 判不了，需自行核对

    为什么 query_niche 也算 degraded=True：真实测试里，冷门查询
    'xqzvbnmplkjhgf' 拿回的是 10 条 YouTube/腾讯视频娱乐链接。引擎没坏，
    但那批结果同样不可用。若因为「引擎正常」就放行，等于把垃圾当成可用结果
    递给 agent —— 那正是本项目要解决的问题。
    """
    out = dict(report)
    out.pop("needs_canary", None)

    signals = dict(out.get("signals") or {})
    if canary is not None:
        signals["canary"] = canary
    out["signals"] = signals

    rel = signals.get("relevance") or {}
    pag = signals.get("pagination") or {}
    canary_ok = (canary or {}).get("ok")

    if canary_ok is False:
        # 对照查询都拿不到它必然该有的结果 —— 引擎/出口 IP 被降级，
        # 与本查询冷门与否无关。这条证据优先级最高。
        out["degraded"] = True
        out["reason"] = "engine_degraded"
    elif rel.get("verdict") == "low":
        # 相关性低：结果本身不可用。引擎是否正常只决定下一步怎么补救。
        out["degraded"] = True
        out["reason"] = "query_niche" if canary_ok is True else "low_relevance_unverified"
    elif rel.get("verdict") == "skipped" and pag.get("stalled"):
        # 条数太少判不了相关性，翻页又异常 —— 有可疑，但不足以定性
        out["degraded"] = None
        out["reason"] = "pagination_stalled_unverified"
    else:
        out["degraded"] = False
        out["reason"] = None

    return out


def guidance(quality: dict[str, Any]) -> str | None:
    """把判定翻译成一句可直接执行的话。

    按 reason 分支而不是按 degraded 分支：degraded 只说「能不能用」，
    而补救动作取决于「为什么不能用」。
    放在这里而不是 main.py，是为了让这段文案能被轻量测试覆盖，
    不必为了一个字符串函数拖进 mcp / playwright 依赖。
    """
    bits: list[str] = []
    degraded = quality.get("degraded")
    reason = quality.get("reason")

    if degraded is True:
        if reason == "engine_degraded":
            bits.append(
                "必应返回的是与查询无关的内容，且对照查询同样失败，说明引擎/出口已被限流。"
                "不要基于这些结果作答；换搜索源或稍后重试。"
            )
        elif reason == "query_niche":
            bits.append(
                "这些结果与查询无关，但对照查询正常，说明引擎工作正常，是该查询本身太冷门。"
                "不要基于这些结果作答；换用更通用的关键词。"
            )
        elif reason == "low_relevance_unverified":
            bits.append(
                "结果相关性偏低，且对照查询未能执行，无法判断是引擎故障还是查询冷门。"
                "不要基于这些结果作答；换关键词重试并自行核对。"
            )
        else:
            bits.append("这批结果不可信，不要基于它们作答。")
    elif degraded is None:
        if reason == "pagination_stalled_unverified":
            bits.append(
                "结果条数过少且翻页未拿到请求的页数，无法判断结果是否完整。"
                "请自行核对，或换用更通用的关键词重试。"
            )
        else:
            bits.append("无法确认结果质量，请自行核对是否切题。")

    if "pagination_stalled" in (quality.get("warnings") or []):
        bits.append("翻页未拿到全部请求的页数，结果条数可能偏少。")

    return " ".join(bits) or None


def canary_verdict(results: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """对照查询是否拿到了它必然应该拿到的结果。

    URL 和标题都查：必应可能把结果包成 bing.com/ck/a 的跳转链，
    此时 URL 里看不到 python.org，但标题仍是目标页标题。
    """
    items = list(results)
    urls = [str(r.get("url") or "") for r in items]
    titles = [str(r.get("title") or "") for r in items]
    needle = CANARY_MUST_CONTAIN.lower()
    ok = any(needle in u.lower() for u in urls) or any(
        needle in t.lower() for t in titles
    )
    return {
        "checked": True,
        "ok": ok,
        "query": CANARY_QUERY,
        "expect": CANARY_MUST_CONTAIN,
        "got": len(urls),
    }
