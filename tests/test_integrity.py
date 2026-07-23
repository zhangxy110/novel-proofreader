# -*- coding: utf-8 -*-
"""完整性追踪测试"""

import sys
import os
import tempfile
import shutil
import hashlib
import unittest
from io import StringIO
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    return redirect_stdout(StringIO())


class TestIntegrityTracker(unittest.TestCase):
    """IntegrityTracker 测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_integ_")
        # 创建原始输入文件
        self.input_path = os.path.join(self.tmpdir, "input.txt")
        self.original_text = "A" * 100  # 100 字符
        with open(self.input_path, "w", encoding="utf-8") as f:
            f.write(self.original_text)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_backup_dir_created(self):
        """创建备份目录"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
        backup_dir = Path(self.tmpdir) / "backup"
        self.assertTrue(backup_dir.exists())

    def test_backup_original_hash(self):
        """backup_original 计算正确的哈希"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
            tracker.backup_original(self.input_path)
        # 手动计算哈希
        h = hashlib.sha256()
        with open(self.input_path, "rb") as f:
            h.update(f.read())
        expected_hash = h.hexdigest()
        self.assertEqual(tracker.hashes["original"]["sha256"], expected_hash)
        # 备份文件存在
        backup_path = Path(tracker.hashes["original"]["path"])
        self.assertTrue(backup_path.exists())

    def test_record_step_hash_and_char_count(self):
        """record_step 记录步骤哈希和字符数"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
            tracker.backup_original(self.input_path)
            step_text = "B" * 90  # 变化 10%，不超过阈值
            tracker.record_step("ad_filter", step_text, prev_step="original")
        self.assertIn("ad_filter", tracker.hashes)
        info = tracker.hashes["ad_filter"]
        self.assertIn("sha256", info)
        self.assertEqual(info["char_count"], 90)
        # 验证哈希正确
        h = hashlib.sha256()
        h.update(step_text.encode("utf-8"))
        self.assertEqual(info["sha256"], h.hexdigest())

    def test_record_step_warning_on_large_change(self):
        """字符变化超过 10% 时生成警告"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
            tracker.backup_original(self.input_path)
            # 原始 100 字符，步骤后 50 字符 → 变化 50% > 10%
            tracker.record_step("big_change", "B" * 50, prev_step="original")
        self.assertTrue(any("big_change" in w for w in tracker.warnings))

    def test_record_step_no_warning_within_threshold(self):
        """字符变化不超过 10% 时不生成警告"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
            tracker.backup_original(self.input_path)
            # 原始 100 字符，步骤后 95 字符 → 变化 5% < 10%
            tracker.record_step("small_change", "B" * 95, prev_step="original")
        self.assertFalse(any("small_change" in w for w in tracker.warnings))

    def test_generate_report(self):
        """generate_report 生成报告文件"""
        with _suppress():
            tracker = np.IntegrityTracker(self.tmpdir)
            tracker.backup_original(self.input_path)
            tracker.record_step("ad_filter", "B" * 90, prev_step="original")
            output_path = os.path.join(self.tmpdir, "output.txt")
            with open(output_path, "w", encoding="utf-8") as f:
                f.write("B" * 90)
            report_path = tracker.generate_report(output_path)
        self.assertTrue(os.path.exists(report_path))
        with open(report_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("完整性校验报告", content)
        self.assertIn("original", content)
        self.assertIn("ad_filter", content)

    def test_sha256_file_correct(self):
        """_sha256_file 正确计算文件哈希"""
        path = os.path.join(self.tmpdir, "hash_test.txt")
        data = b"test content for hashing"
        with open(path, "wb") as f:
            f.write(data)
        result = np.IntegrityTracker._sha256_file(path)
        expected = hashlib.sha256(data).hexdigest()
        self.assertEqual(result, expected)


if __name__ == "__main__":
    unittest.main()
