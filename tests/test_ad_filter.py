# -*- coding: utf-8 -*-
"""广告过滤测试"""

import sys
import os
import unittest
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    return redirect_stdout(StringIO())


class TestRemoveAds(unittest.TestCase):
    """remove_ads 测试"""

    def test_remove_ad_keyword_line(self):
        """删除包含'求月票'的行"""
        # 正文行需超过 20 字符，避免被连续短行块广告检测整块删除
        long_line1 = "正文第一段的内容比较长所以不会被当作短行块广告删除。"
        long_line2 = "正文第二段的内容也比较长所以不会被当作短行块广告删除。"
        text = long_line1 + "\n求月票\n" + long_line2
        with _suppress():
            result = np.remove_ads(text)
        self.assertNotIn("求月票", result)
        self.assertIn(long_line1, result)
        self.assertIn(long_line2, result)

    def test_remove_url_line(self):
        """删除 URL 链接行"""
        text = "正文内容。\n请访问 http://example.com 阅读\n继续正文。"
        with _suppress():
            result = np.remove_ads(text)
        self.assertNotIn("http://example.com", result)
        self.assertIn("正文内容。", result)

    def test_whitelist_protection(self):
        """含白名单词的行不被删除"""
        protected_line = "重要求月票请支持这是一段比较长的正文内容超过二十个字"
        text = "求月票\n" + protected_line + "\n正文继续。"
        with _suppress():
            result = np.remove_ads(text, whitelist={"重要"})
        self.assertIn(protected_line, result)
        # 不含白名单词的广告行仍被删除
        self.assertNotIn("求月票\n", result)

    def test_fuzzy_repeat_line_removed(self):
        """重复5次以上的短行：命中广告正则才删，合法重复短行（如'你好世界'）保留"""
        # 合法重复短行：不命中任何广告正则 → 应保留（C 修复后不再误删）
        repeated = "你好世界"
        long_line = "这是正常正文内容，超过二十个字符所以不会被短行块检测删除。"
        text = "\n".join([repeated] * 5 + [long_line])
        with _suppress():
            result = np.remove_ads(text)
        self.assertIn(repeated, result)
        self.assertIn(long_line, result)

    def test_fuzzy_repeat_ad_line_removed(self):
        """重复5次以上且命中广告正则的短行仍被删除"""
        repeated = "求月票"  # 命中广告正则
        long_line = "这是正常正文内容，超过二十个字符所以不会被短行块检测删除。"
        text = "\n".join([repeated] * 5 + [long_line])
        with _suppress():
            result = np.remove_ads(text)
        self.assertNotIn(repeated, result)
        self.assertIn(long_line, result)

    def test_continuous_short_line_block_removed(self):
        """连续短行块广告检测：3+ 短行含广告关键词整块删除"""
        text = "求月票\n正常短行\n求推荐\n这是一段很长的正文内容超过二十个字所以不会被删除"
        with _suppress():
            result = np.remove_ads(text)
        # 整块（含"正常短行"）被删除
        self.assertNotIn("求月票", result)
        self.assertNotIn("正常短行", result)
        self.assertNotIn("求推荐", result)
        # 长行保留
        self.assertIn("这是一段很长的正文内容超过二十个字所以不会被删除", result)

    def test_normal_text_not_removed(self):
        """正常正文不被误删"""
        text = "这是一段正常的小说正文，讲述了一个精彩的故事。\n主角走在路上，看见了远方的山。"
        with _suppress():
            result = np.remove_ads(text)
        self.assertIn("这是一段正常的小说正文，讲述了一个精彩的故事。", result)
        self.assertIn("主角走在路上，看见了远方的山。", result)


class TestNormalizeLine(unittest.TestCase):
    """_normalize_line 测试"""

    def test_removes_punctuation(self):
        """去除标点"""
        result = np._normalize_line("你好,世界")
        self.assertEqual(result, "你好世界")

    def test_removes_spaces(self):
        """去除空格"""
        result = np._normalize_line("hello world")
        self.assertEqual(result, "helloworld")

    def test_removes_underscore(self):
        """去除下划线"""
        result = np._normalize_line("a_b_c")
        self.assertEqual(result, "abc")

    def test_removes_cn_punctuation(self):
        """去除中文标点"""
        result = np._normalize_line("求月票！")
        self.assertEqual(result, "求月票")


if __name__ == "__main__":
    unittest.main()
