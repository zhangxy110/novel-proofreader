# -*- coding: utf-8 -*-
"""标点纠错测试"""

import sys
import os
import unittest
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    return redirect_stdout(StringIO())


class TestEllipsisStandardization(unittest.TestCase):
    """省略号标准化测试"""

    def setUp(self):
        with _suppress():
            self.pc = np.PunctuationCorrector()

    def test_four_dots(self):
        """4个英文句点 → ……"""
        with _suppress():
            result = self.pc.correct("等一下....")
        self.assertIn("……", result)
        self.assertNotIn("....", result)

    def test_three_dots(self):
        """3个英文句点 → ……"""
        with _suppress():
            result = self.pc.correct("等一下...")
        self.assertIn("……", result)
        self.assertNotIn("...", result)

    def test_three_cn_periods(self):
        """3个中文句号 → ……"""
        with _suppress():
            result = self.pc.correct("等一下。。。")
        self.assertIn("……", result)
        self.assertNotIn("。。。", result)


class TestDashStandardization(unittest.TestCase):
    """破折号标准化测试"""

    def setUp(self):
        with _suppress():
            self.pc = np.PunctuationCorrector()

    def test_two_hyphens(self):
        """两个连字符 → ——"""
        with _suppress():
            result = self.pc.correct("他说--然后停下了")
        self.assertIn("——", result)
        self.assertNotIn("--", result)

    def test_three_hyphens(self):
        """三个连字符 → ——"""
        with _suppress():
            result = self.pc.correct("他说---然后停下了")
        self.assertIn("——", result)
        self.assertNotIn("---", result)


class TestTildeStandardization(unittest.TestCase):
    """波浪号标准化测试"""

    def setUp(self):
        with _suppress():
            self.pc = np.PunctuationCorrector()

    def test_multiple_tildes(self):
        """多个波浪号 → ～"""
        with _suppress():
            result = self.pc.correct("好~~")
        self.assertIn("～", result)
        self.assertNotIn("~~", result)


class TestCnPunctuationConversion(unittest.TestCase):
    """中文语境标点转换测试"""

    def setUp(self):
        with _suppress():
            self.pc = np.PunctuationCorrector()

    def test_comma_in_chinese_context(self):
        """中文语境逗号转换：你好,世界 → 你好，世界"""
        with _suppress():
            result = self.pc.correct("你好,世界")
        self.assertEqual(result, "你好，世界")

    def test_english_context_not_converted(self):
        """英文语境标点不转换：hello,world 保持不变"""
        with _suppress():
            result = self.pc.correct("hello,world")
        self.assertEqual(result, "hello,world")


class TestBracketConversion(unittest.TestCase):
    """括号类型转换测试"""

    def setUp(self):
        with _suppress():
            self.pc = np.PunctuationCorrector()

    def test_parentheses(self):
        """() 在中文语境中转换为（）"""
        with _suppress():
            result = self.pc.correct("这是(中文)括号")
        self.assertIn("（", result)
        self.assertIn("）", result)

    def test_square_brackets(self):
        """[] 在中文语境中转换为【】"""
        with _suppress():
            result = self.pc.correct("这是[中文]括号")
        self.assertIn("【", result)
        self.assertIn("】", result)

    def test_braces(self):
        """{} 在中文语境中转换为｛｝"""
        with _suppress():
            result = self.pc.correct("这是{中文}括号")
        self.assertIn("｛", result)
        self.assertIn("｝", result)

    def test_angle_brackets(self):
        """<> 不自动转换（避免误伤比较运算 a<b、年龄>18），由 _fix_bracket_pairs 告警"""
        with _suppress():
            result = self.pc.correct("这是<中文>括号")
        # 不自动转书名号，保留原样（避免误伤比较运算表达式）
        self.assertIn("<", result)
        self.assertIn(">", result)
        self.assertNotIn("《", result)
        self.assertNotIn("》", result)

    def test_html_tag_protected(self):
        """HTML 标签 <div> 不被转为书名号"""
        with _suppress():
            result = self.pc.correct("<div>内容</div>")
        self.assertIn("<div>", result)
        self.assertIn("</div>", result)
        self.assertNotIn("《", result)


class TestBracketPairWarning(unittest.TestCase):
    """括号配对检测告警测试"""

    def test_unbalanced_brackets_warned(self):
        """不配对的括号触发告警"""
        with _suppress():
            pc = np.PunctuationCorrector()
            pc.correct("这是（未闭合的括号内容")
        stats = pc.get_stats()
        self.assertGreater(stats.get("括号配对告警", 0), 0)


class TestPostCheckPunctuation(unittest.TestCase):
    """post_check_punctuation 测试"""

    def test_detect_repeated_punctuation(self):
        """检测连续重复标点"""
        with _suppress():
            warnings = np.post_check_punctuation("他说，，然后走了。")
        self.assertTrue(any("连续重复标点" in w for w in warnings))

    def test_detect_empty_quotes(self):
        """检测空引号"""
        with _suppress():
            warnings = np.post_check_punctuation('他说\u201c\u201d就走了')
        self.assertTrue(any("空引号" in w for w in warnings))

    def test_no_issues_returns_empty(self):
        """无问题时返回空列表"""
        with _suppress():
            warnings = np.post_check_punctuation("你好，世界。这是一段正常的文本。")
        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
