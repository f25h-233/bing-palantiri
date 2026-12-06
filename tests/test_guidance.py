"""
guidance() 的测试。

这一段文案是 agent 唯一会直接读的东西，比 signals 更影响实际行为：
说错了，agent 会去做错误的补救动作（比如把冷门查询当成 IP 被封，
无谓地换搜索源），比不给提示更糟。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from quality import guidance  # noqa: E402


class TestGuidance(unittest.TestCase):
    def test_query_niche_never_mentions_rate_limit(self):
        """冷门查询绝不能被说成限流。

        历史 bug（2026-12-06）：早先版本 degraded=True 统一说「是必应限流」，
        而 reason=query_niche 又追加一句「引擎工作正常」，
        agent 同时收到两句互相矛盾的话。这条断言锁死它。
        """
        g = guidance({"degraded": True, "reason": "query_niche", "warnings": []})
        self.assertIsNotNone(g)
        self.assertNotIn("限流", g, "冷门查询被说成限流，agent 会无谓地换搜索源")
        self.assertIn("冷门", g)
        self.assertIn("关键词", g, "应当给出可执行的动作")

    def test_engine_degraded_mentions_rate_limit(self):
        g = guidance({"degraded": True, "reason": "engine_degraded", "warnings": []})
        self.assertIn("限流", g)
        self.assertNotIn("冷门", g)

    def test_low_relevance_unverified_is_honest(self):
        """没做对照就自认无法判断——这条文案本身含"冷门"，
        因为它要说明"可能是冷门也可能是故障"，所以不能断言不含冷门。
        """
        g = guidance(
            {"degraded": True, "reason": "low_relevance_unverified", "warnings": []}
        )
        self.assertIn("无法判断", g)
        self.assertIn("相关性", g)

    def test_healthy_has_no_guidance(self):
        """结果可用时不该多嘴。"""
        self.assertIsNone(guidance({"degraded": False, "reason": None, "warnings": []}))

    def test_unknown_pagination_is_honest(self):
        g = guidance(
            {"degraded": None, "reason": "pagination_stalled_unverified", "warnings": []}
        )
        self.assertIn("无法判断", g)

    def test_pagination_warning_appended_even_when_usable(self):
        """结果可用但翻页被吞：仍要提示条数可能偏少。"""
        g = guidance(
            {"degraded": False, "reason": None, "warnings": ["pagination_stalled"]}
        )
        self.assertIsNotNone(g, "有翻页告警时不能沉默")
        self.assertIn("翻页", g)

    def test_missing_degraded_treated_as_unknown(self):
        """字段缺失时按"未知"处理，不能默认放行。"""
        g = guidance({})
        self.assertIsNotNone(g)
        self.assertIn("无法确认", g)

    def test_no_crash_on_any_field_shape(self):
        """MCP 调用方可能传部分字段或异常值，不能抛异常。"""
        for q in (
            {"degraded": True},
            {"degraded": None},
            {"degraded": False, "warnings": None},
            {"degraded": True, "reason": "something_new", "warnings": []},
        ):
            guidance(q)  # 不抛即通过


if __name__ == "__main__":
    unittest.main(verbosity=2)
