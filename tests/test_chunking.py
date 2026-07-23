# -*- coding: utf-8 -*-
"""分片与合并测试"""

import sys
import os
import json
import tempfile
import shutil
import unittest
from pathlib import Path
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


def _suppress():
    """捕获 stdout，避免编码问题和噪音输出"""
    return redirect_stdout(StringIO())


class TestSplitIntoChunks(unittest.TestCase):
    """split_into_chunks 测试"""

    def test_small_text_single_chunk(self):
        """小文本应只产生一个分片"""
        text = "这是一段简短的小说正文，不需要分片。"
        with _suppress():
            chunks = np.split_into_chunks(text, chunk_size=3000)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].content, text)
        self.assertFalse(chunks[0].is_continuation)

    def test_paragraph_boundary_split(self):
        """多段落按段落边界切分，每个分片包含完整段落"""
        p1 = "段落一的内容比较短。"
        p2 = "段落二的内容也比较短。"
        p3 = "段落三的内容同样很短。"
        text = "\n\n".join([p1, p2, p3])
        with _suppress():
            chunks = np.split_into_chunks(text, chunk_size=15)
        # 至少产生 2 个分片
        self.assertGreaterEqual(len(chunks), 2)
        # 每个分片内容都是完整段落的子集（不截断段落）
        for c in chunks:
            self.assertIn(c.content, text)

    def test_super_long_paragraph_is_continuation(self):
        """超长段落按句末标点切分，后续子分片标记 is_continuation=True"""
        # 构造一个超过 chunk_size*2 的段落
        sentences = ["第{}句话用于测试分片逻辑。".format(i) for i in range(20)]
        para = "".join(sentences)
        with _suppress():
            chunks = np.split_into_chunks(para, chunk_size=50)
        # 应产生多个分片
        self.assertGreater(len(chunks), 1)
        # 第一个分片不是延续
        self.assertFalse(chunks[0].is_continuation)
        # 至少有一个后续分片标记为延续
        self.assertTrue(any(c.is_continuation for c in chunks[1:]))

    def test_no_mid_sentence_truncation(self):
        """切分不在句子中间截断，每个分片以句末标点结尾"""
        sentences = ["这是第{}个较长的句子用于测试。".format(i) for i in range(15)]
        para = "".join(sentences)
        with _suppress():
            chunks = np.split_into_chunks(para, chunk_size=40)
        self.assertGreater(len(chunks), 1)
        # 每个分片的内容应以句末标点（。！？!?…）结尾
        for c in chunks:
            self.assertRegex(c.content, r'[。！？!?…]$')

    def test_chunk_ids_sequential(self):
        """分片 ID 从 0 开始递增"""
        text = "\n\n".join(["段落{}。".format(i) for i in range(10)])
        with _suppress():
            chunks = np.split_into_chunks(text, chunk_size=10)
        for idx, c in enumerate(chunks):
            self.assertEqual(c.chunk_id, idx)


class TestMergeChunks(unittest.TestCase):
    """merge_chunks 测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _prepare_out_files(self, chunks, chunks_dir):
        """将 in 分片内容复制到 out 目录（模拟无修改的校对结果）"""
        out_dir = Path(chunks_dir) / "out"
        in_dir = Path(chunks_dir) / "in"
        for c in chunks:
            src = in_dir / f"{c.chunk_id:04d}.txt"
            dst = out_dir / f"{c.chunk_id:04d}.txt"
            shutil.copy2(src, dst)

    def test_merge_text_matches_original(self):
        """合并后文本与原文一致"""
        text = "段落一的内容。\n\n段落二的内容。\n\n段落三的内容。"
        with _suppress():
            chunks = np.split_into_chunks(text, chunk_size=15)
            chunks_dir = np.save_chunks(chunks, self.tmpdir)
            self._prepare_out_files(chunks, chunks_dir)
            merged, failed = np.merge_chunks(chunks_dir, text, chunks)
        self.assertEqual(failed, [])
        self.assertEqual(merged, text)

    def test_merge_super_long_paragraph_count_unchanged(self):
        """超长段落合并后段落数不变（is_continuation 不插入多余空行）"""
        sentences = ["第{}句话用于测试合并逻辑。".format(i) for i in range(20)]
        para = "".join(sentences)
        original_para_count = len(para.split("\n\n"))
        with _suppress():
            chunks = np.split_into_chunks(para, chunk_size=50)
            chunks_dir = np.save_chunks(chunks, self.tmpdir)
            self._prepare_out_files(chunks, chunks_dir)
            merged, failed = np.merge_chunks(chunks_dir, para, chunks)
        self.assertEqual(failed, [])
        merged_para_count = len(merged.split("\n\n"))
        self.assertEqual(merged_para_count, original_para_count)
        # 合并后内容应与原文完全一致
        self.assertEqual(merged, para)

    def test_merge_fallback_when_out_missing(self):
        """out 文件不存在时回退到原始内容"""
        text = "简短正文。"
        with _suppress():
            chunks = np.split_into_chunks(text, chunk_size=3000)
            chunks_dir = np.save_chunks(chunks, self.tmpdir)
            # 不创建 out 文件，触发回退
            merged, failed = np.merge_chunks(chunks_dir, text, chunks)
        self.assertEqual(merged, text)
        # 回退的分片应出现在 failed 列表
        self.assertEqual(len(failed), 1)


class TestSaveChunks(unittest.TestCase):
    """save_chunks 测试"""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="novel_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_manifest_contains_is_continuation(self):
        """manifest.json 包含 is_continuation 字段"""
        sentences = ["第{}句话用于测试。".format(i) for i in range(20)]
        para = "".join(sentences)
        with _suppress():
            chunks = np.split_into_chunks(para, chunk_size=50)
            chunks_dir = np.save_chunks(chunks, self.tmpdir)
        manifest_path = Path(chunks_dir) / "manifest.json"
        self.assertTrue(manifest_path.exists())
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(len(manifest), len(chunks))
        for entry in manifest:
            self.assertIn("is_continuation", entry)
            self.assertIn("chunk_id", entry)
            self.assertIn("char_count", entry)
            self.assertIn("input_file", entry)
        # 验证 is_continuation 值与分片一致
        for entry, chunk in zip(manifest, chunks):
            self.assertEqual(entry["is_continuation"], chunk.is_continuation)

    def test_chunk_dirs_created(self):
        """save_chunks 创建 in/out/error 目录"""
        text = "测试文本。"
        with _suppress():
            chunks = np.split_into_chunks(text)
            chunks_dir = np.save_chunks(chunks, self.tmpdir)
        for sub in ["in", "out", "error"]:
            self.assertTrue((Path(chunks_dir) / sub).exists())


if __name__ == "__main__":
    unittest.main()
