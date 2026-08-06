# -*- coding: utf-8 -*-
"""质量评分测试：内容完整维度以 baseline_text 为基准，错别字维度取真实统计"""

import sys
import os
import unittest
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _score(text, stats, original_text, baseline_text=None, post_warnings=None):
    with redirect_stdout(StringIO()):
        return np.generate_quality_score(
            text, stats, original_text,
            post_warnings=post_warnings or [],
            baseline_text=baseline_text,
        )


class TestQualityScore(unittest.TestCase):
    def test_completeness_not_penalized_by_ad_removal(self):
        """去广告导致字符下降，不应被误判为内容丢失"""
        base = "这是正常小说正文，讲述了一个精彩的故事。\n主角走在路上看见了远方的山。\n"
        ad = base + "求月票\n请收藏本书\n"
        q = _score(base, {"total_errors": 0}, original_text=ad, baseline_text=base)
        self.assertEqual(q["dimensions"]["内容完整(20%)"], 100)

    def test_completeness_uses_original_when_no_baseline(self):
        """不传 baseline 时回退到 original_text（保持兼容）"""
        orig = "这是正常小说正文。\n"
        q = _score(orig, {"total_errors": 0}, original_text=orig, baseline_text=None)
        self.assertEqual(q["dimensions"]["内容完整(20%)"], 100)

    def test_spell_score_from_residual_errors(self):
        """错别字维度由"残留错误数"决定：residual=10 → 100-10*5=50"""
        base = "这是正常小说正文，讲述了一个精彩的故事。\n"
        q = _score(base, {"residual_errors": 10}, original_text=base, baseline_text=base)
        self.assertEqual(q["dimensions"]["错别字(30%)"], 50)

    def test_corrections_applied_not_penalized(self):
        """纠正数量（total_errors）不影响错别字维度得分（E 修复：纠得多不扣分）"""
        base = "这是正常小说正文，讲述了一个精彩的故事。\n"
        q = _score(base, {"total_errors": 50, "residual_errors": 0},
                   original_text=base, baseline_text=base)
        self.assertEqual(q["dimensions"]["错别字(30%)"], 100)

    def test_spell_score_zero_residual_perfect(self):
        """无残留错误时错别字维度满分"""
        base = "这是正常小说正文，讲述了一个精彩的故事。\n"
        q = _score(base, {"residual_errors": 0}, original_text=base, baseline_text=base)
        self.assertEqual(q["dimensions"]["错别字(30%)"], 100)

    def test_content_loss_penalized(self):
        """真实内容丢失（输出远短于基准）应扣分"""
        base = "这是正常小说正文，讲述了一个精彩的故事。" * 50 + "\n"
        truncated = base[: len(base) // 4]  # 丢失 75% 内容
        q = _score(truncated, {"total_errors": 0}, original_text=base, baseline_text=base)
        self.assertLess(q["dimensions"]["内容完整(20%)"], 100)


if __name__ == "__main__":
    unittest.main()
