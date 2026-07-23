# -*- coding: utf-8 -*-
"""增量校对测试"""

import sys
import os
import json
import tempfile
import shutil
import unittest
from io import StringIO
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    return redirect_stdout(StringIO())


class TestCheckIncremental(unittest.TestCase):
    """check_incremental 测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_incr_")
        self.work_dir = os.path.join(self.tmpdir, "work")
        self.input_path = os.path.join(self.tmpdir, "input.txt")
        with open(self.input_path, "w", encoding="utf-8") as f:
            f.write("初始内容用于测试增量校对。")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_first_run_returns_false(self):
        """首次运行返回 False"""
        with _suppress():
            result = np.check_incremental(self.input_path, self.work_dir)
        self.assertFalse(result)

    def test_unchanged_file_returns_true(self):
        """文件未变化时返回 True"""
        with _suppress():
            np.check_incremental(self.input_path, self.work_dir)  # 首次
            result = np.check_incremental(self.input_path, self.work_dir)  # 第二次
        self.assertTrue(result)

    def test_changed_file_returns_false(self):
        """文件变化时返回 False"""
        with _suppress():
            np.check_incremental(self.input_path, self.work_dir)  # 首次
        # 修改文件
        with open(self.input_path, "w", encoding="utf-8") as f:
            f.write("修改后的内容用于测试增量校对。")
        with _suppress():
            result = np.check_incremental(self.input_path, self.work_dir)
        self.assertFalse(result)

    def test_hash_file_utf8_encoded(self):
        """哈希文件使用 utf-8 编码"""
        with _suppress():
            np.check_incremental(self.input_path, self.work_dir)
        hash_file = Path(self.work_dir) / "input_hash.json"
        self.assertTrue(hash_file.exists())
        # 用 utf-8 打开并解析 JSON，不抛异常即说明编码正确
        with open(hash_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("sha256", data)
        self.assertTrue(data["sha256"])

    def test_hash_file_updated_after_change(self):
        """文件变化后哈希文件被更新"""
        with _suppress():
            np.check_incremental(self.input_path, self.work_dir)
        hash_file = Path(self.work_dir) / "input_hash.json"
        with open(hash_file, "r", encoding="utf-8") as f:
            hash_before = json.load(f)["sha256"]
        # 修改文件
        with open(self.input_path, "w", encoding="utf-8") as f:
            f.write("全新内容。")
        with _suppress():
            np.check_incremental(self.input_path, self.work_dir)
        with open(hash_file, "r", encoding="utf-8") as f:
            hash_after = json.load(f)["sha256"]
        self.assertNotEqual(hash_before, hash_after)


if __name__ == "__main__":
    unittest.main()
