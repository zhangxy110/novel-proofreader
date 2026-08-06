# -*- coding: utf-8 -*-
"""编码检测测试"""

import sys
import os
import tempfile
import shutil
import unittest
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    return redirect_stdout(StringIO())


class TestFixEncoding(unittest.TestCase):
    """fix_encoding 测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_enc_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write_file(self, name, data, mode="wb"):
        """写入临时文件，返回路径"""
        path = os.path.join(self.tmpdir, name)
        with open(path, mode) as f:
            f.write(data)
        return path

    def test_remove_bom(self):
        """移除 BOM 标记"""
        # 写入带 UTF-8 BOM 的文件
        path = self._write_file("bom.txt", b"\xef\xbb\xbf" + "你好世界".encode("utf-8"))
        with _suppress():
            text = np.fix_encoding(path, "utf-8")
        self.assertFalse(text.startswith("\ufeff"))
        self.assertIn("你好世界", text)

    def test_unify_newlines(self):
        """统一换行符 \r\n → \n"""
        path = self._write_file("crlf.txt", b"a\r\nb\r\nc")
        with _suppress():
            text = np.fix_encoding(path, "utf-8")
        self.assertNotIn("\r\n", text)
        self.assertNotIn("\r", text)
        self.assertIn("\n", text)

    def test_remove_garbage_chars(self):
        """去除乱码字符 \ufffd \x00"""
        path = self._write_file("garbage.txt", "a\ufffdb\x00c".encode("utf-8"))
        with _suppress():
            text = np.fix_encoding(path, "utf-8")
        self.assertNotIn("\ufffd", text)
        self.assertNotIn("\x00", text)
        self.assertEqual(text, "abc")

    def test_compress_extra_newlines(self):
        """压缩多余空行（6+ 连续换行 → 5，保留 3 空行场景分隔）"""
        # 7 个连续换行（6 空行）应被压缩为 5 个（4 空行）
        path = self._write_file("newlines.txt", "a\n\n\n\n\n\n\nb".encode("utf-8"))
        with _suppress():
            text = np.fix_encoding(path, "utf-8")
        # 6+ 连续换行被压缩，不应出现 6 个连续换行
        self.assertNotIn("\n\n\n\n\n\n", text)
        # 5 个连续换行（4 空行）保留
        self.assertIn("\n\n\n\n\n", text)


class TestTryCommonEncodings(unittest.TestCase):
    """_try_common_encodings 回退编码检测测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_enc_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_detect_utf8(self):
        """检测 UTF-8 编码"""
        path = os.path.join(self.tmpdir, "utf8.txt")
        with open(path, "wb") as f:
            f.write("你好世界".encode("utf-8"))
        with _suppress():
            enc = np._try_common_encodings(path)
        self.assertEqual(enc, "utf-8")

    def test_detect_gb18030(self):
        """检测 GB18030 编码"""
        path = os.path.join(self.tmpdir, "gb.txt")
        with open(path, "wb") as f:
            f.write("你好世界".encode("gb18030"))
        with _suppress():
            enc = np._try_common_encodings(path)
        self.assertEqual(enc, "gb18030")


if __name__ == "__main__":
    unittest.main()
