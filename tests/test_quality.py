"""
quality.py 的测试。

健康基线全部来自 2026-12-06 对 mcp__bing-search__bing_search 的一次真实调用
（query="常州大学 保研 政策 2026"，10 条全为 cczu.edu.cn 域）。
降级样本是按 SearXNG #4964 / openserp 记录的真实形态构造的：
条数正常、HTTP 200、内容完全无关。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from quality import (  # noqa: E402
    CANARY_MUST_CONTAIN,
    assess,
    canary_verdict,
    finalize,
    pagination,
    relevance,
    split_terms,
    term_present,
)

# ---- 真实健康基线：2026-12-06 实测 ----
HEALTHY_QUERY = "常州大学 保研 政策 2026"
HEALTHY_RESULTS = [
    {
        "title": "关于做好常州大学2026年接收推免生工作的通知",
        "url": "https://gs.cczu.edu.cn/2025/0912/c1798a399186/page.htm",
        "snippet": "为做好我校2026年接收优秀应届本科毕业生免试攻读研究生（简称推免生）工作，现将有关事项通知如下。",
    },
    {
        "title": "学院推荐2026届本科毕业生免试攻读硕士研究生实施细则",
        "url": "https://bigdata.cczu.edu.cn/2025/0903/c22109a398354/page.htm",
        "snippet": "计算机与人工智能学院 推荐2026届本科毕业生免试攻读硕士研究生实施细则 根据《常州大学…》",
    },
    {
        "title": "首届保研！常州大学与苏州科技大学2026届保研情况公布",
        "url": "https://www.sohu.com/a/937561277_121124332",
        "snippet": "刚刚官宣江苏新增3所保研资格高校，常州大学、苏州科技大学与南京财经大学成功入选。",
    },
    {
        "title": "常州大学2026年硕士研究生招生简章",
        "url": "https://gs.cczu.edu.cn/2025/0928/c1798a400935/page.htm",
        "snippet": "报考2026年硕士研究生一律采取网上报名方式。",
    },
    {
        "title": "关于做好2026届本科毕业生推荐免试攻读硕士研究生工作的通知",
        "url": "https://cpe.cczu.edu.cn/2025/0909/c22811a398847/page.htm",
        "snippet": "根据《全国普通高等学校推荐优秀应届本科毕业生免试攻读硕士学位研究生工作管理办法》。",
    },
    {
        "title": "推免工作",
        "url": "https://wf.cczu.edu.cn/tmgz/list.htm",
        "snippet": "常州大学本科生推免申请系统操作说明 常州大学大学生竞赛组织管理及业绩核算办法。",
    },
    {
        "title": "常大〔2025〕47号 关于印发《常州大学推荐应届本科毕业生…",
        "url": "https://che.cczu.edu.cn/2025/0904/c22774a398402/page.htm",
        "snippet": "江苏省常州市武进区滆湖中路21号 常州大学科教城校区东区。",
    },
    {
        "title": "常州大学保研去向，助你精准踩中政策红利",
        "url": "https://www.gaodun.com/baoyan/1801839.html",
        "snippet": "常大推免涵盖多数全日制专业，材料、安全等学科更有直博通道。聚焦绩点突围。",
    },
    {
        "title": "关于做好2027届本科毕业生推荐免试攻读研究生工作的通知",
        "url": "https://jsjx.cczu.edu.cn/2026/0901/c21178a420879/page.htm",
        "snippet": "根据《常州大学推荐应届本科毕业生免试攻读硕士研究生实施办法》（常大〔2025〕47号）。",
    },
    {
        "title": "常州大学2026年硕士研究生招生简章",
        "url": "https://gs.cczu.edu.cn/2025/0928/c1798a400935/page.htm",
        "snippet": "网上报名日期：2025年10月16日至10月27日。",
    },
]

# ---- 降级样本：必应被限流时返回的热搜式无关内容 ----
# 形态取自 SearXNG #4964 的实际报告：「咖啡店查询返回成人站，科技新闻返回 QQ 邮箱登录页」
DEGRADED_QUERY = "常州大学 保研 政策 2026"
DEGRADED_RESULTS = [
    {
        "title": "热门股票今日行情 - 股市资讯网",
        "url": "https://example-stock.com/a/1",
        "snippet": "今日大盘震荡上行，多只个股涨停，投资者关注成交量变化。",
    },
    {
        "title": "最新彩票开奖结果查询",
        "url": "https://example-lottery.com/b/2",
        "snippet": "双色球最新一期开奖号码公布，奖池累计超过十亿元。",
    },
    {
        "title": "手机游戏排行榜前十名",
        "url": "https://example-game.com/c/3",
        "snippet": "2026年最受欢迎的手机游戏推荐，涵盖角色扮演与策略类。",
    },
    {
        "title": "家常菜谱大全 - 红烧肉的做法",
        "url": "https://example-food.com/d/4",
        "snippet": "五花肉切块焯水，加入冰糖炒糖色，小火慢炖一小时即可。",
    },
]


class TestSplitTerms(unittest.TestCase):
    def test_basic_split(self):
        self.assertEqual(split_terms("常州大学 保研 政策"), ["常州大学", "保研", "政策"])

    def test_operator_filtered(self):
        # site: 限制范围，不是内容要求，不该计入覆盖度
        self.assertEqual(split_terms("site:cczu.edu.cn 保研"), ["保研"])
        self.assertEqual(split_terms("filetype:pdf 年报"), ["年报"])

    def test_negation_filtered(self):
        # -词 是排除项，出现反而说明失败，不能当成功信号
        self.assertEqual(split_terms("保研 -广告"), ["保研"])

    def test_dedupe(self):
        self.assertEqual(split_terms("保研 保研 政策"), ["保研", "政策"])

    def test_trailing_punctuation_stripped(self):
        self.assertEqual(split_terms("保研，政策。"), ["保研", "政策"])

    def test_empty(self):
        self.assertEqual(split_terms(""), [])
        self.assertEqual(split_terms("   "), [])


class TestTermPresent(unittest.TestCase):
    def test_ascii_substring(self):
        self.assertTrue(term_present("2026", "常州大学2026年接收推免生"))
        self.assertFalse(term_present("2019", "常州大学2026年接收推免生"))

    def test_case_insensitive(self):
        self.assertTrue(term_present("Python", "learn PYTHON fast"))

    def test_cjk_exact_hit(self):
        self.assertTrue(term_present("常州大学", "常州大学 推免 通知"))

    def test_cjk_bigram_tolerance(self):
        # 必应会做分词改写，整词缺席但 bigram 覆盖够就该算命中
        self.assertTrue(term_present("常州大学", "常州 大学 推免"))

    def test_cjk_unrelated(self):
        self.assertFalse(term_present("常州大学", "股市 彩票 游戏 菜谱"))

    def test_short_term_exact_only(self):
        # 两个字的词没有 bigram 余量，只能精确
        self.assertTrue(term_present("保研", "保研政策"))
        self.assertFalse(term_present("保研", "保护研究"))


class TestRelevance(unittest.TestCase):
    def test_real_healthy_results_not_degraded(self):
        """真实基线：必须判 ok。判成 low 就是误报，会毁掉整个卖点。"""
        r = relevance(HEALTHY_QUERY, HEALTHY_RESULTS)
        self.assertEqual(r["verdict"], "ok", f"误报！missing={r['missing']}")
        self.assertEqual(r["coverage"], 1.0)

    def test_degraded_results_flagged(self):
        """无关结果必须判 low。这是核心检测能力。"""
        r = relevance(DEGRADED_QUERY, DEGRADED_RESULTS)
        self.assertEqual(r["verdict"], "low")
        self.assertEqual(r["coverage"], 0.0)

    def test_english_query_healthy(self):
        r = relevance(
            "python asyncio tutorial",
            [{"title": "Python asyncio Tutorial", "snippet": "learn asyncio step by step"}],
        )
        # 只有 1 条 < MIN_RESULTS_FOR_JUDGMENT，应跳过而非误判
        self.assertEqual(r["verdict"], "skipped")
        self.assertEqual(r["reason"], "too_few_results")

    def test_no_terms(self):
        r = relevance("", HEALTHY_RESULTS)
        self.assertEqual(r["verdict"], "skipped")
        self.assertEqual(r["reason"], "no_terms")

    def test_partial_coverage_still_ok(self):
        # 4 个词命中 3 个 = 0.75，高于阈值
        r = relevance(
            "常州大学 保研 政策 2026",
            [
                {"title": "常州大学保研政策", "snippet": "推免细则"},
                {"title": "常州大学推免", "snippet": "保研政策解读"},
                {"title": "常州大学通知", "snippet": "政策说明"},
            ],
        )
        self.assertEqual(r["verdict"], "ok")

    def test_below_threshold_triggers_low(self):
        # 4 个词只命中 1 个 = 0.25，低于 0.34
        r = relevance(
            "常州大学 保研 政策 2026",
            [
                {"title": "常州大学简介", "snippet": "学校概况"},
                {"title": "高校名单", "snippet": "教育部直属"},
                {"title": "招生信息", "snippet": "各校汇总"},
            ],
        )
        self.assertEqual(r["verdict"], "low")

    def test_one_relevant_among_junk_is_low(self):
        """聚合覆盖度的盲区：10 条里只有 1 条相关。

        把结果拼成一个语料后，那 1 条就足以让 coverage=1.0。
        只看聚合覆盖度会判 ok —— 1 条相关 + 9 条垃圾被当成可用结果，
        正是本项目要解决的问题。零覆盖占比必须能独立暴露它。
        """
        results = [{"title": "常州大学2026年保研政策", "snippet": "推免实施细则"}] + [
            {"title": f"热门股票行情{i}", "snippet": "今日大盘震荡上行"} for i in range(9)
        ]
        r = relevance("常州大学 保研 政策", results)
        self.assertEqual(r["coverage"], 1.0, "聚合覆盖度必然满分，这正是盲区")
        self.assertGreaterEqual(r["noise_ratio"], 0.6)
        self.assertEqual(r["verdict"], "low", "不能因为一条相关就放行九条垃圾")
        self.assertEqual(r["reason"], "mostly_unrelated")

    def test_healthy_baseline_not_flagged_by_noise(self):
        """真实基线里那 1 条零覆盖（讲「推免」不讲「保研」）不应触发噪声判定。

        这条断言防的是矫枉过正：同义词缺失是正常现象，
        噪声判定只该抓「整条与查询毫无交集」，不该抓「缺一个同义词」。
        """
        r = relevance(HEALTHY_QUERY, HEALTHY_RESULTS)
        self.assertLess(r["noise_ratio"], 0.6)
        self.assertEqual(r["verdict"], "ok")


class TestPagination(unittest.TestCase):
    def test_all_pages_yield(self):
        p = pagination([10, 9, 8], 3)
        self.assertFalse(p["stalled"])
        self.assertEqual(p["total"], 27)

    def test_final_page_empty_is_normal(self):
        # 最后一页为空 = 结果耗尽，正常，不是翻页失效
        p = pagination([10, 10, 0], 3)
        self.assertFalse(p["stalled"], "最后一页为空被误判成 stalled")

    def test_middle_page_empty_is_stalled(self):
        # 中间页没产出 = 「下一页」被吞了
        p = pagination([10, 0, 10], 3)
        self.assertTrue(p["stalled"])

    def test_first_page_empty_single_request(self):
        p = pagination([0], 1)
        self.assertFalse(p["stalled"], "只请求一页时不该报 stalled")

    def test_fewer_pages_than_requested(self):
        """请求了 2 页只折出 1 页：循环提前 break 了，必须报出来。

        这是原实现里最危险的一处遗漏——[10] 请求 2 页时判 False，
        正是上游那种「静默假成功」，我们批评的东西不能自己犯。
        """
        p = pagination([10], 2)
        self.assertTrue(p["stalled"])
        self.assertEqual(p["stalled_reason"], "fewer_pages_than_requested")

    def test_exactly_requested_pages_not_stalled(self):
        # 页数刚好对上，即使最后一页 0 条也不算少给
        p = pagination([10, 0], 2)
        self.assertFalse(p["stalled"])

    def test_no_pages_yielded_at_all(self):
        p = pagination([], 2)
        self.assertTrue(p["stalled"])
        self.assertEqual(p["total"], 0)


class TestAssessAndFinalize(unittest.TestCase):
    def test_healthy_no_canary_needed(self):
        a = assess(HEALTHY_QUERY, HEALTHY_RESULTS, pages_requested=1, page_yields=[10])
        self.assertFalse(a["needs_canary"])
        f = finalize(a)
        self.assertIs(f["degraded"], False)
        self.assertIsNone(f["reason"])

    def test_degraded_without_canary_does_not_blame_engine(self):
        """没做对照，就不能断言是引擎故障。

        契约变更记录（2026-12-06）：原断言要求 degraded=None，那是建立在
        「degraded 同时表达引擎状态」的旧语义上。语义收敛后 degraded 只回答
        「这批结果能不能用」—— 相关性低就已经足够判定"不能用"，与原因无关。
        但「不冒认原因」这个核心关切仍然必须成立，现在由 reason 承接：
        必须是 low_relevance_unverified，而不能是 engine_degraded。
        """
        a = assess(DEGRADED_QUERY, DEGRADED_RESULTS, pages_requested=1, page_yields=[4])
        self.assertTrue(a["needs_canary"])
        f = finalize(a)
        self.assertIs(f["degraded"], True, "相关性低就不可用，不需要知道原因")
        self.assertEqual(
            f["reason"],
            "low_relevance_unverified",
            "没做对照却报 engine_degraded 就是冒认原因",
        )
        self.assertNotEqual(f["reason"], "engine_degraded")

    def test_degraded_with_failed_canary_confirms(self):
        a = assess(DEGRADED_QUERY, DEGRADED_RESULTS, pages_requested=1, page_yields=[4])
        f = finalize(a, canary={"checked": True, "ok": False, "got": 10})
        self.assertIs(f["degraded"], True)
        self.assertEqual(f["reason"], "engine_degraded")

    def test_low_relevance_with_healthy_canary_is_niche(self):
        """对照正常 → 引擎没坏，是这个查询冷门；但结果仍然不可用。

        契约变更记录（2026-12-06，真实端到端推翻原设计）：
        原设计让本场景返回 degraded=False（理由是"引擎正常"），
        但 e2e 实测冷门查询 'xqzvbnmplkjhgf' 拿回的是 10 条 YouTube/腾讯视频娱乐链接。
        引擎确实正常，可那批结果同样不能用。若因为引擎正常就放行，
        等于把垃圾当可用结果递给 agent —— 正是本项目要解决的问题。
        因此 degraded 收敛为单一语义「这批结果能不能用」，
        「引擎坏没坏」改由 reason 表达。
        """
        a = assess(DEGRADED_QUERY, DEGRADED_RESULTS, pages_requested=1, page_yields=[4])
        f = finalize(a, canary={"checked": True, "ok": True, "got": 10})
        self.assertIs(f["degraded"], True, "引擎正常不等于结果可用")
        self.assertEqual(f["reason"], "query_niche")

    def test_stalled_pagination_warns_but_not_fatal(self):
        """翻页被吞但结果本身相关：给 warning，不扣 degraded。"""
        a = assess(HEALTHY_QUERY, HEALTHY_RESULTS, pages_requested=3, page_yields=[10, 0, 10])
        self.assertIn("pagination_stalled", a["warnings"])
        f = finalize(a)
        self.assertIs(f["degraded"], False)

    def test_signals_preserved_for_agent(self):
        """原始信号必须完整交给 agent，不能只给结论。"""
        a = assess(HEALTHY_QUERY, HEALTHY_RESULTS, pages_requested=2, page_yields=[10, 0])
        f = finalize(a)
        self.assertEqual(f["signals"]["relevance"]["coverage"], 1.0)
        self.assertEqual(f["signals"]["pagination"]["yields"], [10, 0])
        self.assertTrue(f["signals"]["relevance"]["scored_results"] == 10)

    def test_canary_failure_is_decisive_regardless_of_relevance(self):
        """对照查询失败是「引擎已坏」的最硬证据，不能被相关性分支吞掉。

        场景：结果只有 1 条（判不了相关性）+ 翻页只折出 1 页 + 对照查询也失败。
        只看相关性分支会静默判成 degraded=False —— 那正是我们批评的假成功。
        """
        a = assess(
            "python asyncio",
            [{"title": "x", "url": "https://a.com/1", "snippet": "y"}],
            pages_requested=3,
            page_yields=[1],
        )
        self.assertTrue(a["needs_canary"])
        f = finalize(a, canary={"checked": True, "ok": False, "got": 3})
        self.assertIs(f["degraded"], True)
        self.assertEqual(f["reason"], "engine_degraded")

    def test_too_few_results_with_stalled_pagination_is_unknown(self):
        """判不了相关性 + 翻页异常，且没做对照 → None，不是 False。"""
        a = assess(
            "python asyncio",
            [{"title": "x", "url": "https://a.com/1", "snippet": "y"}],
            pages_requested=3,
            page_yields=[1],
        )
        f = finalize(a)
        self.assertIsNone(f["degraded"])
        self.assertEqual(f["reason"], "pagination_stalled_unverified")


class TestCanaryVerdict(unittest.TestCase):
    def test_healthy_canary(self):
        c = canary_verdict([{"url": "https://www.python.org/doc/"}])
        self.assertTrue(c["ok"])
        self.assertTrue(c["checked"])

    def test_degraded_canary(self):
        c = canary_verdict([{"url": "https://example-stock.com/a"}])
        self.assertFalse(c["ok"])

    def test_empty_canary(self):
        c = canary_verdict([])
        self.assertFalse(c["ok"])

    def test_constant_sanity(self):
        self.assertEqual(CANARY_MUST_CONTAIN, "python.org")


if __name__ == "__main__":
    unittest.main(verbosity=2)
