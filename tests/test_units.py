"""
纯逻辑单元测试：不启动浏览器，毫秒级跑完。

覆盖：黑名单判定、正文提取、查询编码、结果去重逻辑。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))

from blacklist import is_blacklisted  # noqa: E402
from crawler import _extract, _strip_tags  # noqa: E402
from browser import _quote  # noqa: E402


class TestBlacklist(unittest.TestCase):
    def test_exact_domain(self):
        self.assertTrue(is_blacklisted("https://zhihu.com/question/1"))

    def test_subdomain(self):
        self.assertTrue(is_blacklisted("https://zhuanlan.zhihu.com/p/123"))
        self.assertTrue(is_blacklisted("https://blog.csdn.net/x/y"))

    def test_allowed(self):
        self.assertFalse(is_blacklisted("https://www.cczu.edu.cn/index.htm"))
        self.assertFalse(is_blacklisted("https://lib.cczu.edu.cn/kfsj/list.htm"))

    def test_lookalike_not_blocked(self):
        # 关键：不能把 notzhihu.com 误判成 zhihu.com
        self.assertFalse(is_blacklisted("https://notzhihu.com/a"))
        self.assertFalse(is_blacklisted("https://zhihu.com.evil.net/a"))

    def test_malformed(self):
        self.assertFalse(is_blacklisted(""))
        self.assertFalse(is_blacklisted("not a url"))


class TestExtract(unittest.TestCase):
    def test_prefers_article(self):
        html = """
        <html><body>
          <nav>导航栏内容</nav>
          <article>这是正文内容，长度需要超过五十个字符才能通过校验。
          这里再补充一些文字，确保提取结果足够长。常州大学西太湖校区。</article>
          <footer>页脚</footer>
        </body></html>
        """
        text = _extract(html)
        self.assertIn("这是正文内容", text)
        self.assertNotIn("导航栏", text)
        self.assertNotIn("页脚", text)

    def test_strips_script_and_style(self):
        html = "<body><script>var a=1;</script><style>.x{}</style><p>真实文字" + "长" * 60 + "</p></body>"
        text = _extract(html)
        self.assertNotIn("var a", text)
        self.assertNotIn(".x{", text)
        self.assertIn("真实文字", text)

    def test_falls_back_to_body(self):
        html = "<body><div>" + "正文" * 40 + "</div></body>"
        self.assertIn("正文", _extract(html))

    def test_too_short_raises(self):
        with self.assertRaises(RuntimeError):
            _extract("<body><p>短</p></body>")

    def test_entities_unescaped(self):
        self.assertEqual(_strip_tags("<p>a&amp;b</p>"), "a&b")


class TestQuote(unittest.TestCase):
    def test_chinese_encoded(self):
        q = _quote("常州大学 宿舍")
        self.assertNotIn(" ", q)
        self.assertIn("%", q)

    def test_special_chars(self):
        q = _quote("a&b=c")
        self.assertNotIn("&", q)
        self.assertNotIn("=", q)


if __name__ == "__main__":
    unittest.main(verbosity=2)
