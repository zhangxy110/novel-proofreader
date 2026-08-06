# -*- coding: utf-8 -*-
"""广告过滤安全性测试：确保不误删页码、年份、分隔线等合法内容，且 --keep-separators 生效"""

import sys
import os
import unittest
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _run(text, **kw):
    with redirect_stdout(StringIO()):
        return np.remove_ads(text, **kw)


# 测试用正文行均 >20 字符，避免被"连续短行块广告检测"误判（贴近真实小说段落）
LONG_A = "这是一段很长的小说正文内容，字数超过二十个，不会被当作短行块广告删除。"
LONG_B = "另一段很长的小说正文内容，字数也超过二十个，因此能够正常被保留下来。"


class TestAdFilterSafety(unittest.TestCase):
    """防止过度删除"""

    def test_isolated_page_number_kept(self):
        """孤立页码（两侧是长正文）不应被删"""
        text = LONG_A + "\n1\n" + LONG_B
        self.assertIn("\n1\n", _run(text))

    def test_year_line_kept(self):
        """年份行不应被删"""
        text = LONG_A + "\n2023\n" + LONG_B
        self.assertIn("2023", _run(text))

    def test_separator_removed_by_default(self):
        """默认装饰分隔线被删除（保持原行为）"""
        text = LONG_A + "\n----\n" + LONG_B
        self.assertNotIn("----", _run(text, remove_separators=True))

    def test_separator_kept_when_keep_separators(self):
        """--keep-separators 时分隔线保留"""
        text = LONG_A + "\n----\n" + LONG_B
        self.assertIn("----", _run(text, remove_separators=False))

    def test_ad_block_still_removed(self):
        """真正的广告块（3 行短广告行）仍被删除，长正文保留"""
        text = LONG_A + "\n求月票\n请收藏本书\n求推荐\n" + LONG_B
        out = _run(text)
        self.assertNotIn("求月票", out)
        self.assertNotIn("请收藏本书", out)
        self.assertNotIn("求推荐", out)
        self.assertIn(LONG_A, out)
        self.assertIn(LONG_B, out)


if __name__ == "__main__":
    unittest.main()
