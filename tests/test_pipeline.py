# -*- coding: utf-8 -*-
"""主流程 proofread 测试（跳过需 pycorrector 的纠错步骤，验证流程/保护/可关开关）"""

import sys
import os
import unittest
import tempfile
import shutil
from io import StringIO
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import novel_proofreader as np


class TestProofreadPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="np_pipe_")
        self.work = tempfile.mkdtemp(prefix="np_work_")
        self.src = os.path.join(self.tmp, "novel.txt")
        self.out = os.path.join(self.tmp, "out.txt")
        # 正文行均 >20 字符，避免被"连续短行块广告检测"误判（贴近真实小说段落）
        text = ("第一章 开端\n"
                "这是一段正常的小说正文内容，讲述了一个精彩而曲折的故事情节。\n"
                "主角独自一人走在回家的路上，看见了远方连绵起伏的群山与晚霞。\n"
                "求月票\n请收藏本书\n求推荐\n"
                "夜已经很深了，他回到家中简单洗漱之后便躺下休息进入梦乡。\n")
        with open(self.src, "w", encoding="utf-8") as f:
            f.write(text)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)

    def _run(self, src=None, out=None, work=None, **kw):
        kw.setdefault("skip_spellcheck", True)
        kw.setdefault("skip_punctuation", True)
        kw.setdefault("skip_format", True)
        with redirect_stdout(StringIO()):
            return np.proofread(src or self.src, out or self.out, work_dir=work or self.work, **kw)

    def test_end_to_end_ads_removed_content_kept(self):
        self._run()
        with open(self.out, encoding="utf-8") as f:
            out = f.read()
        self.assertNotIn("求月票", out)
        self.assertNotIn("请收藏本书", out)
        self.assertIn("主角独自一人走在回家的路上", out)
        self.assertIn("夜已经很深了", out)

    def test_integrity_report_created(self):
        self._run()
        self.assertTrue(os.path.exists(os.path.join(self.work, "integrity_report.txt")))

    def test_workdir_home_refused(self):
        home = os.path.expanduser("~")
        with self.assertRaises(SystemExit):
            with redirect_stdout(StringIO()):
                np.proofread(self.src, self.out, work_dir=home,
                             skip_spellcheck=True, skip_punctuation=True, skip_format=True)

    def test_workdir_root_refused(self):
        with self.assertRaises(SystemExit):
            with redirect_stdout(StringIO()):
                np.proofread(self.src, self.out, work_dir="/",
                             skip_spellcheck=True, skip_punctuation=True, skip_format=True)


class TestKeepFlags(unittest.TestCase):
    """--keep-blank-lines / --keep-separators 可关开关"""

    def test_keep_blank_lines_off_collapses(self):
        td = tempfile.mkdtemp(prefix="np_keep_")
        try:
            p = os.path.join(td, "x.txt")
            content = "第一段内容。\n\n\n\n\n第二段内容。\n"  # 4+ 连续换行
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
            out = np.fix_encoding(p, "utf-8", collapse_newlines=True)
            self.assertNotIn("\n\n\n\n", out)  # 默认折叠
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_keep_blank_lines_on_preserves(self):
        td = tempfile.mkdtemp(prefix="np_keep_")
        try:
            p = os.path.join(td, "x.txt")
            content = "第一段内容。\n\n\n\n\n第二段内容。\n"
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
            out = np.fix_encoding(p, "utf-8", collapse_newlines=False)
            self.assertIn("\n\n\n\n", out)  # 关闭折叠则保留大段空行
        finally:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
