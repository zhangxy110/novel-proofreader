#!/usr/bin/env python3
"""
小说校对工具 - 全流程清洗脚本（增强版）
步骤：内容保护 → 编码检测 → 广告过滤 → 智能分片 → 并行校对（中文纠错+标点纠错+排版） → 合并整合 → 完整性校验

深度集成 pycorrector（多模型级联中文纠错）和 AutoCorrect（标点标准化）。
"""

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple, Optional, Dict, Any

# 模块级 logger，供新增函数使用（渐进式迁移，保留现有 print 不变）
logger = logging.getLogger("novel_proofreader")


def setup_logging(log_level: str = "INFO", log_file: Optional[str] = None) -> None:
    """配置日志系统

    设置日志级别和输出目标（控制台和/或文件）。
    采用渐进式迁移策略：仅在新增函数和关键位置使用 logger，
    保留现有 print 语句不变。

    Args:
        log_level: 日志级别字符串（DEBUG/INFO/WARNING/ERROR）
        log_file: 日志文件路径；为 None 时仅输出到控制台
    """
    level_map = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
    }
    level = level_map.get(log_level.upper(), logging.INFO)

    handlers: List[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for handler in handlers:
        handler.setFormatter(formatter)

    logger.setLevel(level)
    # 清除旧 handler 避免重复输出
    logger.handlers.clear()
    for handler in handlers:
        logger.addHandler(handler)
    logger.debug(f"日志系统已初始化: level={log_level}, file={log_file}")


def _get_progress_bar(iterable, total=None, desc=""):
    """获取进度条迭代器

    若 tqdm 库可用则使用 tqdm 进度条，否则降级为普通迭代。
    用于分片校对、段落遍历、LLM 分块调用等场景的可视化进度。

    Args:
        iterable: 可迭代对象
        total: 总数；为 None 时由 tqdm 自动推断
        desc: 进度条描述文本

    Returns:
        迭代器（tqdm 或原始可迭代对象）
    """
    try:
        from tqdm import tqdm
        return tqdm(iterable, total=total, desc=desc, ncols=80)
    except ImportError:
        return iterable


# ============================================================
# 步骤 0：内容保护
# ============================================================

class IntegrityTracker:
    """追踪每一步的哈希值，防止内容丢失"""

    def __init__(self, work_dir: str):
        self.work_dir = Path(work_dir)
        self.backup_dir = self.work_dir / "backup"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.hashes: Dict[str, Dict[str, Any]] = {}
        self.warnings: List[str] = []

    def backup_original(self, input_path: str) -> str:
        backup_path = self.backup_dir / "original.txt"
        shutil.copy2(input_path, backup_path)
        hash_val = self._sha256_file(backup_path)
        self.hashes["original"] = {
            "path": str(backup_path), "sha256": hash_val,
            "size_bytes": os.path.getsize(backup_path),
            "char_count": self._char_count(backup_path),
        }
        print(f"[内容保护] 原始备份: {backup_path}")
        print(f"[内容保护] SHA256: {hash_val[:16]}... 字符数: {self.hashes['original']['char_count']}")
        return str(backup_path)

    def record_step(self, step_name: str, text: str, prev_step: str = "original",
                    stats: Optional[Dict[str, Any]] = None) -> str:
        step_file = self.backup_dir / f"{step_name}.txt"
        with open(step_file, "w", encoding="utf-8") as f:
            f.write(text)
        hash_val = self._sha256_file(step_file)
        char_count = len(text)
        self.hashes[step_name] = {"path": str(step_file), "sha256": hash_val, "char_count": char_count,
                                   "para_count": len(text.split("\n\n")) if text else 0,
                                   "stats": stats or {}}
        if prev_step in self.hashes:
            prev_chars = self.hashes[prev_step]["char_count"]
            if prev_chars > 0:
                # 保留符号，便于区分增减；阈值判断用绝对值
                signed_ratio = (char_count - prev_chars) / prev_chars
                ratio = abs(signed_ratio)
                if ratio > 0.10:
                    msg = (f"[内容保护] ⚠️ '{step_name}' 步骤后字符数变化 {signed_ratio:+.1%} "
                           f"({prev_chars} → {char_count})，请检查")
                    self.warnings.append(msg)
                    print(msg)
                else:
                    print(f"[内容保护] '{step_name}' 完成，字符数: {char_count} (变化 {signed_ratio:+.1%})")
        return hash_val

    def save_hashes(self):
        hash_file = self.backup_dir / "hashes.json"
        with open(hash_file, "w", encoding="utf-8") as f:
            json.dump(self.hashes, f, indent=2, ensure_ascii=False)
        print(f"[内容保护] 哈希记录已保存: {hash_file}")

    def generate_report(self, output_path: str) -> str:
        report_path = self.work_dir / "integrity_report.txt"
        lines = ["=" * 60, "小说校对 - 完整性校验报告", "=" * 60,
                  f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
        lines.append("--- 各步骤哈希记录 ---")
        for step, info in self.hashes.items():
            para = info.get("para_count", "N/A")
            lines.append(f"  [{step}] SHA256: {info['sha256']}  字符数: {info['char_count']}  段落数: {para}")
        lines.append("")
        if "original" in self.hashes:
            output_chars = self._char_count(output_path)
            original_chars = self.hashes["original"]["char_count"]
            ratio = (output_chars - original_chars) / original_chars if original_chars > 0 else 0
            lines.append("--- 最终对比 ---")
            lines.append(f"  原始字符数: {original_chars}")
            lines.append(f"  输出字符数: {output_chars}")
            lines.append(f"  差异率:     {ratio:+.2%}")
            lines.append("  ⚠️ 警告: 字符数变化超过 5%，建议人工复核" if abs(ratio) > 0.05 else "  ✓ 字符数变化在正常范围内")
        if self.warnings:
            lines.append("")
            lines.append("--- 警告信息 ---")
            for w in self.warnings:
                lines.append(f"  {w}")
        report_text = "\n".join(lines)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report_text)
        print(f"[内容保护] 校验报告: {report_path}")
        return str(report_path)

    @staticmethod
    def _sha256_file(file_path: str) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    @staticmethod
    def _char_count(file_path: str) -> int:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return len(f.read())


# ============================================================
# 步骤 1：编码检测与乱码修复
# ============================================================

def detect_encoding(file_path: str) -> str:
    try:
        import chardet
        with open(file_path, "rb") as f:
            raw = f.read(200_000)
        result = chardet.detect(raw)
        encoding = result.get("encoding", "utf-8")
        confidence = result.get("confidence", 0)
        # GB2312 / GBK 是 GB18030 的子集，统一升级到 GB18030，避免丢字
        if encoding and encoding.lower() in ("gb2312", "gbk", "ascii"):
            upgraded = "gb18030" if encoding.lower() != "ascii" else encoding
            if upgraded != encoding:
                print(f"[编码检测] {encoding} 升级为超集 {upgraded}（避免丢字）")
                encoding = upgraded
        print(f"[编码检测] 检测到 {encoding} (置信度 {confidence:.2%})")
        return encoding
    except ImportError:
        return _try_common_encodings(file_path)


def _try_common_encodings(file_path: str) -> str:
    # 优先尝试超集，避免 GB2312/GBK 解码失败丢字
    for enc in ["utf-8", "gb18030", "utf-16", "big5"]:
        try:
            with open(file_path, "r", encoding=enc) as f:
                f.read(5000)
            print(f"[编码检测] 成功使用 {enc}")
            return enc
        except (UnicodeDecodeError, UnicodeError):
            continue
    return "utf-8"


def fix_encoding(file_path: str, encoding: str, collapse_newlines: bool = True) -> str:
    try:
        with open(file_path, "r", encoding=encoding) as f:
            text = f.read()
    except (UnicodeDecodeError, UnicodeError):
        with open(file_path, "r", encoding=encoding, errors="replace") as f:
            text = f.read()
        print("[编码修复] 使用了替换模式处理无法解码的字符")
    # 去除 BOM（UTF-8/UTF-16 文件头可能残留）
    if text.startswith("\ufeff"):
        text = text[1:]
        print("[编码修复] 已移除 BOM 标记")
    text = text.replace("\ufffd", "").replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 连续 4+ 换行折叠为 2 个空行；可用 --keep-blank-lines 关闭（保留作者大段留白）
    if collapse_newlines:
        text = re.sub(r"\n{4,}", "\n\n\n", text)
    print(f"[编码修复] 完成，字符数: {len(text)}")
    return text


# ============================================================
# 步骤 2：广告内容过滤
# ============================================================

def _load_ad_patterns(custom_path: Optional[str] = None) -> List[Tuple[str, str]]:
    """加载广告过滤正则模式列表

    返回内置默认模式列表。若提供 custom_path，则从外部文件加载
    自定义模式并追加到列表末尾。

    外部文件格式：每行一条，用制表符分隔正则和描述，
    格式为 `正则\t描述`；# 开头的行视为注释跳过。
    无效正则会跳过并打印警告。

    Args:
        custom_path: 外部自定义广告模式文件路径；为 None 时仅返回内置模式

    Returns:
        [(正则字符串, 描述), ...] 模式列表
    """
    patterns = [
        (r"https?://\S+", "URL链接"),
        (r"www\.\S+\.(com|net|cn|org|cc|me|info)", "网址"),
        (r"更多(精彩|好看|热门).{0,10}(小说|内容)", "推广语"),
        (r"请(关注|收藏|推荐|支持|订阅|分享)", "推广语"),
        (r"求(收藏|推荐|月票|打赏|订阅|鲜花)", "推广语"),
        (r"(收藏|推荐|月票|打赏|订阅|鲜花).{0,3}本书", "推广语"),
        (r"(求|给).{0,2}(本书|作者).{0,3}(收藏|推荐|月票|打赏|订阅)", "推广语"),
        (r"谢(谢|过).*(支持|收藏|推荐|打赏|月票)", "推广语"),
        (r"最新(章节|更新).{0,10}(最快|首发|抢先)", "网站标语"),
        (r"更新(最快|稳定|及时).{0,10}(小说|网站|阅读)", "网站标语"),
        (r"本章未完.*请(点击|翻页|继续)", "翻页提示"),
        (r"手机(用户|阅读).*请(访问|浏览|打开)", "手机提示"),
        (r"电脑(访问|阅读).*更(好|快|方便)", "电脑提示"),
        (r"如(有|发现).*(乱码|错字|错误).*(请|告知|反馈)", "纠错提示"),
        (r"(笔趣阁|顶点小说|笔下文学|全本小说网|飘天文学|飞卢小说|书包网|看啦又看|宜搜小说|书旗小说)", "盗版站名"),
        (r"(txt|TXT).*(下载|全集|全本|打包|精校|校对)", "下载提示"),
        (r"(下载|打包).*(txt|TXT|全集|全本)", "下载提示"),
        (r"本书.*(来自|转载|出自|来源)", "来源声明"),
        (r"欢迎.*(读者|书友|朋友).*(阅读|光临|收藏)", "欢迎语"),
        (r"(如果|若).*(喜欢|觉得不错).*(请|记得|帮忙)", "推广引导"),
        (r"^[=＝\-－\*·#＃~～＿_]{3,}$", "分隔线"),
        (r"^[\d\s\.\-,，、]+$", "纯数字行"),
        (r"^[^\u4e00-\u9fff\w]{5,}$", "纯符号行"),
    ]
    if custom_path:
        loaded = 0
        skipped = 0
        try:
            with open(custom_path, "r", encoding="utf-8") as f:
                for lineno, raw_line in enumerate(f, 1):
                    line = raw_line.rstrip("\n")
                    if not line.strip() or line.strip().startswith("#"):
                        continue
                    parts = line.split("\t", 1)
                    if len(parts) < 2:
                        # 无制表符时，整行作为正则，描述留空
                        regex_str, desc = parts[0], "自定义"
                    else:
                        regex_str, desc = parts[0], parts[1]
                    try:
                        re.compile(regex_str)
                        patterns.append((regex_str, desc))
                        loaded += 1
                    except re.error as e:
                        skipped += 1
                        msg = f"[广告过滤] 自定义模式第 {lineno} 行正则无效，已跳过: {regex_str} ({e})"
                        print(msg)
                        logger.warning(msg)
            print(f"[广告过滤] 加载自定义广告模式: {loaded} 条有效, {skipped} 条跳过 (来源: {custom_path})")
        except Exception as e:
            msg = f"[广告过滤] 自定义广告模式文件加载失败: {e}"
            print(msg)
            logger.error(msg)
    return patterns


def _load_ad_whitelist(whitelist_path: Optional[str]) -> set:
    """加载广告白名单文件（每行一个保护词，含该词的行不被删除）"""
    if not whitelist_path:
        return set()
    words = set()
    try:
        with open(whitelist_path, "r", encoding="utf-8") as f:
            for line in f:
                w = line.strip()
                if w and not w.startswith("#"):
                    words.add(w)
        print(f"[广告过滤] 加载白名单: {len(words)} 个保护词")
    except Exception as e:
        print(f"[广告过滤] 白名单加载失败: {e}")
    return words


def _normalize_line(line: str) -> str:
    """归一化行内容用于模糊匹配：去除标点、空格、全半角差异"""
    return re.sub(r'[\s\W_]+', '', line, flags=re.UNICODE)


def remove_ads(text: str, whitelist: Optional[set] = None,
               custom_path: Optional[str] = None,
               remove_separators: bool = True) -> str:
    patterns = _load_ad_patterns(custom_path=custom_path)
    # 分类模式：广告专用模式用于块检测，通用格式模式仅用于单行匹配
    # 避免纯数字行/纯符号行触发块检测导致正文误删
    ad_patterns: List[Tuple[str, str]] = []
    for p, desc in patterns:
        if desc in ("纯数字行", "纯符号行"):
            continue  # 通用格式模式不参与块检测
        if not remove_separators and desc == "分隔线":
            continue  # --keep-separators：保留作者用于场景分隔的装饰线
        ad_patterns.append((p, desc))
    whitelist = whitelist or set()
    lines = text.split("\n")
    cleaned_lines = []
    # 归一化行用于模糊匹配变体（如"求月票""跪求月票！"）
    line_norm_counts: dict = {}
    for line in lines:
        stripped = line.strip()
        if stripped:
            norm = _normalize_line(stripped)
            if norm:
                line_norm_counts[norm] = line_norm_counts.get(norm, 0) + 1
    REPEAT_THRESHOLD = 5
    REPEAT_MAX_LEN = 30
    removed_count = 0
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            cleaned_lines.append(lines[i]); i += 1; continue
        # 白名单保护
        if any(w in stripped for w in whitelist):
            cleaned_lines.append(lines[i]); i += 1; continue
        # 连续短行块广告检测：连续 3+ 短行(≤20字)含广告关键词 → 整块删除
        if len(stripped) <= 20 and i + 2 < len(lines):
            block = []
            j = i
            while j < len(lines) and lines[j].strip() and len(lines[j].strip()) <= 20:
                block.append(lines[j])
                j += 1
            if len(block) >= 3 and any(re.search(p, b) for b in block for p, _ in ad_patterns):
                removed_count += len(block)
                i = j
                continue
        # 模糊重复行检测（归一化后相同）：仅当该行同时命中广告正则才删，
        # 避免误删"（本章完）"等合法重复短行（这些行不匹配任何广告 pattern）
        norm = _normalize_line(stripped)
        if (line_norm_counts.get(norm, 0) >= REPEAT_THRESHOLD
                and len(stripped) <= REPEAT_MAX_LEN
                and any(re.search(p, stripped) for p, _ in ad_patterns)):
            removed_count += 1; i += 1; continue
        # 精确广告 pattern 匹配（仅用广告专用模式，避免"纯数字行/纯符号行"
        # 这类通用格式模式对单行误删，例如页码、年份、分隔线、数字表格行）
        if any(re.search(p, stripped) for p, _ in ad_patterns):
            removed_count += 1; i += 1; continue
        cleaned_lines.append(lines[i]); i += 1
    result = "\n".join(cleaned_lines)
    print(f"[广告过滤] 移除 {removed_count} 行广告（模糊匹配+跨行块检测+白名单）")
    return result


# ============================================================
# 步骤 3：智能分片
# ============================================================

@dataclass
class Chunk:
    chunk_id: int
    start_line: int
    end_line: int
    content: str
    char_count: int
    is_continuation: bool = False  # 是否是前一分片的段落内延续（超长段落切出的子分片）


def split_into_chunks(text: str, chunk_size: int = 3000) -> List[Chunk]:
    paragraphs = text.split("\n\n")
    chunks: List[Chunk] = []
    current_lines: List[str] = []
    current_chars = 0
    chunk_id = 0
    line_offset = 0
    # 标记：下一个输出的分片是否是前一分片的段落延续
    # （超长段落切分后，最后一个子分片放入 current_lines，下一次输出的分片开头仍是同一段落）
    next_is_continuation = False
    for para in paragraphs:
        para_chars = len(para)
        # 超长段落（>chunk_size*2 且无空行分割）按句号/感叹号/问号硬切分
        if para_chars > chunk_size * 2:
            # 先把当前累积的内容输出为一个分片
            if current_lines:
                content = "\n\n".join(current_lines)
                chunks.append(Chunk(chunk_id=chunk_id, start_line=line_offset,
                                    end_line=line_offset + content.count("\n"),
                                    content=content, char_count=len(content),
                                    is_continuation=next_is_continuation))
                chunk_id += 1
                line_offset += content.count("\n") + 2
                current_lines = []; current_chars = 0
                next_is_continuation = False
            # 按句末标点切分超长段落
            sub_paras = re.split(r'(?<=[。！？!?…])', para)
            sub_buf = []
            sub_chars = 0
            first_sub_chunk = True  # 超长段落的第一个子分片不是延续
            for sp in sub_paras:
                if not sp:
                    continue
                if sub_chars + len(sp) > chunk_size and sub_buf:
                    content = "".join(sub_buf)
                    chunks.append(Chunk(chunk_id=chunk_id, start_line=line_offset,
                                        end_line=line_offset + content.count("\n"),
                                        content=content, char_count=len(content),
                                        is_continuation=not first_sub_chunk))
                    chunk_id += 1
                    line_offset += content.count("\n") + 2
                    sub_buf = [sp]; sub_chars = len(sp)
                    first_sub_chunk = False
                else:
                    sub_buf.append(sp); sub_chars += len(sp)
            if sub_buf:
                content = "".join(sub_buf)
                # 超长段落的最后一个子分片放入 current_lines 继续累积
                current_lines = [content]; current_chars = len(content)
                # 如果已经产出过前面的子分片，下一次输出的分片开头仍是同一段落
                if not first_sub_chunk:
                    next_is_continuation = True
            continue
        if current_chars + para_chars > chunk_size and current_chars > 0:
            content = "\n\n".join(current_lines)
            chunks.append(Chunk(chunk_id=chunk_id, start_line=line_offset,
                                end_line=line_offset + content.count("\n"),
                                content=content, char_count=len(content),
                                is_continuation=next_is_continuation))
            chunk_id += 1
            line_offset += content.count("\n") + 2
            current_lines = [para]; current_chars = para_chars
            next_is_continuation = False
        else:
            current_lines.append(para); current_chars += para_chars
    if current_lines:
        content = "\n\n".join(current_lines)
        chunks.append(Chunk(chunk_id=chunk_id, start_line=line_offset,
                            end_line=line_offset + content.count("\n"),
                            content=content, char_count=len(content),
                            is_continuation=next_is_continuation))
    total_chars = sum(c.char_count for c in chunks)
    print(f"[分片] 共 {len(chunks)} 个分片，总字符数: {total_chars}")
    for c in chunks:
        cont_marker = " [延续]" if c.is_continuation else ""
        print(f"  分片 {c.chunk_id}: 行 {c.start_line}-{c.end_line}, {c.char_count} 字符{cont_marker}")
    return chunks


def save_chunks(chunks: List[Chunk], work_dir: str) -> Path:
    chunks_dir = Path(work_dir) / "chunks"
    # 清理上一次运行残留的分片目录，避免旧 out/ 文件被本次 merge 误读
    if chunks_dir.exists():
        shutil.rmtree(chunks_dir)
        print(f"[分片] 已清理旧分片目录: {chunks_dir}")
    in_dir = chunks_dir / "in"
    out_dir = chunks_dir / "out"
    error_dir = chunks_dir / "error"
    for d in [in_dir, out_dir, error_dir]:
        d.mkdir(parents=True, exist_ok=True)
    manifest = []
    for c in chunks:
        chunk_file = in_dir / f"{c.chunk_id:04d}.txt"
        with open(chunk_file, "w", encoding="utf-8") as f:
            f.write(c.content)
        manifest.append({"chunk_id": c.chunk_id, "start_line": c.start_line,
                         "end_line": c.end_line, "char_count": c.char_count,
                         "input_file": str(chunk_file), "status": "pending",
                         "is_continuation": c.is_continuation})
    manifest_path = chunks_dir / "manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"[分片] 分片已保存到: {in_dir}")
    return chunks_dir


# ============================================================
# 步骤 4a：中文错别字纠错（pycorrector 深度集成）
# ============================================================

class ChineseTextCorrector:
    """
    中文文本纠错器，深度集成 pycorrector + LLM API。
    多模型级联：LLM API → MacBERT → T5 → Kenlm（逐级 fallback）
    支持：音似/形似/语法/专名/成语纠错 + 自定义混淆集 + 简繁转换
    """

    # 类级模型缓存：避免分片模式重复加载本地模型（MacBERT ~500MB）
    # key = (model_name, custom_confusion, proper_name_path, language_model_path)
    # value = {"model": model_obj, "type": model_type_str}
    _MODEL_CACHE: Dict[tuple, Dict[str, Any]] = {}
    _MODEL_CACHE_LOCK = threading.Lock()  # 保护模型缓存的并发写入（proofread_chunk 可被外部并行调用）

    def __init__(self, model: str = "macbert",
                 custom_confusion: Optional[str] = None,
                 proper_name_path: Optional[str] = None,
                 language_model_path: Optional[str] = None,
                 llm_api_base: Optional[str] = None,
                 llm_api_key: Optional[str] = None,
                 llm_model_name: str = "deepseek-chat",
                 llm_context_window: int = 16000,
                 llm_temperature: float = 0.1):
        self.model_name = model
        self.custom_confusion = custom_confusion
        self.proper_name_path = proper_name_path
        self.language_model_path = language_model_path
        self.llm_api_base = llm_api_base
        self.llm_api_key = llm_api_key
        self.llm_model_name = llm_model_name
        self.llm_context_window = llm_context_window
        self.llm_temperature = llm_temperature
        self.corrector = None
        self.corrector_type = "unknown"
        self._stats: Dict[str, int] = defaultdict(int)
        self._initialized = False

    def _init_corrector(self):
        """初始化纠错器，按优先级尝试加载模型"""
        if self._initialized:
            return

        # LLM 模式：优先使用大语言模型 API
        if self.model_name == "llm":
            if self._try_load_llm():
                self._initialized = True
                return
            # LLM 不可用，回退到 pycorrector
            print("[中文纠错] LLM 不可用，回退到本地模型...")

        # 尝试加载 pycorrector
        try:
            import pycorrector
            self._pycorrector = pycorrector
        except ImportError:
            print("[中文纠错] pycorrector 未安装，纠错功能不可用")
            print("[中文纠错] 安装命令（建议在虚拟环境中）: pip install pycorrector")
            self._initialized = True
            return

        # 构建 kwargs
        kwargs = {}
        if self.custom_confusion:
            kwargs["custom_confusion_path_or_dict"] = self.custom_confusion
        if self.proper_name_path:
            kwargs["proper_name_path"] = self.proper_name_path
        if self.language_model_path:
            kwargs["language_model_path"] = self.language_model_path

        if self.model_name == "macbert":
            self._try_load_macbert(kwargs)
        elif self.model_name == "t5":
            self._try_load_t5(kwargs)
        elif self.model_name == "kenlm":
            self._try_load_kenlm(kwargs)
        elif self.model_name in ("qwen2.5", "qwen3", "gpt"):
            self._try_load_gpt(kwargs)
        else:
            self._try_load_macbert(kwargs)

        self._initialized = True

    def _try_load_llm(self) -> bool:
        """尝试加载 LLM 纠错器"""
        api_key = self.llm_api_key or os.environ.get("LLM_API_KEY", "")
        api_base = self.llm_api_base or os.environ.get("LLM_API_BASE", "")
        if not api_base:
            print("[中文纠错] LLM 模式需要 --llm-api-base 参数或 LLM_API_BASE 环境变量")
            return False
        try:
            self._llm_corrector = LLMCorrector(
                api_base=api_base,
                api_key=api_key,
                model_name=self.llm_model_name,
                context_window=self.llm_context_window,
                temperature=self.llm_temperature,
            )
            if self._llm_corrector._available:
                self.corrector_type = "llm"
                self.corrector = self._llm_corrector  # 兼容 correct 接口
                return True
        except Exception as e:
            print(f"[中文纠错] LLM 初始化失败: {e}")
        return False

    def _get_cached_model(self, loader_fn, loader_name: str) -> Tuple[Any, str]:
        """从缓存获取或加载本地模型，避免分片模式重复加载
        返回 (model, model_type) 元组；加载失败返回 (None, "")
        """
        cache_key = (self.model_name, self.custom_confusion,
                     self.proper_name_path, self.language_model_path)
        if cache_key in ChineseTextCorrector._MODEL_CACHE:
            cached = ChineseTextCorrector._MODEL_CACHE[cache_key]
            print(f"[中文纠错] ✓ 复用已加载的 {cached['type']} 模型（缓存）")
            return cached["model"], cached["type"]
        model, mtype = loader_fn()
        if model is not None:
            with ChineseTextCorrector._MODEL_CACHE_LOCK:
                ChineseTextCorrector._MODEL_CACHE[cache_key] = {"model": model, "type": mtype}
        return model, mtype

    def _try_load_macbert(self, kwargs):
        def _load():
            try:
                from pycorrector import MacBertCorrector
                m = MacBertCorrector("shibing624/macbert4csc-base-chinese", **kwargs)
                print("[中文纠错] ✓ MacBERT 模型加载成功 (CPU可用，F1≈0.40)")
                return m, "macbert"
            except Exception as e:
                print(f"[中文纠错] MacBERT 加载失败: {e}，尝试 T5...")
                return self._load_t5_fallback(kwargs)
        model, mtype = self._get_cached_model(_load, "MacBERT")
        if model is not None:
            self.corrector = model
            self.corrector_type = mtype

    def _load_t5_fallback(self, kwargs) -> Tuple[Any, str]:
        """MacBERT 失败后的 T5 回退加载（供 _load() 内部调用，返回 (model, type)）"""
        try:
            from pycorrector import T5Corrector
            m = T5Corrector(**kwargs)
            print("[中文纠错] ✓ T5 模型加载成功（MacBERT 不可用，回退）")
            return m, "t5"
        except Exception as e:
            print(f"[中文纠错] T5 加载失败: {e}，尝试 Kenlm...")
            return self._load_kenlm_fallback(kwargs)

    def _load_kenlm_fallback(self, kwargs) -> Tuple[Any, str]:
        """T5 失败后的 Kenlm 回退加载（返回 (model, type)，失败则 (None, "")）"""
        try:
            from pycorrector import Corrector
            m = Corrector(**kwargs)
            print("[中文纠错] ✓ Kenlm 统计模型加载成功（轻量，CPU可用）")
            return m, "kenlm"
        except Exception as e:
            print(f"[中文纠错] Kenlm 加载失败: {e}")
            return None, ""

    def _try_load_t5(self, kwargs):
        def _load():
            try:
                from pycorrector import T5Corrector
                m = T5Corrector(**kwargs)
                print("[中文纠错] ✓ T5 模型加载成功")
                return m, "t5"
            except Exception as e:
                print(f"[中文纠错] T5 加载失败: {e}，尝试 Kenlm...")
                return self._load_kenlm_fallback(kwargs)
        model, mtype = self._get_cached_model(_load, "T5")
        if model is not None:
            self.corrector = model
            self.corrector_type = mtype

    def _try_load_kenlm(self, kwargs):
        def _load():
            try:
                from pycorrector import Corrector
                m = Corrector(**kwargs)
                print("[中文纠错] ✓ Kenlm 统计模型加载成功 (轻量，CPU可用)")
                return m, "kenlm"
            except Exception as e:
                print(f"[中文纠错] Kenlm 加载失败: {e}")
                return None, ""
        model, mtype = self._get_cached_model(_load, "Kenlm")
        if model is not None:
            self.corrector = model
            self.corrector_type = mtype

    def _try_load_gpt(self, kwargs):
        def _load():
            try:
                from pycorrector import MacBertCorrector
                m = MacBertCorrector("shibing624/macbert4csc-base-chinese", **kwargs)
                print(f"[中文纠错] 注意: 请求的本地模型 '{self.model_name}' 当前未实现，"
                      f"已回退到 MacBERT 本地模型（如需更高精度可用 --model llm 接入大模型 API）")
                return m, "macbert"
            except Exception:
                return self._load_kenlm_fallback(kwargs)
        model, mtype = self._get_cached_model(_load, "GPT(fallback MacBERT)")
        if model is not None:
            self.corrector = model
            self.corrector_type = mtype

    # ---- 错误类型分类 ----
    @staticmethod
    def _classify_error_type(error_word: str, correct_word: str) -> str:
        """根据错误词和正确词的关系推断错误类型"""
        if not error_word or not correct_word:
            return "未知"
        if error_word == correct_word:
            return "无变化"
        # 长度不同 → 语法/多字少字（必须先于音似判断，避免"西安"vs"先"这类
        # 拼音串相同但长度不同的词被误判为音似）
        if len(error_word) != len(correct_word):
            return "语法(多字/少字)"
        # 相同长度下的差异字符数
        diff_count = sum(1 for a, b in zip(error_word, correct_word) if a != b)
        # 成语/固定搭配：4字且仅1字不同（典型成语错字，原逻辑因形似前置而不可达，此处前置）
        if len(error_word) == 4 and diff_count == 1:
            return "成语/固定搭配"
        # 音似判断：拼音相同（长度已确保相同，避免多字少字误判）
        try:
            from pypinyin import lazy_pinyin
            e_py = ''.join(lazy_pinyin(error_word))
            c_py = ''.join(lazy_pinyin(correct_word))
            if e_py == c_py:
                return "音似"
        except ImportError:
            pass
        # 形似判断：字符形状相近（长度相同且仅差1-2个字符）
        if diff_count <= 2:
            return "形似"
        return "语法"

    def correct(self, text: str) -> Dict[str, Any]:
        """
        纠错并返回详细结果。
        返回: {"target": str, "errors": [...], "error_count": int, "error_types": {...}}
        """
        self._init_corrector()
        if self.corrector is None or not text.strip():
            return {"target": text, "errors": [], "error_count": 0, "error_types": {}}

        if len(text.strip()) < 5:
            return {"target": text, "errors": [], "error_count": 0, "error_types": {}}

        try:
            result = self.corrector.correct(text.strip())
        except Exception as e:
            print(f"[中文纠错] 纠错异常: {e}")
            return {"target": text, "errors": [], "error_count": 0, "error_types": {}}

        if isinstance(result, dict):
            target = result.get("target", text)
            errors = result.get("errors", [])
        elif isinstance(result, (list, tuple)):
            # 某些模型返回 tuple: (target, errors)
            target = result[0] if len(result) > 0 else text
            errors = result[1] if len(result) > 1 else []
        else:
            target = str(result) if result else text
            errors = []

        # 统计错误类型
        error_types = defaultdict(int)
        for err in errors:
            if isinstance(err, (list, tuple)) and len(err) >= 2:
                etype = self._classify_error_type(str(err[0]), str(err[1]))
                error_types[etype] += 1
                self._stats[etype] += 1

        self._stats["total_errors"] += len(errors)
        self._stats["total_sentences"] += 1

        return {"target": target, "errors": errors, "error_count": len(errors),
                "error_types": dict(error_types)}

    def correct_text(self, text: str) -> str:
        """批量纠错，分段落处理，返回纠正后的文本"""
        self._init_corrector()
        if self.corrector is None:
            return text

        # LLM 模式：直接委托给 LLMCorrector（自带批量分块逻辑）
        if self.corrector_type == "llm" and hasattr(self, '_llm_corrector'):
            return self._llm_corrector.correct_text(text)

        # 本地模型模式：逐段落处理
        paragraphs = text.split("\n\n")
        corrected_paras = []
        total_errors = 0

        # 使用进度条遍历段落（tqdm 不可用时降级为普通迭代）
        para_iter = _get_progress_bar(enumerate(paragraphs), total=len(paragraphs), desc="中文纠错")
        for i, para in para_iter:
            if not para.strip() or len(para.strip()) < 5:
                corrected_paras.append(para)
                continue
            result = self.correct(para)
            corrected_paras.append(result["target"])
            total_errors += result["error_count"]
            if (i + 1) % 50 == 0:
                print(f"[中文纠错] 已处理 {i + 1}/{len(paragraphs)} 段落，发现 {total_errors} 处错误")

        result_text = "\n\n".join(corrected_paras)
        print(f"[中文纠错] 完成，模型: {getattr(self, 'corrector_type', 'unknown')}，"
              f"共发现 {total_errors} 处疑似错误")
        if self._stats:
            print(f"[中文纠错] 错误类型分布: {dict(self._stats)}")
        return result_text

    def detect_only(self, text: str) -> List[Dict[str, Any]]:
        """仅检测错误位置，不纠正（用于预览）"""
        self._init_corrector()
        if self.corrector is None:
            return []
        if not hasattr(self.corrector, 'detect'):
            # LLM 模式不支持逐处检测，明确提示而非静默返回空
            if self.corrector_type == "llm":
                print("[中文纠错] LLM 模式不支持 detect_only（仅检测不纠正），请用本地模型")
            return []
        try:
            errors = self.corrector.detect(text)
            return [{"word": e[0], "start": e[1], "end": e[2], "type": e[3]} for e in errors]
        except Exception:
            return []

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)


# ============================================================
# 步骤 4a-LLM：大语言模型中文纠错（OpenAI 兼容 API）
# 支持 DeepSeek / GLM / 任意 OpenAI 兼容接口
# ============================================================

# ---- LLM 纠错 Prompt 模板 ----

LLM_CORRECTION_SYSTEM_PROMPT = """你是一个专业的中文小说校对助手。你的任务是纠正文本中的错别字、语法错误和标点符号错误。

规则：
1. 只纠正错误，不要改写内容、润色文风或改变原意
2. 保持原文的写作风格、语气和叙事节奏
3. 保留所有段落结构、空行和换行
4. 将中文语境中的英文标点（,.;:?!）转换为中文标点（，。；：？！）
5. 直接输出纠正后的完整文本，不要添加任何解释、说明或标记
6. 如果某处没有错误，保持原样，不要做任何改动"""

LLM_CORRECTION_USER_TEMPLATE = "请校对以下小说文本，直接返回纠正后的完整文本：\n\n{text}"

LLM_CORRECTION_USER_TEMPLATE_WITH_CONTEXT = (
    "以下是前文片段（仅供参考，不要纠错也不要输出）：\n\n{context}\n\n"
    "请校对以下小说文本，直接返回纠正后的完整文本（不要输出前文片段）：\n\n{text}"
)


class LLMCorrector:
    """
    大语言模型纠错器。
    通过 OpenAI 兼容 API 调用大模型（DeepSeek / GLM 等）进行中文纠错。
    特点：无需本地 GPU，纠错质量高，可处理复杂语境，同时完成错别字+标点纠错。
    """

    def __init__(self, api_base: str, api_key: str, model_name: str = "deepseek-chat",
                 max_tokens: int = 4096, temperature: float = 0.1,
                 timeout: int = 120, max_retries: int = 3,
                 context_window: int = 16000):
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        # 模型上下文窗口（输入+输出总 token 上限），用于估算输入分块预算
        self.context_window = context_window
        self._stats: Dict[str, int] = defaultdict(int)
        self._available = False
        # 并发调用 API 时保护 _stats 的读-改-写
        import threading
        self._stats_lock = threading.Lock()
        self._init_check()

    def _init_check(self):
        """检查配置完整性（不发起真实请求，连通性在首次调用时验证）"""
        if not self.api_key:
            print("[LLM纠错] 未设置 API Key，LLM 纠错不可用")
            print("[LLM纠错] 设置方式: --llm-api-key <your_key> 或环境变量 LLM_API_KEY")
            return
        try:
            import json as _json
            import urllib.request as _req
            self._json = _json
            self._req = _req
            self._available = True
            # 此处仅校验配置就绪，并不代表 API 可达；连通性在首次调用时才验证
            print(f"[LLM纠错] ✓ LLM 已配置: {self.model_name} @ {self.api_base}（连通性待首次调用验证）")
        except Exception as e:
            print(f"[LLM纠错] 初始化失败: {e}")

    def _build_payload(self, text: str) -> bytes:
        """预构建 API 请求的 JSON payload（CPU 操作，与 API 调用解耦）"""
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": LLM_CORRECTION_SYSTEM_PROMPT},
                {"role": "user", "content": LLM_CORRECTION_USER_TEMPLATE.format(text=text)},
            ],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        return self._json.dumps(payload).encode("utf-8")

    def _build_payload_with_context(self, chunk: str, context: str) -> bytes:
        """预构建带前文上下文的 API 请求 payload

        将前一块原文的最后若干段作为上下文附带在 prompt 中，
        帮助 LLM 理解上下文语境以提升纠错一致性。
        上下文仅供 LLM 参考，要求模型不纠错也不输出前文。

        Args:
            chunk: 当前待校对的文本块
            context: 前文上下文片段（原文，非纠错后文本）

        Returns:
            JSON 编码的 payload bytes
        """
        if context and context.strip():
            user_content = LLM_CORRECTION_USER_TEMPLATE_WITH_CONTEXT.format(
                context=context, text=chunk
            )
        else:
            user_content = LLM_CORRECTION_USER_TEMPLATE.format(text=chunk)
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": LLM_CORRECTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        return self._json.dumps(payload).encode("utf-8")

    def _call_api(self, text: str) -> Optional[str]:
        """调用 OpenAI 兼容 API，返回纠正后的文本（便捷方法：构建 payload + 发送）"""
        if not self._available:
            return None
        return self._call_api_with_payload(self._build_payload(text))

    def _call_api_with_payload(self, payload_bytes: bytes) -> Optional[str]:
        """发送预构建的 payload 到 API，返回纠正后的文本（纯 I/O 操作）"""
        if not self._available:
            return None

        url = f"{self.api_base}/chat/completions"

        for attempt in range(self.max_retries):
            try:
                req = self._req.Request(url, data=payload_bytes, method="POST")
                req.add_header("Content-Type", "application/json")
                req.add_header("Authorization", f"Bearer {self.api_key}")

                with self._req.urlopen(req, timeout=self.timeout) as resp:
                    result = self._json.loads(resp.read().decode("utf-8"))

                choice = result["choices"][0]
                content = choice["message"]["content"]
                # 检测输出被 max_tokens 截断，避免残缺文本被当作纠错结果静默丢正文
                finish_reason = choice.get("finish_reason")
                if finish_reason == "length":
                    print(f"[LLM纠错] ⚠️ 输出被 max_tokens 截断 (finish_reason=length)，"
                          f"本块回退原文以保证内容完整")
                    with self._stats_lock:
                        self._stats["truncated"] += 1
                    return None
                with self._stats_lock:
                    self._stats["api_calls"] += 1
                    self._stats["total_tokens"] += result.get("usage", {}).get("total_tokens", 0)
                # 只去除尾部多余换行，保留头部空白（避免丢失段落缩进/分片边界格式）
                return content.rstrip('\n')

            except Exception as e:
                # 区分错误类型：认证错误不重试，限流指数退避，其他正常重试
                from urllib.error import HTTPError
                if isinstance(e, HTTPError):
                    code = e.code
                    if code in (401, 403):
                        print(f"[LLM纠错] 认证失败 (HTTP {code})，不重试，请检查 API Key")
                        with self._stats_lock:
                            self._stats["auth_errors"] += 1
                        return None
                    elif code == 429:
                        wait = (2 ** attempt) * 2  # 指数退避: 2s, 4s, 8s
                        print(f"[LLM纠错] 限流 (HTTP 429)，{wait}s 后重试 (尝试 {attempt + 1}/{self.max_retries})")
                        if attempt < self.max_retries - 1:
                            time.sleep(wait)
                        continue
                    else:
                        print(f"[LLM纠错] HTTP {code} 错误 (尝试 {attempt + 1}/{self.max_retries}): {e}")
                else:
                    wait = (attempt + 1) * 2
                    print(f"[LLM纠错] API 调用失败 (尝试 {attempt + 1}/{self.max_retries}): {e}")
                if attempt < self.max_retries - 1 and not isinstance(e, HTTPError):
                    print(f"[LLM纠错] {wait}s 后重试...")
                    time.sleep(wait)
                elif attempt < self.max_retries - 1 and isinstance(e, HTTPError) and e.code not in (401, 403, 429):
                    print(f"[LLM纠错] {wait}s 后重试...")
                    time.sleep(wait)

        print("[LLM纠错] API 调用全部失败，回退到原文")
        return None

    def correct_text(self, text: str) -> str:
        """
        LLM 批量纠错。
        自动将文本按 token 上限分块，逐块调用 API 后拼接。
        """
        if not self._available or not text.strip():
            return text

        # 输入 token 预算 = 上下文窗口 - 输出预算(max_tokens) - 系统提示词余量
        # 中文约 1.5 字符/token；原实现误用 max_tokens（输出上限）约束输入，已修正
        prompt_overhead = 200  # 系统提示词 + 模板开销的粗略余量
        input_budget_tokens = max(self.context_window - self.max_tokens - prompt_overhead, 512)
        safe_limit_chars = int(input_budget_tokens * 1.5)  # token → 字符
        est_input_chars = len(text)

        if est_input_chars <= safe_limit_chars:
            # 单次调用
            print(f"[LLM纠错] 单次调用，文本长度: {len(text)} 字符（输入预算 ~{safe_limit_chars} 字符）")
            result = self._call_api(text)
            if result is None:
                return text
            return result
        else:
            # 分块调用
            return self._batch_correct(text, input_budget_tokens)

    def _batch_correct(self, text: str, safe_limit: int) -> str:
        """分块调用 LLM，预构建所有 payload 后流式发送（方案B：减少串行等待时间）"""
        paragraphs = text.split("\n\n")
        chunks = []
        current_chunk = []
        current_chars = 0
        chunk_max_chars = int(safe_limit * 1.5)

        for para in paragraphs:
            if current_chars + len(para) > chunk_max_chars and current_chunk:
                chunks.append("\n\n".join(current_chunk))
                current_chunk = [para]
                current_chars = len(para)
            else:
                current_chunk.append(para)
                current_chars += len(para)
        if current_chunk:
            chunks.append("\n\n".join(current_chunk))

        print(f"[LLM纠错] 分 {len(chunks)} 块调用 API，总字符数: {len(text)}")

        # 方案B：预构建所有分块的 payload（CPU 操作前置），
        # 循环体只做纯 HTTP I/O，消除串行路径上的 JSON 序列化开销
        # 上下文增强：每块附带前一块原文的最后2段作为上下文（从原文提取，保持并行能力）
        payloads = []
        # 使用进度条构建 payload
        payload_iter = _get_progress_bar(enumerate(chunks), total=len(chunks), desc="LLM payload")
        for i, chunk in payload_iter:
            try:
                # 从原文（非纠错后文本）提取前一块的最后2段作为上下文
                context = ""
                if i > 0:
                    prev_paras = chunks[i - 1].split("\n\n")
                    prev_tail = prev_paras[-2:] if len(prev_paras) >= 2 else prev_paras
                    context = "\n\n".join(prev_tail).strip()
                payloads.append(self._build_payload_with_context(chunk, context))
            except Exception as e:
                print(f"[LLM纠错] 第 {i + 1} 块 payload 构建失败: {e}")
                payloads.append(None)

        # 并发发送各分块请求（I/O 密集，线程池可显著降低串行等待）
        # 保留分块顺序，结果按下标回填
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _do_one(idx: int):
            chunk = chunks[idx]
            print(f"[LLM纠错] 处理第 {idx + 1}/{len(chunks)} 块 ({len(chunk)} 字符)...")
            if payloads[idx] is not None:
                return idx, self._call_api_with_payload(payloads[idx]), chunk
            return idx, None, chunk

        corrected_chunks: List[Optional[str]] = [None] * len(chunks)
        # 并发数上限：min(分块数, 4)，避免对 API 造成突发压力
        concurrency = min(len(chunks), 4)
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = {pool.submit(_do_one, i): i for i in range(len(chunks))}
            # 使用进度条跟踪 as_completed
            completed_iter = _get_progress_bar(as_completed(futures), total=len(futures), desc="LLM API")
            for fut in completed_iter:
                idx, result, chunk = fut.result()
                if result is not None:
                    corrected_chunks[idx] = result
                else:
                    print(f"[LLM纠错] 第 {idx + 1} 块失败，使用原文")
                    corrected_chunks[idx] = chunk

        result = "\n\n".join(corrected_chunks)  # type: ignore[arg-type]
        print(f"[LLM纠错] 完成，共 {self._stats.get('api_calls', 0)} 次 API 调用，"
              f"总 token: {self._stats.get('total_tokens', 0)}（并发数 {concurrency}）")
        return result

    def correct(self, text: str) -> Dict[str, Any]:
        """
        与 pycorrector.correct 接口对齐，供 ChineseTextCorrector.correct 统一调用。
        LLM 不返回逐处错误明细，故 errors 为空，仅返回纠正后的 target。
        """
        target = self.correct_text(text)
        return {"target": target, "errors": [], "error_count": 0, "error_types": {}}

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)


# ---- 简繁转换 ----

def convert_traditional_to_simplified(text: str) -> str:
    """繁体转简体（优先 OpenCC 语境感知转换，回退 pycorrector 逐字映射）"""
    # 优先 OpenCC：语境感知，能正确处理"一简多繁"（如 发→發/髮）
    try:
        from opencc import OpenCC
        cc = OpenCC("t2s")
        converted = cc.convert(text)
        if converted != text:
            print(f"[繁简转换] 已通过 OpenCC 转换为简体，字符数: {len(converted)}")
        else:
            print("[繁简转换] 未检测到繁体内容，跳过")
        return converted
    except ImportError:
        pass  # OpenCC 未安装，尝试 pycorrector 回退
    except Exception as e:
        print(f"[繁简转换] OpenCC 转换失败: {e}，尝试 pycorrector 回退")
    # 回退 pycorrector：逐字映射，精度较低
    try:
        import pycorrector
        converted = pycorrector.traditional2simplified(text)
        if converted != text:
            print(f"[繁简转换] 已通过 pycorrector 转换为简体（逐字映射，精度较低），字符数: {len(converted)}")
        else:
            print("[繁简转换] 未检测到繁体内容，跳过")
        return converted
    except ImportError:
        print("[繁简转换] OpenCC 和 pycorrector 均未安装，跳过繁简转换")
        return text
    except Exception as e:
        print(f"[繁简转换] 转换失败: {e}，保留原文")
        return text


# ============================================================
# 步骤 4b：标点纠错（AutoCorrect + 自定义规则）
# ============================================================

class PunctuationCorrector:
    """
    标点符号纠错器。
    集成 AutoCorrect 规则 + 小说专用标点规范化。
    """

    # 中文标点映射表
    CN_PUNCT_MAP = {
        # 英文标点 → 中文标点（在中文语境中）
        ',': '，', '.': '。', ';': '；', ':': '：',
        '?': '？', '!': '！', '(': '（', ')': '）',
        '[': '【', ']': '】', '{': '｛', '}': '｝',
        '<': '《', '>': '》',
        # 注意：引号（""''）不自动转换——自动判断左右引号方向容易出错，
        # 且中文小说中引号使用风格多样（弯引号/直引号），统一转换反而可能破坏原文风格。
    }

    # 省略号标准化（统一为中文标准双省略号 ……）
    ELLIPSIS_PATTERNS = [
        (r'\.{4,}', '……'),     # 4 个及以上英文句点
        (r'。{4,}', '……'),     # 4 个及以上中文句号
        (r'\.{3}', '……'),      # 恰好 3 个英文句点（原先误转为单 …，非标准）
        (r'。{3}', '……'),      # 恰好 3 个中文句号
    ]

    # 破折号标准化
    DASH_PATTERNS = [
        (r'-{2,}', '——'),        # 两个及以上连字符统一为破折号（避免 --- 与 -- 顺序导致 4 连字符残留）
        (r'\u2014\u2014', '——'), # 双 em-dash
        (r'——+', '——'),          # 多个破折号合并为两个
    ]

    # 波浪号标准化
    TILDE_PATTERNS = [
        (r'~~+', '～'),           # 多个波浪号
        (r'～{3,}', '～～'),      # 多个全角波浪号
    ]

    # 括号匹配修正
    BRACKET_PAIRS = [
        ('「', '」'), ('『', '』'), ('《', '》'),
        ('（', '）'), ('【', '】'), ('“', '”'),
    ]

    def __init__(self):
        self._stats: Dict[str, int] = defaultdict(int)
        self._load_autocorrect()

    def _load_autocorrect(self):
        """尝试加载 AutoCorrect 引擎"""
        self._autocorrect_available = False
        try:
            import autocorrect
            # 检查是否有 format 或 format_for 方法
            self._autocorrect = autocorrect
            self._autocorrect_available = True
            print("[标点纠错] ✓ AutoCorrect 引擎加载成功")
        except ImportError:
            print("[标点纠错] AutoCorrect 未安装，使用内置规则")
            print("[标点纠错] 安装命令（建议在虚拟环境中）: pip install autocorrect-py")

    def correct(self, text: str) -> str:
        """执行标点纠错，返回纠正后的文本"""
        original_len = len(text)

        # 1. 省略号标准化
        for pattern, replacement in self.ELLIPSIS_PATTERNS:
            matches = re.findall(pattern, text)
            if matches:
                self._stats["省略号"] += len(matches)
                text = re.sub(pattern, replacement, text)

        # 2. 破折号标准化
        for pattern, replacement in self.DASH_PATTERNS:
            matches = re.findall(pattern, text)
            if matches:
                self._stats["破折号"] += len(matches)
                text = re.sub(pattern, replacement, text)

        # 3. 波浪号标准化
        for pattern, replacement in self.TILDE_PATTERNS:
            matches = re.findall(pattern, text)
            if matches:
                self._stats["波浪号"] += len(matches)
                text = re.sub(pattern, replacement, text)

        # 4. 中文语境下的标点符号转换（在中文句子中）
        text = self._fix_cn_punctuation_in_context(text)

        # 4b. 标点转换后可能产生新的连续句号（如 。。. → 。。。），
        #     需要再跑一次省略号标准化，避免遗漏
        for pattern, replacement in self.ELLIPSIS_PATTERNS:
            matches = re.findall(pattern, text)
            if matches:
                self._stats["省略号"] += len(matches)
                text = re.sub(pattern, replacement, text)

        # 5. 括号匹配修正
        text = self._fix_bracket_pairs(text)

        # 6. AutoCorrect 引擎（如果可用）
        if self._autocorrect_available:
            try:
                if hasattr(self._autocorrect, 'format'):
                    text = self._autocorrect.format(text)
                elif hasattr(self._autocorrect, 'format_for'):
                    text = self._autocorrect.format_for(text, "plain")
            except Exception as e:
                print(f"[标点纠错] AutoCorrect 调用异常: {e}")

        # 7. 中英文标点混用修正
        text = self._fix_mixed_punctuation(text)

        changed = original_len - len(text)
        if changed != 0:
            self._stats["字符变化"] += abs(changed)

        print(f"[标点纠错] 完成，修正类型: {dict(self._stats)}")
        return text

    def _fix_cn_punctuation_in_context(self, text: str) -> str:
        """在中文语境中转换英文标点为中文标点（按上下文字符判断，非引号状态追踪）"""
        result = []
        i = 0
        while i < len(text):
            ch = text[i]

            if ch in self.CN_PUNCT_MAP:
                # 判断上下文
                prev_ch = text[i - 1] if i > 0 else ''
                next_ch = text[i + 1] if i < len(text) - 1 else ''

                # 仅以 CJK 统一表意文字 + CJK 标点区作为"中文语境"判定依据
                # 移除 \uff00-\uffef（全角字母数字区），避免全角英文被误判为中文
                # 前后判断标准统一：都包含 CJK 汉字和 CJK 标点
                is_cn_before = bool(re.match(r'[\u4e00-\u9fff\u3000-\u303f]', prev_ch))
                is_cn_after = bool(re.match(r'[\u4e00-\u9fff\u3000-\u303f]', next_ch))

                # HTML 标签保护：< 后面是字母或 / 时不转书名号，> 前面是字母或 / 时不转
                if ch == '<' and next_ch and re.match(r'[a-zA-Z/]', next_ch):
                    result.append(ch); i += 1; continue
                if ch == '>' and prev_ch and re.match(r'[a-zA-Z/"\'\d]', prev_ch):
                    result.append(ch); i += 1; continue

                # 特殊：逗号、句号、分号、冒号、问号、感叹号 → 前面是中文就转换
                if ch in ',.;:?!':
                    if is_cn_before:
                        result.append(self.CN_PUNCT_MAP[ch])
                        self._stats["中英标点转换"] += 1
                    else:
                        result.append(ch)
                # 括号类 → 后面是中文就转换
                elif ch in '([{<':
                    if is_cn_after:
                        result.append(self.CN_PUNCT_MAP[ch])
                        self._stats["中英标点转换"] += 1
                    else:
                        result.append(ch)
                elif ch in ')]}>':
                    if is_cn_before:
                        result.append(self.CN_PUNCT_MAP[ch])
                        self._stats["中英标点转换"] += 1
                    else:
                        result.append(ch)
                else:
                    result.append(ch)
            else:
                result.append(ch)
            i += 1

        return ''.join(result)

    def _fix_bracket_pairs(self, text: str) -> str:
        """检测括号配对问题并告警（自动补全风险高，改为提示人工复核）"""
        for left, right in self.BRACKET_PAIRS:
            left_count = text.count(left)
            right_count = text.count(right)
            if left_count != right_count:
                self._stats["括号配对告警"] += 1
                print(f"[标点纠错] ⚠️ 括号不配对: '{left}{right}' 左{left_count}个 / 右{right_count}个，请人工复核")
        return text

    def _fix_mixed_punctuation(self, text: str) -> str:
        """修正中英文标点混用问题（仅去重跨语言重复，不折叠作者强调用的叠用标点）"""
        # 中文句号后不应该紧跟英文句号（跨语言重复）
        text = re.sub(r'。\.', '。', text)
        text = re.sub(r'\.。', '。', text)
        # 中文逗号后不应该有英文逗号（跨语言重复）
        text = re.sub(r'，,', '，', text)
        text = re.sub(r',，', '，', text)
        # 注意：不折叠 ！！/？？/。。 等同语言叠用标点，以保留作者强调风格
        # （与 LLM Prompt 中“保持原文风格”一致）

        return text

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)


# ============================================================
# 步骤 4c：排版格式化（中英文间距 + 全半角转换）
# ============================================================

class TextFormatter:
    """中英文混排格式化器"""

    def __init__(self):
        self._stats: Dict[str, int] = defaultdict(int)

    def format(self, text: str) -> str:
        original_len = len(text)

        # 1. 中英文之间添加空格（统计实际添加次数）
        text, add1 = re.subn(r"([\u4e00-\u9fff])([a-zA-Z0-9])", r"\1 \2", text)
        text, add2 = re.subn(r"([a-zA-Z0-9])([\u4e00-\u9fff])", r"\1 \2", text)
        self._stats["中英文间距"] += add1 + add2

        # 2. 中文后紧跟英文标点时不加空格（回退）
        text, _ = re.subn(r"([\u4e00-\u9fff]) ([,.;:!?)])", r"\1\2", text)

        # 3. （已移除）原逻辑在英文标点后、中文前强行加空格，与中文排版相悖，
        #    且会与标点纠错步骤产生的中文标点冲突，故删除。

        # 4. 全角数字/字母 → 半角（保留中文标点不变）
        text = self._fullwidth_to_halfwidth_alnum(text)

        # 5. 连续空格合并
        text = re.sub(r' {2,}', ' ', text)

        # 6. 行首行尾空格清理
        text = re.sub(r'^ +', '', text, flags=re.MULTILINE)
        text = re.sub(r' +$', '', text, flags=re.MULTILINE)

        changed = len(text) - original_len
        if changed != 0:
            self._stats["字符变化"] += changed

        print(f"[排版格式化] 完成")
        return text

    @staticmethod
    def _fullwidth_to_halfwidth_alnum(text: str) -> str:
        """将全角字母数字转换为半角（保留中文标点不变）"""
        result = []
        for ch in text:
            code = ord(ch)
            # 仅转换全角字母 (Ａ-Ｚ ａ-ｚ) 和全角数字 (０-９)
            # 不触碰全角标点（，。：；！？（）等），避免撤销标点纠错步骤
            if 0xFF10 <= code <= 0xFF19 or 0xFF21 <= code <= 0xFF3A or 0xFF41 <= code <= 0xFF5A:
                result.append(chr(code - 0xFEE0))
            elif code == 0x3000:
                result.append(' ')
            else:
                result.append(ch)
        return ''.join(result)

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)


# ============================================================
# 步骤 4：单分片校对（供子 Agent 调用）
# ============================================================

def proofread_chunk(chunk_id: int, input_file: str, output_file: str,
                    model: str = "macbert",
                    custom_confusion: Optional[str] = None,
                    proper_name_path: Optional[str] = None,
                    skip_spellcheck: bool = False,
                    skip_punctuation: bool = False,
                    skip_format: bool = False,
                    llm_api_base: Optional[str] = None,
                    llm_api_key: Optional[str] = None,
                    llm_model_name: str = "deepseek-chat",
                    language_model_path: Optional[str] = None,
                    llm_context_window: int = 16000,
                    llm_temperature: float = 0.1,
                    spell_corrector: Optional[Any] = None,
                    punct_corrector: Optional[Any] = None,
                    formatter: Optional[Any] = None) -> Dict[str, Any]:
    """
    校对单个分片。
    返回 {"chunk_id": int, "status": "done"|"error", "stats": {...}, "error_msg": str}

    可通过 spell_corrector / punct_corrector / formatter 传入预构建实例复用
    （分片并行场景下避免每个分片重复初始化、重复 import、重复打印提示）。
    为 None 时按原逻辑现建实例（保持向后兼容，可直接独立调用）。
    """
    try:
        with open(input_file, "r", encoding="utf-8") as f:
            text = f.read()
        if not text.strip():
            with open(output_file, "w", encoding="utf-8") as f:
                f.write(text)
            return {"chunk_id": chunk_id, "status": "done", "chars": 0}

        stats = {}

        # 步骤 a：中文错别字纠错（pycorrector）
        if not skip_spellcheck:
            if spell_corrector is None:
                spell_corrector = ChineseTextCorrector(
                    model=model, custom_confusion=custom_confusion,
                    proper_name_path=proper_name_path,
                    language_model_path=language_model_path,
                    llm_api_base=llm_api_base, llm_api_key=llm_api_key,
                    llm_model_name=llm_model_name,
                    llm_context_window=llm_context_window,
                    llm_temperature=llm_temperature,
                )
            text = spell_corrector.correct_text(text)
            stats["spell"] = spell_corrector.get_stats()

        # 步骤 b：标点纠错
        if not skip_punctuation:
            if punct_corrector is None:
                punct_corrector = PunctuationCorrector()
            text = punct_corrector.correct(text)
            stats["punctuation"] = punct_corrector.get_stats()

        # 步骤 c：排版格式化
        if not skip_format:
            if formatter is None:
                formatter = TextFormatter()
            text = formatter.format(text)
            stats["format"] = formatter.get_stats()

        with open(output_file, "w", encoding="utf-8") as f:
            f.write(text)

        return {"chunk_id": chunk_id, "status": "done", "chars": len(text), "stats": stats}

    except Exception as e:
        return {"chunk_id": chunk_id, "status": "error", "error_msg": str(e)}


# ============================================================
# 步骤 4e：并行调度
# ============================================================

def process_chunks_parallel(chunks_dir: Path, max_workers: int = 3,
                            model: str = "macbert",
                            custom_confusion: Optional[str] = None,
                            proper_name_path: Optional[str] = None,
                            skip_spellcheck: bool = False,
                            skip_punctuation: bool = False,
                            skip_format: bool = False,
                            max_retries: int = 1,  # 外层仅1次重试（内层_call_api已有3次），避免9次叠加
                            llm_api_base: Optional[str] = None,
                            llm_api_key: Optional[str] = None,
                            llm_model_name: str = "deepseek-chat",
                            language_model_path: Optional[str] = None,
                            llm_context_window: int = 16000,
                            llm_temperature: float = 0.1,
                            resume: bool = False) -> Dict[str, Any]:
    in_dir = chunks_dir / "in"
    out_dir = chunks_dir / "out"
    error_dir = chunks_dir / "error"
    chunk_files = sorted(in_dir.glob("*.txt"))
    if not chunk_files:
        print("[并行校对] 没有找到分片文件")
        return {"succeeded": [], "failed": []}

    # 断点续传：跳过已完成的分片（out/ 目录中存在非空输出文件）
    skipped_chunks: List[int] = []
    if resume:
        pending_files = []
        for cf in chunk_files:
            chunk_id = int(cf.stem)
            output_file = out_dir / cf.name
            if output_file.exists() and output_file.stat().st_size > 0:
                skipped_chunks.append(chunk_id)
            else:
                pending_files.append(cf)
        chunk_files = pending_files
        print(f"[断点续传] 跳过已完成 {len(skipped_chunks)} 个分片，待处理 {len(chunk_files)} 个分片")
        logger.info(f"断点续传: 跳过 {len(skipped_chunks)} 个，待处理 {len(chunk_files)} 个")
        if not chunk_files:
            print("[断点续传] 所有分片已完成，无需重新校对")
            return {"succeeded": sorted(skipped_chunks), "failed": [], "spelling_stats": {}}

    # 本地模型（macbert/t5/kenlm 等）加载耗内存且 transformers 不保证线程安全，
    # 多线程会重复加载 N 份模型实例（MacBERT ~500MB/份）并存在并发风险。
    # 因此本地模型强制串行（max_workers=1）；LLM 模式为 I/O 密集，保留并行。
    effective_workers = max_workers
    if model != "llm" and max_workers > 1:
        print(f"[并行校对] ⚠️ 本地模型 '{model}' 非线程安全且内存占用高，"
              f"并行数由 {max_workers} 降为 1（LLM 模式可恢复并行）")
        effective_workers = 1
    print(f"[并行校对] 共 {len(chunk_files)} 个分片，并行数: {effective_workers}")

    # 预构建纠错器实例并在各分片间复用，避免每个分片重复初始化、
    # 重复 import、重复打印加载提示。本地模型已强制串行（线程安全），
    # LLM 模式的 API 客户端内部带锁，故可安全共享。
    shared_spell_corrector = None
    if not skip_spellcheck:
        shared_spell_corrector = ChineseTextCorrector(
            model=model, custom_confusion=custom_confusion,
            proper_name_path=proper_name_path,
            language_model_path=language_model_path,
            llm_api_base=llm_api_base, llm_api_key=llm_api_key,
            llm_model_name=llm_model_name,
            llm_context_window=llm_context_window,
            llm_temperature=llm_temperature,
        )
    shared_punct_corrector = PunctuationCorrector() if not skip_punctuation else None
    shared_formatter = TextFormatter() if not skip_format else None

    def run_task(cf):
        chunk_id = int(cf.stem)
        output_file = out_dir / cf.name
        return proofread_chunk(
            chunk_id=chunk_id, input_file=str(cf), output_file=str(output_file),
            model=model, custom_confusion=custom_confusion,
            proper_name_path=proper_name_path,
            skip_spellcheck=skip_spellcheck,
            skip_punctuation=skip_punctuation,
            skip_format=skip_format,
            llm_api_base=llm_api_base, llm_api_key=llm_api_key,
            llm_model_name=llm_model_name,
            language_model_path=language_model_path,
            llm_context_window=llm_context_window,
            llm_temperature=llm_temperature,
            spell_corrector=shared_spell_corrector,
            punct_corrector=shared_punct_corrector,
            formatter=shared_formatter,
        )

    succeeded, failed = skipped_chunks, []
    # 待重试分片：{cf: 已重试次数}。首轮失败的分片收集后批量重新提交线程池，
    # 避免在 as_completed 循环中串行重试阻塞其他分片
    pending_retry: Dict[Any, int] = {cf: 0 for cf in chunk_files}

    with ThreadPoolExecutor(max_workers=effective_workers) as executor:
        # 提交所有首轮任务
        future_to_cf = {executor.submit(run_task, cf): cf for cf in chunk_files}

        while future_to_cf:
            # 收集本轮完成结果；失败且仍可重试的分片攒到下一轮批量提交
            next_round: Dict[Any, Any] = {}
            # 使用进度条跟踪 as_completed
            completed_iter = _get_progress_bar(
                as_completed(future_to_cf),
                total=len(future_to_cf),
                desc="并行校对",
            )
            for future in completed_iter:
                cf = future_to_cf[future]
                chunk_id = int(cf.stem)
                try:
                    result = future.result()
                except Exception as e:
                    result = {"chunk_id": chunk_id, "status": "error", "error_msg": str(e)}

                if result["status"] == "done":
                    succeeded.append(chunk_id)
                    print(f"[并行校对] 分片 {chunk_id} ✓ ({result.get('chars', 0)} 字符)")
                else:
                    attempts = pending_retry.get(cf, 0) + 1
                    pending_retry[cf] = attempts
                    if attempts <= max_retries:
                        print(f"[并行校对] 分片 {chunk_id} 重试 {attempts}/{max_retries}...")
                        next_round[cf] = attempts
                    else:
                        failed.append(chunk_id)
                        error_file = error_dir / f"{chunk_id:04d}.txt"
                        with open(error_file, "w", encoding="utf-8") as f:
                            f.write(result.get("error_msg", "未知错误"))
                        print(f"[并行校对] 分片 {chunk_id} ✗ 失败（已重试 {max_retries} 次）")

            # 批量提交下一轮重试（仍走线程池，不阻塞）
            future_to_cf = {executor.submit(run_task, cf): cf for cf in next_round}

    # 共享纠错器实例已按分片累计真实统计，直接读取（而非对各分片快照求和，避免重复计数）
    agg_stats: Dict[str, int] = {}
    if shared_spell_corrector is not None:
        agg_stats = shared_spell_corrector.get_stats()
    print(f"[并行校对] 完成: 成功 {len(succeeded)}/{len(chunk_files)}, 失败 {len(failed)}")
    return {"succeeded": sorted(succeeded), "failed": sorted(failed),
            "spelling_stats": agg_stats}


# ============================================================
# 步骤 5：合并整合
# ============================================================

def merge_chunks(chunks_dir: Path, original_text: str, chunks: List[Chunk]) -> tuple:
    """合并分片结果，返回 (merged_text, failed_chunk_ids)
    注意：is_continuation=True 的分片是前一分片的段落内延续，直接拼接不加空行
    """
    out_dir = chunks_dir / "out"
    fallback_count = 0
    failed_ids = []
    result_parts = []
    for i, c in enumerate(chunks):
        out_file = out_dir / f"{c.chunk_id:04d}.txt"
        if out_file.exists():
            with open(out_file, "r", encoding="utf-8") as f:
                part_text = f.read()
        else:
            fallback_count += 1
            failed_ids.append(c.chunk_id)
            part_text = c.content
            print(f"[合并] 分片 {c.chunk_id} 无输出，使用原始内容（未纠错）")
        # 段落延续的分片直接拼接，不加空行；否则用 \n\n 分隔
        if c.is_continuation and result_parts:
            result_parts[-1] = result_parts[-1] + part_text
        else:
            result_parts.append(part_text)
    result = "\n\n".join(result_parts)
    original_chars = len(original_text)
    merged_chars = len(result)
    # 保留符号，便于区分增减；阈值判断用绝对值
    signed_ratio = (merged_chars - original_chars) / original_chars if original_chars > 0 else 0
    ratio = abs(signed_ratio)
    print(f"[合并] 完成，字符数: {merged_chars} (原始: {original_chars}, 变化: {signed_ratio:+.2%})")
    if fallback_count > 0:
        print(f"[合并] ⚠️ {fallback_count} 个分片使用了原始内容（校对失败回退）")
        print(f"[合并] ⚠️ 未纠错分片清单: {failed_ids}")
    if ratio > 0.05:
        print(f"[合并] ⚠️ 字符数变化超过 5%，请检查")
    return result, failed_ids


# ============================================================
# 步骤 5b：HTML 对照报告（difflib）
# ============================================================

def generate_diff_report(original: str, corrected: str, output_path: str) -> str:
    """生成原文与纠错后文本的 HTML 对照报告

    使用 Python 标准库 difflib.HtmlDiff 生成行级对照表，
    包装为完整 HTML 文件，内联 CSS 样式：
    - 绿色表示新增
    - 红色表示删除
    - 黄色表示修改

    Args:
        original: 原文文本（编码修复后、纠错前的文本）
        corrected: 纠错后文本
        output_path: HTML 报告输出路径

    Returns:
        报告文件路径
    """
    import difflib

    original_lines = original.splitlines(keepends=False)
    corrected_lines = corrected.splitlines(keepends=False)

    differ = difflib.HtmlDiff(wrapcolumn=120)
    try:
        table_html = differ.make_table(
            original_lines, corrected_lines,
            fromdesc='原文', todesc='纠错后',
            context=True, numlines=3,
        )
    except Exception as e:
        print(f"[diff] 对照表生成失败: {e}，退化为简单文本对照")
        table_html = f"<pre>对照表生成失败: {e}</pre>"

    # 内联 CSS：绿色新增、红色删除、黄色修改
    style = """
    body { font-family: "PingFang SC", "Microsoft YaHei", sans-serif; margin: 20px; color: #333; }
    h1 { color: #222; }
    table.diff { border-collapse: collapse; width: 100%; font-size: 14px; }
    table.diff td { padding: 4px 8px; border: 1px solid #ddd; vertical-align: top; }
    table.diff .diff_header { background-color: #f0f0f0; font-weight: bold; }
    table.diff .diff_next { background-color: #fafafa; }
    /* 删除：红色背景 */
    .diff_del, td.diff_del { background-color: #ffe0e0; color: #c00; text-decoration: line-through; }
    /* 新增：绿色背景 */
    .diff_add, td.diff_add { background-color: #e0ffe0; color: #060; }
    /* 修改：黄色背景 */
    .diff_chg, td.diff_chg { background-color: #fff8c5; color: #cc8800; }
    """

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>校对对照报告</title>
<style>{style}</style>
</head>
<body>
<h1>原文 vs 纠错后 对照报告</h1>
<p>生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}</p>
<p>原文字符数：{len(original)} | 纠错后字符数：{len(corrected)}</p>
{table_html}
</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_doc)
    print(f"[diff] 对照报告已生成: {output_path}")
    return output_path


# ============================================================
# 步骤 5c：章节级增量校对器
# ============================================================

class ChapterIncrementalChecker:
    """章节级增量校对器

    按章节标题分割文本，记录每章正文的哈希值，
    仅对发生变化的章节重新校对，未变化章节保留原文。

    支持中文章节标题（第X章/节/回）和英文章节标题（Chapter N）。
    若文本完全没有章节标题，split_by_chapters 返回空列表，
    调用方应退化为全文校对。
    """

    CHAPTER_PATTERN = re.compile(
        r'^(第[一二三四五六七八九十百千零\d]+[章节回].*|Chapter\s+\d+.*)$',
        re.MULTILINE
    )

    def __init__(self, work_dir: str):
        """初始化章节增量校对器

        Args:
            work_dir: 工作目录，用于持久化章节哈希文件
        """
        self.work_dir = Path(work_dir)
        self.hash_file = self.work_dir / "chapter_hashes.json"

    def split_by_chapters(self, text: str) -> List[Tuple[str, str]]:
        """按章节标题分割文本

        使用 CHAPTER_PATTERN 匹配章节标题行，将文本分割为
        [(标题, 正文), ...] 的列表。标题行的换行符归属于正文开头，
        便于直接 title+body 拼接还原原文。

        若文本开头有章节标题之前的内容（卷首/序言），
        会以 ("", 卷首内容) 的形式作为第一个元素。
        若文本无任何章节标题，返回空列表。

        Args:
            text: 完整文本

        Returns:
            [(标题, 正文), ...] 列表；无章节标题时返回空列表
        """
        matches = list(self.CHAPTER_PATTERN.finditer(text))
        if not matches:
            return []
        chapters: List[Tuple[str, str]] = []
        # 第一个 match 之前的内容作为卷首
        first_start = matches[0].start()
        if first_start > 0:
            preamble = text[:first_start]
            if preamble.strip():
                chapters.append(("", preamble))
        for i, m in enumerate(matches):
            title = m.group(0)
            body_start = m.end()
            body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[body_start:body_end]
            chapters.append((title, body))
        return chapters

    def get_changed_chapters(self, text: str) -> Tuple[List[Tuple[str, str]], List[str]]:
        """返回需要校对的章节列表

        将文本按章节分割，与上次保存的章节哈希比较，
        返回内容发生变化的章节。首次运行（无历史哈希）时返回全部章节。

        注意：此方法不保存哈希！校对成功后须由调用方调用
        save_hashes(text) 方法保存，避免校对失败时哈希被误存。

        Args:
            text: 完整文本

        Returns:
            (changed_chapters, changed_titles)
            - changed_chapters: [(标题, 正文), ...] 需要校对的章节
            - changed_titles: 变化的章节标题列表
            若无章节结构，返回 ([], [])
        """
        chapters = self.split_by_chapters(text)
        if not chapters:
            return [], []

        # 加载历史哈希
        saved_hashes: Dict[str, str] = {}
        if self.hash_file.exists():
            try:
                with open(self.hash_file, "r", encoding="utf-8") as f:
                    saved_hashes = json.load(f)
            except Exception:
                saved_hashes = {}

        current_hashes: Dict[str, str] = {}
        changed_chapters: List[Tuple[str, str]] = []
        changed_titles: List[str] = []
        for title, body in chapters:
            h = hashlib.sha256(body.encode("utf-8")).hexdigest()
            current_hashes[title] = h
            if title not in saved_hashes or saved_hashes[title] != h:
                changed_chapters.append((title, body))
                changed_titles.append(title)

        # 注意：不在此处保存哈希！哈希应在校对成功完成后保存，
        # 避免校对失败/崩溃后下次运行误认为章节未变化而跳过。
        # 调用方应在校对完成后调用 save_hashes() 方法。
        self._pending_hashes = current_hashes

        return changed_chapters, changed_titles

    def save_hashes(self, text: str) -> None:
        """校对成功完成后保存章节哈希到磁盘

        从给定文本重新计算各章节哈希并保存。
        必须在校对成功完成后调用；如果校对失败，不要调用此方法，
        以便下次运行重新校对。

        Args:
            text: 当前原始文本（编码修复后、纠错前的文本），
                  通常应与 get_changed_chapters() 使用的文本相同
        """
        chapters = self.split_by_chapters(text)
        if not chapters:
            return
        current_hashes: Dict[str, str] = {}
        for title, body in chapters:
            h = hashlib.sha256(body.encode("utf-8")).hexdigest()
            current_hashes[title] = h
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            with open(self.hash_file, "w", encoding="utf-8") as f:
                json.dump(current_hashes, f, ensure_ascii=False, indent=2)
            print(f"[章节增量] 章节哈希已保存（{len(current_hashes)} 章）")
        except Exception as e:
            print(f"[章节增量] 保存章节哈希失败: {e}")

    def merge_chapters(self, original_chapters: List[Tuple[str, str]],
                       changed_chapters_dict: Dict[str, str]) -> str:
        """合并校错结果

        将原始章节列表与已校对的章节合并：changed_chapters_dict 中的章节
        使用纠错后正文，其余章节保留原始正文。

        Args:
            original_chapters: 原始章节列表 [(标题, 正文), ...]
            changed_chapters_dict: {标题: 纠错后正文} 已校对章节的字典

        Returns:
            合并后的完整文本
        """
        parts: List[str] = []
        for title, body in original_chapters:
            corrected = changed_chapters_dict.get(title, body)
            if title:
                # 确保标题和正文之间有且仅有一个换行符
                # 纠错器可能去除正文开头的换行符，导致标题和正文挤在同一行
                if not corrected.startswith('\n'):
                    corrected = '\n' + corrected
                parts.append(title + corrected)
            else:
                # 卷首内容（无标题）
                parts.append(corrected)
        return "".join(parts)


def _apply_corrections(text: str, model: str,
                       custom_confusion: Optional[str],
                       proper_name_path: Optional[str],
                       language_model_path: Optional[str],
                       llm_api_base: Optional[str],
                       llm_api_key: Optional[str],
                       llm_model_name: str,
                       llm_context_window: int,
                       llm_temperature: float,
                       skip_spellcheck: bool,
                       skip_punctuation: bool,
                       skip_format: bool) -> Tuple[str, Dict[str, Any]]:
    """对文本片段应用纠错流水线（中文纠错 + 标点 + 排版）

    这是一个内部辅助函数，供章节级增量校对和主流程复用。
    不涉及文件 I/O 和 IntegrityTracker，仅做纯文本纠错。

    Args:
        text: 待纠错文本
        model: 纠错模型名称
        custom_confusion: 自定义混淆集路径
        proper_name_path: 专名表路径
        language_model_path: 语言模型路径
        llm_api_base: LLM API 地址
        llm_api_key: LLM API Key
        llm_model_name: LLM 模型名
        llm_context_window: LLM 上下文窗口大小
        llm_temperature: LLM 采样温度
        skip_spellcheck: 是否跳过中文纠错
        skip_punctuation: 是否跳过标点纠错
        skip_format: 是否跳过排版格式化

    Returns:
        (纠正后文本, 统计字典)
    """
    stats: Dict[str, Any] = {}
    if not skip_spellcheck:
        corrector = ChineseTextCorrector(
            model=model, custom_confusion=custom_confusion,
            proper_name_path=proper_name_path,
            language_model_path=language_model_path,
            llm_api_base=llm_api_base, llm_api_key=llm_api_key,
            llm_model_name=llm_model_name,
            llm_context_window=llm_context_window,
            llm_temperature=llm_temperature,
        )
        text = corrector.correct_text(text)
        stats["spell"] = corrector.get_stats()
    if not skip_punctuation:
        punct_corrector = PunctuationCorrector()
        text = punct_corrector.correct(text)
        stats["punctuation"] = punct_corrector.get_stats()
    if not skip_format:
        formatter = TextFormatter()
        text = formatter.format(text)
        stats["format"] = formatter.get_stats()
    return text, stats


def apply_replace_rules(text: str, rules_path: Optional[str]) -> str:
    """应用自定义替换规则

    从外部文件加载替换规则并依次应用到文本。
    规则文件格式：每行一条，用制表符分隔正则和替换文本，
    格式为 `正则\t替换为`；# 开头的行视为注释跳过。
    无效正则会跳过并打印警告。

    Args:
        text: 待处理文本
        rules_path: 替换规则文件路径；为 None 时直接返回原文

    Returns:
        应用替换规则后的文本
    """
    if not rules_path:
        return text
    applied = 0
    skipped = 0
    try:
        with open(rules_path, "r", encoding="utf-8") as f:
            for lineno, raw_line in enumerate(f, 1):
                line = raw_line.rstrip("\n")
                if not line.strip() or line.strip().startswith("#"):
                    continue
                parts = line.split("\t", 1)
                if len(parts) < 2:
                    msg = f"[替换规则] 第 {lineno} 行缺少制表符分隔，已跳过: {line[:40]}"
                    print(msg)
                    logger.warning(msg)
                    skipped += 1
                    continue
                regex_str, replacement = parts[0], parts[1]
                try:
                    new_text, count = re.subn(regex_str, replacement, text)
                    if count > 0:
                        text = new_text
                        applied += 1
                        print(f"[替换规则] 第 {lineno} 行匹配 {count} 处: {regex_str[:30]} → {replacement[:30]}")
                except re.error as e:
                    skipped += 1
                    msg = f"[替换规则] 第 {lineno} 行正则无效，已跳过: {regex_str} ({e})"
                    print(msg)
                    logger.warning(msg)
        print(f"[替换规则] 完成: {applied} 条规则生效, {skipped} 条跳过 (来源: {rules_path})")
    except Exception as e:
        msg = f"[替换规则] 规则文件加载失败: {e}"
        print(msg)
        logger.error(msg)
    return text


# ============================================================
# 主流程
# ============================================================

def proofread(input_path: str, output_path: str,
              skip_ad_remove: bool = False,
              skip_spellcheck: bool = False,
              skip_punctuation: bool = False,
              skip_format: bool = False,
              skip_backup: bool = False,
              model: str = "macbert",
              chunk_size: int = 3000,
              max_workers: int = 3,
              custom_confusion: Optional[str] = None,
              proper_name_path: Optional[str] = None,
              work_dir: Optional[str] = None,
              llm_api_base: Optional[str] = None,
              llm_api_key: Optional[str] = None,
              llm_model_name: str = "deepseek-chat",
              language_model_path: Optional[str] = None,
              llm_context_window: int = 16000,
              llm_temperature: float = 0.1,
              dry_run: bool = False,
              diff_mode: bool = False,
              ad_whitelist: Optional[str] = None,
              name_table: Optional[str] = None,
              incremental: bool = False,
              ad_patterns_file: Optional[str] = None,
              replace_rules: Optional[str] = None,
              resume: bool = False,
              check_names: bool = False,
              keep_blank_lines: bool = False,
              keep_separators: bool = False,
              residual_check: bool = True) -> None:

    if not os.path.exists(input_path):
        print(f"错误: 文件不存在 - {input_path}")
        sys.exit(1)

    file_size = os.path.getsize(input_path)
    user_work_dir = work_dir
    if work_dir is None:
        hash_suffix = hashlib.md5(input_path.encode()).hexdigest()[:8]
        work_dir = f"/tmp/novel_proofreader_{hash_suffix}"

    # 自定义工作目录安全校验：禁止指向系统关键目录，避免把 backup/chunks/hashes 写进去
    if user_work_dir is not None:
        _wd = Path(user_work_dir).resolve()
        if _wd in (Path("/").resolve(), Path.home().resolve()):
            print(f"错误: --work-dir 不能是系统关键目录 ({_wd})，请指定专用临时目录")
            sys.exit(1)
        print(f"[提示] 使用自定义工作目录: {work_dir}（将写入 backup/chunks/hashes 等文件）")

    tracker = IntegrityTracker(work_dir)
    # 累计各路径下的真实错别字统计（来自 corrector.get_stats()），供质量评分使用
    spelling_stats: Dict[str, int] = {}
    print(f"输入文件: {input_path} ({file_size / 1024:.1f} KB)")
    print(f"输出文件: {output_path}")
    print(f"工作目录: {work_dir}")
    print(f"模型: {model} | 分片大小: {chunk_size} | 并行数: {max_workers}")
    print("=" * 60)

    # LLM 模式已自动处理标点，默认跳过标点纠错步骤，避免重复处理与排版冲突
    if model == "llm" and not skip_punctuation:
        skip_punctuation = True
        print("[提示] LLM 模式已自动处理标点，跳过标点纠错步骤（如需强制启用，请用本地模型）")

    # 前置校验：LLM 模式无 Key 且无 pycorrector 回退时显式报错，避免静默不纠错
    # 采用轻量探测（仅检查配置），不真正加载模型，避免浪费资源
    if not skip_spellcheck and model == "llm":
        api_key = llm_api_key or os.environ.get("LLM_API_KEY", "")
        api_base = llm_api_base or os.environ.get("LLM_API_BASE", "")
        if not api_key or not api_base:
            # LLM 配置不全，检查 pycorrector 是否可作为回退
            try:
                import pycorrector  # noqa: F401
                print("[提示] LLM 配置不全，将回退到 pycorrector 本地模型")
            except ImportError:
                print("错误: LLM 纠错不可用（未提供 API Key/Base），且 pycorrector 未安装作为回退。")
                print("  - 提供 Key: --llm-api-key <key> 或环境变量 LLM_API_KEY")
                print("  - 提供 Base: --llm-api-base <url> 或环境变量 LLM_API_BASE")
                print("  - 或安装回退（建议在虚拟环境中）: pip install pycorrector")
                sys.exit(1)

    # 增量校对：文件未变则跳过
    # 注意：collapse_newlines 必须与主流程 fix_encoding 一致，否则 keep_blank_lines 时哈希不匹配
    if incremental and check_incremental(input_path, work_dir, collapse_newlines=not keep_blank_lines):
        if os.path.exists(output_path):
            print(f"[增量校对] 输出文件已存在: {output_path}，直接复用")
            return
        print("[增量校对] 输出文件不存在，继续执行完整校对")

    # 角色名/地名保护：加载 name_table 合并到 proper_name_path
    if name_table:
        try:
            names = []
            with open(name_table, "r", encoding="utf-8") as f:
                for line in f:
                    w = line.strip()
                    if w and not w.startswith("#"):
                        names.append(w)
            if names:
                merged_path = str(Path(work_dir) / "merged_proper_names.txt")
                existing = []
                if proper_name_path:
                    with open(proper_name_path, "r", encoding="utf-8") as f:
                        existing = [l.strip() for l in f if l.strip()]
                with open(merged_path, "w", encoding="utf-8") as f:
                    for n in existing + names:
                        f.write(n + "\n")
                proper_name_path = merged_path
                print(f"[角色名保护] 已加载 {len(names)} 个角色名/地名，合并到专名表")
        except Exception as e:
            print(f"[角色名保护] 加载失败: {e}")

    # 步骤 0：内容保护
    if not skip_backup:
        print("\n>>> 步骤 0/6: 内容保护")
        tracker.backup_original(input_path)
    else:
        print("\n>>> 步骤 0/6: 内容保护 [已跳过]")

    # 步骤 1：编码检测与修复
    print("\n>>> 步骤 1/6: 编码检测与修复")
    encoding = detect_encoding(input_path)
    text = fix_encoding(input_path, encoding, collapse_newlines=not keep_blank_lines)
    # 繁简转换：编码修复后、广告过滤前接入流水线
    text = convert_traditional_to_simplified(text)
    if not skip_backup:
        tracker.record_step("encoding_fixed", text)
    # 保存编码修复后的原文快照，供 diff 对照报告使用
    original_text = text

    # dry-run 模式：只检测不修改，输出错误清单后退出
    if dry_run:
        print("\n>>> [dry-run] 检测模式：仅输出错误清单，不修改文件")
        report_path = output_path + ".dryrun.txt"
        with open(report_path, "w", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write("校对检测报告（dry-run 模式，未修改原文）\n")
            f.write("=" * 60 + "\n\n")
            if not skip_spellcheck:
                corrector = ChineseTextCorrector(
                    model=model, custom_confusion=custom_confusion,
                    proper_name_path=proper_name_path,
                    language_model_path=language_model_path,
                    llm_api_base=llm_api_base, llm_api_key=llm_api_key,
                    llm_model_name=llm_model_name,
                    llm_context_window=llm_context_window, llm_temperature=llm_temperature,
                )
                errors = corrector.detect_only(text)
                f.write(f"--- 错别字检测结果: {len(errors)} 处 ---\n")
                for e in errors:
                    f.write(f"  位置 {e.get('start','?')}-{e.get('end','?')}: "
                            f"'{e.get('word','')}' 类型={e.get('type','')}\n")
            # 标点检测
            punct = PunctuationCorrector()
            punct_text = punct.correct(text)
            pstats = punct.get_stats()
            f.write(f"\n--- 标点纠错统计 ---\n")
            for k, v in pstats.items():
                if v > 0:
                    f.write(f"  {k}: {v}\n")
            # 后置校验
            pwarnings = post_check_punctuation(punct_text)
            f.write(f"\n--- 后置校验 ---\n")
            for w in pwarnings:
                f.write(w + "\n")

            # 广告过滤预览：列出将被删除的行（最多50行）
            f.write(f"\n--- 广告过滤预览（将被删除的行，最多50行）---\n")
            try:
                ad_whitelist_set = _load_ad_whitelist(ad_whitelist)
                cleaned_preview = remove_ads(text, whitelist=ad_whitelist_set,
                                             custom_path=ad_patterns_file)
                original_lines = text.split("\n")
                cleaned_lines = cleaned_preview.split("\n")
                # 用 difflib 找出被删除的行
                import difflib as _difflib
                sm = _difflib.SequenceMatcher(None, original_lines, cleaned_lines)
                removed_lines = []
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag in ("delete", "replace"):
                        for idx in range(i1, i2):
                            removed_lines.append((idx + 1, original_lines[idx]))
                if removed_lines:
                    f.write(f"  共 {len(removed_lines)} 行将被删除：\n")
                    for lineno, content in removed_lines[:50]:
                        f.write(f"  行 {lineno}: {content[:60]}\n")
                    if len(removed_lines) > 50:
                        f.write(f"  ...（还有 {len(removed_lines) - 50} 行未显示）\n")
                else:
                    f.write("  无将被删除的行\n")
            except Exception as e:
                f.write(f"  广告过滤预览失败: {e}\n")

            # 排版变更预览：调用 TextFormatter().format() 后找出变更的行（最多20处）
            f.write(f"\n--- 排版变更预览（最多20处）---\n")
            try:
                formatter = TextFormatter()
                formatted_text = formatter.format(text)
                fmt_original_lines = text.split("\n")
                fmt_formatted_lines = formatted_text.split("\n")
                fmt_sm = _difflib.SequenceMatcher(None, fmt_original_lines, fmt_formatted_lines)
                changes = []
                for tag, i1, i2, j1, j2 in fmt_sm.get_opcodes():
                    if tag in ("replace", "delete", "insert"):
                        for idx_o, idx_f in zip(
                            range(i1, i2) if tag != "insert" else [i1],
                            range(j1, j2) if tag != "delete" else [j1],
                        ):
                            old = fmt_original_lines[idx_o] if idx_o < len(fmt_original_lines) else "(无)"
                            new = fmt_formatted_lines[idx_f] if idx_f < len(fmt_formatted_lines) else "(无)"
                            changes.append((idx_o + 1, old, new))
                if changes:
                    f.write(f"  共 {len(changes)} 处变更：\n")
                    for lineno, old, new in changes[:20]:
                        f.write(f"  行 {lineno}:\n    原文: {old[:80]}\n    新文: {new[:80]}\n")
                    if len(changes) > 20:
                        f.write(f"  ...（还有 {len(changes) - 20} 处未显示）\n")
                else:
                    f.write("  无排版变更\n")
            except Exception as e:
                f.write(f"  排版变更预览失败: {e}\n")

            f.write(f"\n（原文未修改，完整检测报告见此文件）\n")
        print(f"[dry-run] 检测报告已输出: {report_path}")
        print(f"[dry-run] 原文未修改")
        return

    # 步骤 2：广告过滤
    if not skip_ad_remove:
        print("\n>>> 步骤 2/6: 广告内容过滤")
        ad_whitelist_set = _load_ad_whitelist(ad_whitelist)
        text = remove_ads(text, whitelist=ad_whitelist_set, custom_path=ad_patterns_file,
                          remove_separators=not keep_separators)
        if not skip_backup:
            tracker.record_step("ads_removed", text, prev_step="encoding_fixed")
    else:
        print("\n>>> 步骤 2/6: 广告内容过滤 [已跳过]")

    # 记录"广告过滤后"的文本，作为质量评分"内容完整"维度的基准
    # （去广告会使字符数下降，不应被误判为内容丢失）
    post_ad_text = text

    # 章节级增量校对：若启用增量且检测到章节结构，仅校对变化的章节
    _use_chapter_incremental = False
    if incremental:
        chapter_checker = ChapterIncrementalChecker(work_dir)
        chapters = chapter_checker.split_by_chapters(text)
        if len(chapters) > 1:
            _use_chapter_incremental = True
            print(f"\n>>> [章节增量] 检测到 {len(chapters)} 个章节")
            # 读取 check_incremental() 保存的变化章节清单
            changed_titles: List[str] = []
            changed_file = Path(work_dir) / "changed_chapters.json"
            if changed_file.exists():
                try:
                    with open(changed_file, "r", encoding="utf-8") as cf:
                        changed_titles = json.load(cf).get("changed_titles", [])
                except Exception:
                    changed_titles = []
            if not changed_titles:
                # 首次运行或无变化清单：校对全部章节
                changed_titles = [t for t, _ in chapters if t]
            changed_chapters = [(t, b) for t, b in chapters if t in changed_titles]
            if not changed_chapters:
                changed_chapters = [(t, b) for t, b in chapters if t]
            print(f"[章节增量] 需校对 {len(changed_chapters)}/{len(chapters)} 章: "
                  f"{[t[:20] for t, _ in changed_chapters[:5]]}")

            # 逐章校对变化章节，未变化章节保留原文
            corrected_dict: Dict[str, str] = {}
            for ci, (title, body) in enumerate(changed_chapters):
                print(f"[章节增量] 校对第 {ci + 1}/{len(changed_chapters)} 章: {title[:30]}")
                corrected_body, _cstats = _apply_corrections(
                    body, model=model, custom_confusion=custom_confusion,
                    proper_name_path=proper_name_path,
                    language_model_path=language_model_path,
                    llm_api_base=llm_api_base, llm_api_key=llm_api_key,
                    llm_model_name=llm_model_name,
                    llm_context_window=llm_context_window,
                    llm_temperature=llm_temperature,
                    skip_spellcheck=skip_spellcheck,
                    skip_punctuation=skip_punctuation,
                    skip_format=skip_format,
                )
                corrected_dict[title] = corrected_body
                # 各章使用独立 corrector，统计需累加而非覆盖（否则只剩最后一章的统计）
                for _k, _v in _cstats.get("spell", {}).items():
                    spelling_stats[_k] = spelling_stats.get(_k, 0) + _v

            # 合并：未变化章节保留原文，变化章节使用纠错结果
            text = chapter_checker.merge_chapters(chapters, corrected_dict)

            # 校对成功完成，保存章节哈希（崩溃后下次可重新校对）
            # 使用编码修复后的原始文本（非纠错后）计算哈希，与 check_incremental() 一致
            chapter_checker.save_hashes(original_text)

            # 记录中间步骤到 IntegrityTracker（否则 final 步骤的 prev_step 引用不存在）
            # _apply_corrections 是纯文本处理，不操作 tracker，需在此补充
            if not skip_backup:
                if not skip_spellcheck:
                    prev = "ads_removed" if not skip_ad_remove else "encoding_fixed"
                    tracker.record_step("spellchecked", text, prev_step=prev)
                if not skip_punctuation:
                    prev = "spellchecked" if not skip_spellcheck else ("ads_removed" if not skip_ad_remove else "encoding_fixed")
                    tracker.record_step("punctuation_fixed", text, prev_step=prev)
                if not skip_format:
                    prev = "punctuation_fixed" if not skip_punctuation else ("spellchecked" if not skip_spellcheck else ("ads_removed" if not skip_ad_remove else "encoding_fixed"))
                    tracker.record_step("formatted", text, prev_step=prev)

            # 应用自定义替换规则（校对完成后、输出前）
            text = apply_replace_rules(text, replace_rules)

            # 保存结果
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(text)

            # 完整性校验
            print("\n>>> 步骤 6/6: 完整性校验")
            if not skip_backup:
                # 根据实际执行的最后一个校对步骤计算 prev_step（与非分片模式一致）
                if not skip_format:
                    prev_final = "formatted"
                elif not skip_punctuation:
                    prev_final = "punctuation_fixed"
                elif not skip_spellcheck:
                    prev_final = "spellchecked"
                else:
                    prev_final = "encoding_fixed"
                tracker.record_step("final", text, prev_step=prev_final, stats=spelling_stats)
                tracker.save_hashes()
                tracker.generate_report(output_path)

    if not _use_chapter_incremental:
        # 判断是否需要分片
        should_chunk = file_size > 500 * 1024 or len(text) > 100_000

        if should_chunk and not (skip_spellcheck and skip_punctuation and skip_format):
            # 步骤 3：分片
            print("\n>>> 步骤 3/6: 智能分片")
            chunks = split_into_chunks(text, chunk_size=chunk_size)
            chunks_dir = save_chunks(chunks, work_dir)

            # 步骤 4：并行校对
            print("\n>>> 步骤 4/6: 并行校对（中文纠错 + 标点纠错 + 排版）")
            result = process_chunks_parallel(
                chunks_dir, max_workers=max_workers, model=model,
                custom_confusion=custom_confusion, proper_name_path=proper_name_path,
                skip_spellcheck=skip_spellcheck, skip_punctuation=skip_punctuation,
                skip_format=skip_format,
                llm_api_base=llm_api_base, llm_api_key=llm_api_key,
                llm_model_name=llm_model_name,
                language_model_path=language_model_path,
                llm_context_window=llm_context_window,
                llm_temperature=llm_temperature,
                resume=resume,
            )

            # 步骤 5：合并
            print("\n>>> 步骤 5/6: 合并整合")
            text, failed_ids = merge_chunks(chunks_dir, text, chunks)
            spelling_stats.update(result.get("spelling_stats", {}))
            if failed_ids:
                print(f"[提示] 以下分片未纠错（回退原文）: {failed_ids}")

            # 应用自定义替换规则（校对完成后、输出前）
            text = apply_replace_rules(text, replace_rules)

            # 保存结果（须在完整性校验前写入，供报告读取输出文件）
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(text)

            # 步骤 6：完整性校验
            print("\n>>> 步骤 6/6: 完整性校验")
            if not skip_backup:
                if not skip_format:
                    prev_final = "formatted"
                elif not skip_punctuation:
                    prev_final = "punctuation_fixed"
                elif not skip_spellcheck:
                    prev_final = "spellchecked"
                elif not skip_ad_remove:
                    prev_final = "ads_removed"
                else:
                    prev_final = "encoding_fixed"
                tracker.record_step("final", text, prev_step=prev_final, stats=spelling_stats)
                tracker.save_hashes()
                tracker.generate_report(output_path)

        else:
            if should_chunk:
                print("\n>>> 步骤 3-6: 跳过分片（所有校对步骤已跳过），直接输出")
            else:
                print("\n>>> 步骤 3-6: 文件较小，直接串行处理")

            # 步骤 3：中文纠错（pycorrector）
            if not skip_spellcheck:
                print("\n>>> 步骤 3/6: 中文错别字纠错（pycorrector 多模型级联）")
                corrector = ChineseTextCorrector(
                    model=model, custom_confusion=custom_confusion,
                    proper_name_path=proper_name_path,
                    language_model_path=language_model_path,
                    llm_api_base=llm_api_base, llm_api_key=llm_api_key,
                    llm_model_name=llm_model_name,
                    llm_context_window=llm_context_window,
                    llm_temperature=llm_temperature,
                )
                text = corrector.correct_text(text)
                spelling_stats.update(corrector.get_stats())
                if not skip_backup:
                    tracker.record_step("spellchecked", text,
                                        prev_step="ads_removed" if not skip_ad_remove else "encoding_fixed",
                                        stats=corrector.get_stats())
            else:
                print("\n>>> 步骤 3/6: 中文错别字纠错 [已跳过]")

            # 步骤 4：标点纠错
            if not skip_punctuation:
                print("\n>>> 步骤 4/6: 标点符号纠错（AutoCorrect + 自定义规则）")
                punct_corrector = PunctuationCorrector()
                text = punct_corrector.correct(text)
                if not skip_backup:
                    tracker.record_step("punctuation_fixed", text,
                                        prev_step="spellchecked" if not skip_spellcheck else "ads_removed")
            else:
                print("\n>>> 步骤 4/6: 标点符号纠错 [已跳过]")

            # 步骤 5：排版格式化
            if not skip_format:
                print("\n>>> 步骤 5/6: 排版格式化（中英文间距 + 全半角转换）")
                formatter = TextFormatter()
                text = formatter.format(text)
                if not skip_backup:
                    prev = "punctuation_fixed" if not skip_punctuation else ("spellchecked" if not skip_spellcheck else "ads_removed")
                    tracker.record_step("formatted", text, prev_step=prev)
            else:
                print("\n>>> 步骤 5/6: 排版格式化 [已跳过]")

            # 应用自定义替换规则（校对完成后、输出前）
            text = apply_replace_rules(text, replace_rules)

            # 保存结果（须在完整性校验前写入，供报告读取输出文件）
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(text)

            # 步骤 6：完整性校验
            print("\n>>> 步骤 6/6: 完整性校验")
            if not skip_backup:
                # 计算实际的前一步骤名（与分片模式保持一致）
                if not skip_format:
                    prev_final = "formatted"
                elif not skip_punctuation:
                    prev_final = "punctuation_fixed"
                elif not skip_spellcheck:
                    prev_final = "spellchecked"
                elif not skip_ad_remove:
                    prev_final = "ads_removed"
                else:
                    prev_final = "encoding_fixed"
                tracker.record_step("final", text, prev_step=prev_final, stats=spelling_stats)
                tracker.save_hashes()
                tracker.generate_report(output_path)

    # 生成 diff 对照报告（对所有模式生效）
    if diff_mode:
        generate_diff_report(original_text, text, output_path + ".diff.html")

    # 后置校验：扫描输出文本检测不合法标点组合
    post_warnings = post_check_punctuation(text)
    for w in post_warnings:
        print(w)

    # 章节统计（表格化格式）
    chapter_stats = count_errors_by_chapter(text)
    if chapter_stats:
        print("\n--- 章节统计 ---")
        # 表头
        print(f"  {'章节':<20} {'字数':>6} {'连续标点':>8} {'异常空行':>8} {'英文标点':>8} {'全角字符':>8} {'密度(千字)':>10}")
        print("  " + "-" * 78)
        for ch in chapter_stats:
            print(f"  {ch['title']:<20} {ch['char_count']:>6} {ch['consec_punct']:>8} "
                  f"{ch['abnormal_blank']:>8} {ch['en_punct']:>8} {ch['fullwidth']:>8} "
                  f"{ch['density']:>10}")
        # 汇总行
        total_chars = sum(ch["char_count"] for ch in chapter_stats)
        total_consec = sum(ch["consec_punct"] for ch in chapter_stats)
        total_blank = sum(ch["abnormal_blank"] for ch in chapter_stats)
        total_en = sum(ch["en_punct"] for ch in chapter_stats)
        total_fw = sum(ch["fullwidth"] for ch in chapter_stats)
        total_density = round(
            (total_consec + total_blank + total_en + total_fw) / total_chars * 1000, 2
        ) if total_chars > 0 else 0
        print("  " + "-" * 78)
        print(f"  {'合计':<20} {total_chars:>6} {total_consec:>8} "
              f"{total_blank:>8} {total_en:>8} {total_fw:>8} {total_density:>10}")

    # 角色名一致性检查（可选）
    if check_names:
        print("\n--- 角色名一致性检查 ---")
        name_warnings = check_name_consistency(text, name_table=name_table)
        for w in name_warnings:
            print(w)

    # 纠错质量评分
    print("\n--- 纠错质量评分 ---")
    # 收集实际纠错统计（从各步骤的 tracker 中提取）
    correction_stats: Dict[str, Any] = {"spell_errors": 0}
    if not skip_backup:
        try:
            # 注意：tracker 的存储属性是 hashes（非 steps）；同时纳入 final 步骤以覆盖分片/增量模式
            for step_name in ("spellchecked", "punctuation_fixed", "formatted", "final"):
                step_info = tracker.hashes.get(step_name)
                if step_info and isinstance(step_info, dict):
                    stats = step_info.get("stats", {})
                    if stats:
                        correction_stats.update(stats)
        except Exception:
            pass

    # 残留错别字检测：对最终文本再跑一次检测，统计"纠正后仍存在"的错误数。
    # 纠错成功的分片残留≈0；若某分片失败回退原文，此处能检出残留并反映到评分。
    # 仅本地模型支持 detect_only；LLM 模式返回 []（信任其纠错）。可用 --no-residual-check 关闭。
    residual_errors = 0
    if residual_check and not skip_spellcheck and model != "llm":
        try:
            _detector = ChineseTextCorrector(
                model=model, custom_confusion=custom_confusion,
                proper_name_path=proper_name_path,
                language_model_path=language_model_path,
            )
            residual_errors = len(_detector.detect_only(text))
            print(f"[质量评分] 残留错别字检测: {residual_errors} 处")
        except Exception as e:
            print(f"[质量评分] 残留错别字检测失败（按 0 计）: {e}")
            residual_errors = 0
    correction_stats["residual_errors"] = residual_errors

    quality = generate_quality_score(text, correction_stats, original_text, post_warnings,
                                  baseline_text=post_ad_text)
    print(f"  总分: {quality['total_score']}/100")
    for dim, score in quality["dimensions"].items():
        print(f"    {dim}: {score}")
    if quality["suggestions"]:
        print("  建议:")
        for s in quality["suggestions"]:
            print(f"    - {s}")
    # 追加质量评分到完整性报告
    if not skip_backup:
        try:
            report_path = Path(work_dir) / "integrity_report.txt"
            with open(report_path, "a", encoding="utf-8") as f:
                f.write(f"\n--- 纠错质量评分 ---\n")
                f.write(f"总分: {quality['total_score']}/100\n")
                for dim, score in quality["dimensions"].items():
                    f.write(f"  {dim}: {score}\n")
                if quality["suggestions"]:
                    f.write("建议:\n")
                    for s in quality["suggestions"]:
                        f.write(f"  - {s}\n")
        except Exception as e:
            print(f"[质量评分] 追加到完整性报告失败: {e}")

    output_size = os.path.getsize(output_path)
    print("\n" + "=" * 60)
    print(f"校对完成！")
    print(f"输出文件: {output_path} ({output_size / 1024:.1f} KB)")
    print(f"总字符数: {len(text)}")
    print(f"工作目录（含备份和校验报告）: {work_dir}")


def _edit_distance(s1: str, s2: str) -> int:
    """计算两个字符串的编辑距离（Levenshtein 距离）

    使用动态规划计算将 s1 变换为 s2 所需的最少单字符编辑操作
    （插入、删除、替换）次数。

    Args:
        s1: 第一个字符串
        s2: 第二个字符串

    Returns:
        编辑距离（非负整数）
    """
    m, n = len(s1), len(s2)
    if m == 0:
        return n
    if n == 0:
        return m
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            temp = dp[j]
            if s1[i - 1] == s2[j - 1]:
                dp[j] = prev
            else:
                dp[j] = 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
    return dp[n]


def check_name_consistency(text: str, name_table: Optional[str] = None) -> List[str]:
    """检查角色名一致性

    提取高频人名（引号内词、"XXX说/道"模式，出现5次以上），
    检测编辑距离为1的相似词对，输出警告。

    若提供 name_table 文件（每行一个人名），则只检查文本中出现的人名
    与表中人名的相似性。

    Args:
        text: 完整文本
        name_table: 人名表文件路径（每行一个人名），为 None 时自动提取

    Returns:
        警告信息列表
    """
    warnings: List[str] = []

    # 加载人名表（可选）
    known_names: set = set()
    if name_table:
        try:
            with open(name_table, "r", encoding="utf-8") as f:
                for line in f:
                    name = line.strip()
                    if name and not name.startswith("#"):
                        known_names.add(name)
        except Exception as e:
            msg = f"[角色名检查] 人名表加载失败: {e}"
            print(msg)
            logger.warning(msg)

    # 提取高频人名：引号内词、"XXX说/道/问/答/笑/叹"模式
    name_counter: Dict[str, int] = defaultdict(int)

    # 模式1：「XXX」说 / "XXX"道 等引号+动词模式
    for m in re.finditer(r'[「」""\'\'《》]([\u4e00-\u9fff]{2,4})[「」""\'\'》].{0,2}(说|道|问|答|笑|叹|喊|叫)', text):
        name_counter[m.group(1)] += 1

    # 模式2：XXX说/道/问/答/笑/叹/喊/叫（直接跟动词）
    for m in re.finditer(r'([\u4e00-\u9fff]{2,4})(说|道|问|答|笑|叹|喊|叫)', text):
        name = m.group(1)
        # 过滤掉常见非人名词（如"他说"、"我道"）
        if name not in ("他说", "她说", "我说", "你道", "它说", "这说", "那道", "于是", "所以"):
            name_counter[name] += 1

    # 模式3：引号内的2-4字中文词（可能是人名）
    for m in re.finditer(r'[「""\']([\u4e00-\u9fff]{2,4})[」""\']', text):
        name_counter[m.group(1)] += 1

    # 过滤：出现5次以上
    freq_names = {name for name, cnt in name_counter.items() if cnt >= 5}

    # 若有人名表，合并
    if known_names:
        freq_names = freq_names | known_names

    if len(freq_names) < 2:
        return warnings

    # 检测编辑距离为1的相似词对
    name_list = sorted(freq_names)
    checked_pairs: set = set()
    for i, n1 in enumerate(name_list):
        for n2 in name_list[i + 1:]:
            if (n1, n2) in checked_pairs:
                continue
            checked_pairs.add((n1, n2))
            # 长度差超过1不可能编辑距离为1
            if abs(len(n1) - len(n2)) > 1:
                continue
            dist = _edit_distance(n1, n2)
            if dist == 1:
                warnings.append(
                    f"[角色名检查] ⚠️ 疑似角色名不一致: '{n1}' vs '{n2}'（编辑距离=1），请检查是否同一角色"
                )

    if warnings:
        print(f"[角色名检查] 发现 {len(warnings)} 处疑似角色名不一致")
    else:
        print(f"[角色名检查] 共提取 {len(freq_names)} 个高频人名，未发现一致性问题")
    return warnings


def generate_quality_score(text: str, correction_stats: Dict[str, Any],
                           original_text: str,
                           post_warnings: Optional[List[str]] = None,
                           baseline_text: Optional[str] = None) -> Dict[str, Any]:
    """生成纠错质量评分

    从五个维度评估纠错质量：
    - 错别字（30%）：基于纠错统计中的错别字纠正数
    - 标点规范（25%）：基于英文标点残留和连续标点
    - 格式一致（15%）：基于全角字符和异常空行
    - 内容完整（20%）：基于纠错前后字符数变化
    - 后置校验（10%）：基于后置校验警告数

    Args:
        text: 纠错后文本
        correction_stats: 纠错统计字典
        original_text: 原文文本
        post_warnings: 已有的后置校验警告列表，避免重复调用

    Returns:
        {"total_score", "dimensions", "suggestions"} 质量评分字典
    """
    suggestions: List[str] = []
    # 完整性/错别字差异的基准：默认取原始文本，推荐传入"广告过滤后"的文本，
    # 避免去广告导致的字符下降被误判为内容丢失
    base_text = baseline_text if baseline_text is not None else original_text

    # 维度1：错别字（30%）—— 衡量"残留"错误（纠正后仍存在），而非"纠正了多少处"
    # （纠正得多不应扣分；残留越多才说明纠错不彻底。residual_errors 由 proofread
    #  对最终文本再跑一次检测得到；纠错成功的分片残留≈0，失败回退原文的分片会被检出）
    residual_errors = correction_stats.get("residual_errors", 0)
    spell_score = max(0, 100 - residual_errors * 5)
    if residual_errors > 10:
        suggestions.append(f"仍残留 {residual_errors} 处疑似错别字（可能部分分片纠错失败回退原文），"
                           f"建议用更强模型或人工复核")
    # 纠正数量仅作参考信息，不参与扣分（纠正得多不代表质量差）
    corrections_applied = correction_stats.get("total_errors", 0)
    if corrections_applied > 0:
        print(f"[质量评分] 本次共纠正 {corrections_applied} 处错别字（不影响错别字维度得分）")

    # 维度2：标点规范（25%）
    en_punct = len(re.findall(r'(?<=[\u4e00-\u9fff])[,.?!;:]', text))
    consec_punct = len(re.findall(r'[，。！？；：]{2,}', text))
    punct_issues = en_punct + consec_punct
    punct_score = max(0, 100 - punct_issues * 3)
    if en_punct > 10:
        suggestions.append(f"仍有 {en_punct} 处英文标点残留，建议加强标点纠错")

    # 维度3：格式一致（15%）
    fullwidth = len(re.findall(r'[Ａ-Ｚａ-ｚ０-９]', text))
    abnormal_blank = len(re.findall(r'\n{4,}', text))
    format_issues = fullwidth + abnormal_blank
    format_score = max(0, 100 - format_issues * 5)
    if abnormal_blank > 5:
        suggestions.append(f"存在 {abnormal_blank} 处异常空行，建议检查排版")

    # 维度4：内容完整（20%）—— 以 baseline_text（去广告后）为基准
    orig_len = len(base_text)
    corr_len = len(text)
    if orig_len > 0:
        ratio = abs(corr_len - orig_len) / orig_len
        completeness_score = max(0, 100 - int(ratio * 200))
        if ratio > 0.05:
            suggestions.append(f"纠错前后字符数变化较大（{ratio:.1%}），请检查内容是否丢失")
    else:
        completeness_score = 100

    # 维度5：后置校验（10%）—— 使用传入的警告列表，避免重复调用
    if post_warnings is None:
        post_warnings = post_check_punctuation(text)
    post_score = max(0, 100 - len(post_warnings) * 10)
    if post_warnings:
        suggestions.append(f"后置校验发现 {len(post_warnings)} 类问题，建议人工复核")

    # 加权总分
    total_score = (
        spell_score * 0.30
        + punct_score * 0.25
        + format_score * 0.15
        + completeness_score * 0.20
        + post_score * 0.10
    )

    return {
        "total_score": round(total_score, 1),
        "dimensions": {
            "错别字(30%)": spell_score,
            "标点规范(25%)": punct_score,
            "格式一致(15%)": format_score,
            "内容完整(20%)": completeness_score,
            "后置校验(10%)": post_score,
        },
        "suggestions": suggestions,
    }


def post_check_punctuation(text: str) -> List[str]:
    """后置校验：扫描输出文本检测不合法标点组合"""
    warnings = []
    # 连续重复标点（非省略号/破折号）
    if re.search(r'[，。！？；：]{2,}', text):
        count = len(re.findall(r'[，。！？；：]{2,}', text))
        warnings.append(f"[后置校验] ⚠️ 发现 {count} 处连续重复标点（如 ，， 。 等），请检查")
    # 行内前导空格标点（排除换行符，避免误报段落间空行后的正常标点）
    if re.search(r'[^\S\n][，。！？；：、]', text):
        warnings.append("[后置校验] ⚠️ 发现标点前有行内空格，请检查")
    # 空引号
    if re.search(r'[\u201c\u201d\u2018\u2019"\']\s*[\u201c\u201d\u2018\u2019"\']', text):
        warnings.append("[后置校验] ⚠️ 发现空引号，请检查")
    if not warnings:
        print("[后置校验] ✓ 未发现标点问题")
    return warnings


def count_errors_by_chapter(text: str) -> List[Dict[str, Any]]:
    """按章节统计可能错误密度，返回结构化数据列表

    每章统计维度：字符数、连续标点数、异常空行数、英文标点残留数、
    全角字符数，并计算每千字问题密度。

    Args:
        text: 完整文本

    Returns:
        [{"title", "char_count", "consec_punct", "abnormal_blank",
          "en_punct", "fullwidth", "density"}, ...] 结构化统计列表
        无章节标题时返回空列表
    """
    # 使用与 ChapterIncrementalChecker 相同的章节模式，支持中英文标题
    chapter_pattern = re.compile(
        r'^(第[一二三四五六七八九十百千零\d]+[章节回].*|Chapter\s+\d+.*)$',
        re.MULTILINE
    )
    chapters = chapter_pattern.split(text)
    results: List[Dict[str, Any]] = []
    # chapters[0] 是章节标题前的内容，之后交替为标题/正文
    for i in range(1, len(chapters), 2):
        title = chapters[i].strip()[:30]
        body = chapters[i + 1] if i + 1 < len(chapters) else ""
        char_count = len(body)
        if char_count == 0:
            continue
        # 连续重复标点（如 ，， 。。 ！！）
        consec_punct = len(re.findall(r'[，。！？；：]{2,}', body))
        # 异常空行（3 个及以上连续换行，即 2 个及以上空行）
        abnormal_blank = len(re.findall(r'\n{4,}', body))
        # 英文标点残留（中文语境中残留的英文逗号、句号、问号等）
        en_punct = len(re.findall(r'(?<=[\u4e00-\u9fff])[,.?!;:]', body))
        # 全角字符（全角字母数字）
        fullwidth = len(re.findall(r'[Ａ-Ｚａ-ｚ０-９]', body))
        # 每千字问题密度
        total_issues = consec_punct + abnormal_blank + en_punct + fullwidth
        density = (total_issues / char_count * 1000) if char_count > 0 else 0
        results.append({
            "title": title,
            "char_count": char_count,
            "consec_punct": consec_punct,
            "abnormal_blank": abnormal_blank,
            "en_punct": en_punct,
            "fullwidth": fullwidth,
            "density": round(density, 2),
        })
    return results


def _load_yaml_config(config_path: str, args) -> Any:
    """加载 YAML 配置文件，用配置值填充未在 CLI 显式设置的参数"""
    try:
        import yaml
    except ImportError:
        print("[配置] PyYAML 未安装，跳过配置文件加载（pip install pyyaml）")
        return args
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
        # 参数名映射：YAML key → argparse attribute
        key_map = {
            "model": "model", "chunk_size": "chunk_size", "parallel": "parallel",
            "custom_confusion": "custom_confusion", "proper_name_path": "proper_name_path",
            "language_model_path": "language_model_path", "work_dir": "work_dir",
            "llm_api_base": "llm_api_base", "llm_api_key": "llm_api_key",
            "llm_model_name": "llm_model_name", "llm_context_window": "llm_context_window",
            "temperature": "temperature", "ad_whitelist": "ad_whitelist",
            "name_table": "name_table",
            # 跳过开关
            "no_ad_remove": "no_ad_remove", "no_spellcheck": "no_spellcheck",
            "no_punctuation": "no_punctuation", "no_format": "no_format",
            "no_backup": "no_backup",
            # 功能开关
            "dry_run": "dry_run", "diff": "diff", "incremental": "incremental",
            "resume": "resume", "check_names": "check_names",
            "keep_blank_lines": "keep_blank_lines", "keep_separators": "keep_separators",
            "no_residual_check": "no_residual_check",
            # 外部文件
            "ad_patterns_file": "ad_patterns_file", "replace_rules": "replace_rules",
            # 日志
            "log_level": "log_level", "log_file": "log_file",
            # 批量
            "batch": "batch",
            # 输出路径
            "output": "output",
        }
        for yaml_key, attr in key_map.items():
            if yaml_key in config:
                # 只在 CLI 使用默认值时才用配置覆盖（检测是否显式传入较复杂，简化为：配置有值就覆盖默认）
                current_val = getattr(args, attr, None)
                if current_val is None or current_val == parser_defaults.get(attr):
                    setattr(args, attr, config[yaml_key])
        print(f"[配置] 已加载配置文件: {config_path}（{len(config)} 项）")
    except Exception as e:
        print(f"[配置] 配置文件加载失败: {e}")
    return args


# parser_defaults 用于 _load_yaml_config 判断是否为默认值（在 main 中赋值）
parser_defaults = {}


def check_incremental(input_path: str, work_dir: str, collapse_newlines: bool = True) -> bool:
    """增量校对：检查输入文件是否与上次相同

    使用 ChapterIncrementalChecker 进行章节级哈希比较：
    - 若文本有章节结构，逐章比较哈希；所有章节未变则返回 True（跳过）
    - 若文本无章节结构，退化为文件级哈希比较
    变化章节标题列表保存到 work_dir/changed_chapters.json，供 proofread() 读取。

    Args:
        input_path: 输入文件路径
        work_dir: 工作目录（用于持久化哈希和变化清单）

    Returns:
        True 表示无需校对（跳过），False 表示需要校对
    """
    os.makedirs(work_dir, exist_ok=True)  # 确保 work_dir 存在
    # 读取文件内容——使用与 proofread() 相同的编码检测，确保章节分割一致
    try:
        encoding = detect_encoding(input_path)
        raw_text = fix_encoding(input_path, encoding, collapse_newlines=collapse_newlines)
    except Exception:
        with open(input_path, "r", encoding="utf-8", errors="replace") as f:
            raw_text = f.read()

    checker = ChapterIncrementalChecker(work_dir)
    chapters = checker.split_by_chapters(raw_text)

    if not chapters:
        # 无章节结构：退化为文件级哈希
        with open(input_path, "rb") as f:
            current_hash = hashlib.sha256(f.read()).hexdigest()
        hash_file = Path(work_dir) / "input_hash.json"
        if hash_file.exists():
            try:
                with open(hash_file, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if saved.get("sha256") == current_hash:
                    print("[增量校对] 输入文件未变化（文件级哈希），跳过校对")
                    return True
            except Exception:
                pass
        try:
            with open(hash_file, "w", encoding="utf-8") as f:
                json.dump({"sha256": current_hash}, f)
        except Exception:
            pass
        print("[增量校对] 输入文件已变化或首次运行（文件级哈希），执行完整校对")
        return False

    # 有章节结构：做章节级哈希比较
    changed_chapters, changed_titles = checker.get_changed_chapters(raw_text)
    # 保存变化章节清单供 proofread() 使用
    changed_file = Path(work_dir) / "changed_chapters.json"
    try:
        with open(changed_file, "w", encoding="utf-8") as f:
            json.dump({"changed_titles": changed_titles}, f, ensure_ascii=False)
    except Exception as e:
        print(f"[增量校对] 保存变化章节清单失败: {e}")

    if not changed_chapters:
        print(f"[增量校对] 全部 {len(chapters)} 章均未变化，跳过校对")
        return True
    print(f"[增量校对] 检测到 {len(changed_chapters)}/{len(chapters)} 章有变化: "
          f"{changed_titles[:5]}")
    return False


def batch_proofread(input_dir: str, output_dir: str, **kwargs) -> Dict[str, Any]:
    """批量校对目录下所有 .txt 文件

    遍历输入目录下所有 .txt 文件，逐个调用 proofread() 进行校对，
    输出到指定目录。完成后输出成功/失败统计。

    Args:
        input_dir: 输入目录路径
        output_dir: 输出目录路径
        **kwargs: 传递给 proofread() 的其他参数

    Returns:
        {"success": int, "failed": int, "failed_files": list} 统计字典
    """
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    if not input_path.is_dir():
        print(f"[批量校对] 输入路径不是目录: {input_dir}")
        return {"success": 0, "failed": 0, "failed_files": []}

    output_path.mkdir(parents=True, exist_ok=True)
    txt_files = sorted(input_path.glob("*.txt"))
    if not txt_files:
        print(f"[批量校对] 目录下没有 .txt 文件: {input_dir}")
        return {"success": 0, "failed": 0, "failed_files": []}

    print(f"[批量校对] 发现 {len(txt_files)} 个 .txt 文件，开始批量校对...")
    success_count = 0
    failed_count = 0
    failed_files: List[str] = []

    for i, txt_file in enumerate(txt_files, 1):
        out_file = output_path / f"{txt_file.stem}_proofread{txt_file.suffix}"
        print(f"\n{'=' * 60}")
        print(f"[批量校对] ({i}/{len(txt_files)}) {txt_file.name}")
        print(f"{'=' * 60}")
        # 批量模式派生独立 work_dir：若用户显式指定了 work_dir，则每个文件
        # 在其下建独立子目录，避免各文件的 backup/校验报告/章节哈希互相覆盖。
        # （work_dir 为 None 时 proofread 会按输入文件 md5 自动派生，天然独立）
        file_kwargs = dict(kwargs)
        base_work_dir = file_kwargs.get("work_dir")
        if base_work_dir:
            file_kwargs["work_dir"] = str(Path(base_work_dir) / txt_file.stem)
        try:
            proofread(
                input_path=str(txt_file),
                output_path=str(out_file),
                **file_kwargs,
            )
            success_count += 1
            print(f"[批量校对] ✓ {txt_file.name} 校对完成")
        except Exception as e:
            failed_count += 1
            failed_files.append(txt_file.name)
            msg = f"[批量校对] ✗ {txt_file.name} 校对失败: {e}"
            print(msg)
            logger.error(msg)

    print(f"\n{'=' * 60}")
    print(f"[批量校对] 完成: 成功 {success_count}/{len(txt_files)}, 失败 {failed_count}")
    if failed_files:
        print(f"[批量校对] 失败文件: {failed_files}")
    return {"success": success_count, "failed": failed_count, "failed_files": failed_files}


def main():
    parser = argparse.ArgumentParser(
        description="小说校对工具 - 编码修复 → 广告过滤 → 分片并行校对 → 合并 → 校验",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python novel_proofreader.py 小说.txt
  python novel_proofreader.py 小说.txt -o 校对后.txt
  python novel_proofreader.py 小说.txt --model macbert --chunk-size 5000 --parallel 4
  python novel_proofreader.py 小说.txt --custom-confusion my_confusion.txt --proper-name-path my_names.txt
  python novel_proofreader.py 小说.txt --no-spellcheck --no-punctuation
        """
    )
    parser.add_argument("input", nargs="?", default=None, help="输入小说文件路径（--batch 模式下可省略）")
    parser.add_argument("-o", "--output", default=None, help="输出文件路径")
    parser.add_argument("--batch", default=None,
                        help="批量校对模式：指定输入目录，校对目录下所有 .txt 文件")
    parser.add_argument("--no-ad-remove", action="store_true", help="跳过广告过滤")
    parser.add_argument("--no-spellcheck", action="store_true", help="跳过中文错别字纠错")
    parser.add_argument("--no-punctuation", action="store_true", help="跳过标点符号纠错")
    parser.add_argument("--no-format", action="store_true", help="跳过排版格式化")
    parser.add_argument("--no-backup", action="store_true", help="跳过备份步骤（不推荐）")
    parser.add_argument("--model", default="macbert",
                        choices=["macbert", "t5", "kenlm", "qwen2.5", "qwen3", "gpt", "llm"],
                        help="纠错模型（默认: macbert；llm=大语言模型API；qwen3/gpt 需 GPU，自动回退 MacBERT）")
    parser.add_argument("--chunk-size", type=int, default=3000, help="分片字符数（默认: 3000）")
    parser.add_argument("--parallel", type=int, default=3, help="并行数（默认: 3）")
    parser.add_argument("--custom-confusion", default=None, help="自定义混淆集文件路径")
    parser.add_argument("--proper-name-path", default=None, help="自定义专名文件路径")
    parser.add_argument("--language-model-path", default=None,
                        help="kenlm 语言模型文件路径（自定义统计语言模型）")
    parser.add_argument("--work-dir", default=None, help="临时工作目录")
    parser.add_argument("--llm-api-base", default=None,
                        help="LLM API 地址（OpenAI 兼容格式，如 https://api.deepseek.com/v1）")
    parser.add_argument("--llm-api-key", default=None,
                        help="LLM API Key（也可通过环境变量 LLM_API_KEY 设置）")
    parser.add_argument("--llm-model-name", default="deepseek-chat",
                        help="LLM 模型名（默认: deepseek-chat；glm 用 glm-4-plus 等）")
    parser.add_argument("--llm-context-window", type=int, default=16000,
                        help="LLM 上下文窗口大小（默认: 16000，小窗口模型如 4K 需调小）")
    parser.add_argument("--temperature", type=float, default=0.1,
                        help="LLM 采样温度（默认: 0.1，越低越保守）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只检测不修改，输出错误清单报告")
    parser.add_argument("--diff", action="store_true",
                        help="生成原文 vs 纠错后对照 HTML 报告")
    parser.add_argument("--ad-whitelist", default=None,
                        help="广告白名单文件（每行一个保护词，含该词的行不被删除）")
    parser.add_argument("--name-table", default=None,
                        help="角色名/地名保护表文件（每行一个，防止被误纠）")
    parser.add_argument("--incremental", action="store_true",
                        help="增量校对：文件未变则跳过，按章节定位只校对新增内容")
    parser.add_argument("--ad-patterns-file", default=None,
                        help="外部广告模式文件（每行: 正则\\t描述，#开头为注释）")
    parser.add_argument("--replace-rules", default=None,
                        help="自定义替换规则文件（每行: 正则\\t替换为，#开头为注释），校对完成后输出前执行")
    parser.add_argument("--resume", action="store_true",
                        help="断点续传：跳过 out/ 目录中已完成的非空分片，仅校对未完成的分片")
    parser.add_argument("--check-names", action="store_true",
                        help="校对后执行角色名一致性检查（检测编辑距离为1的相似人名）")
    parser.add_argument("--keep-blank-lines", action="store_true",
                        help="保留大段空行：不把连续 4+ 换行折叠为 2 个空行（默认折叠）")
    parser.add_argument("--keep-separators", action="store_true",
                        help="保留装饰分隔线（——、===、*** 等），默认当作广告分隔删除")
    parser.add_argument("--no-residual-check", action="store_true",
                        help="关闭残留错别字二次检测（默认开启，用于质量评分；大文件可关闭以提速）")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                        help="日志级别（默认: INFO）")
    parser.add_argument("--log-file", default=None,
                        help="日志文件路径（为空时仅输出到控制台）")
    parser.add_argument("--config", default=None,
                        help="YAML 配置文件路径（参数名对应 CLI，CLI 参数覆盖配置文件）")

    args = parser.parse_args()
    global parser_defaults
    # 构建默认值字典用于 YAML 配置判断（不调 parse_args 避免必填位置参数报错）
    parser_defaults = {a.dest: a.default for a in parser._actions}

    # YAML 配置文件支持：加载后用 CLI 参数覆盖
    if args.config:
        args = _load_yaml_config(args.config, args)

    # 初始化日志系统
    setup_logging(args.log_level, args.log_file)

    # 参数下限校验，避免 0/负数导致 ThreadPoolExecutor 报错或每段一切
    if args.parallel < 1:
        parser.error(f"--parallel 必须 >= 1，当前值: {args.parallel}")
    if args.chunk_size < 100:
        parser.error(f"--chunk-size 必须 >= 100（字符），当前值: {args.chunk_size}（过小会导致分片爆炸）")

    # 批量校对模式
    if args.batch:
        if not os.path.isdir(args.batch):
            parser.error(f"--batch 路径不是目录: {args.batch}")
        output_dir = args.output if args.output else args.batch + "_proofread"
        batch_proofread(
            input_dir=args.batch,
            output_dir=output_dir,
            skip_ad_remove=args.no_ad_remove,
            skip_spellcheck=args.no_spellcheck,
            skip_punctuation=args.no_punctuation,
            skip_format=args.no_format,
            skip_backup=args.no_backup,
            model=args.model,
            chunk_size=args.chunk_size,
            max_workers=args.parallel,
            custom_confusion=args.custom_confusion,
            proper_name_path=args.proper_name_path,
            work_dir=args.work_dir,
            llm_api_base=args.llm_api_base,
            llm_api_key=args.llm_api_key,
            llm_model_name=args.llm_model_name,
            language_model_path=args.language_model_path,
            llm_context_window=args.llm_context_window,
            llm_temperature=args.temperature,
            dry_run=args.dry_run,
            diff_mode=args.diff,
            ad_whitelist=args.ad_whitelist,
            name_table=args.name_table,
            incremental=args.incremental,
            ad_patterns_file=args.ad_patterns_file,
            replace_rules=args.replace_rules,
            resume=args.resume,
            check_names=args.check_names,
            keep_blank_lines=args.keep_blank_lines,
            keep_separators=args.keep_separators,
            residual_check=not args.no_residual_check,
        )
        return

    if args.input is None:
        parser.error("缺少输入文件路径（或使用 --batch 指定目录）")

    if args.output is None:
        input_path = Path(args.input)
        args.output = str(input_path.parent / f"{input_path.stem}_proofread{input_path.suffix}")

    proofread(
        input_path=args.input, output_path=args.output,
        skip_ad_remove=args.no_ad_remove,
        skip_spellcheck=args.no_spellcheck,
        skip_punctuation=args.no_punctuation,
        skip_format=args.no_format,
        skip_backup=args.no_backup,
        model=args.model,
        chunk_size=args.chunk_size,
        max_workers=args.parallel,
        custom_confusion=args.custom_confusion,
        proper_name_path=args.proper_name_path,
        work_dir=args.work_dir,
        llm_api_base=args.llm_api_base,
        llm_api_key=args.llm_api_key,
        llm_model_name=args.llm_model_name,
        language_model_path=args.language_model_path,
        llm_context_window=args.llm_context_window,
        llm_temperature=args.temperature,
        dry_run=args.dry_run,
        diff_mode=args.diff,
        ad_whitelist=args.ad_whitelist,
        name_table=args.name_table,
        incremental=args.incremental,
        ad_patterns_file=args.ad_patterns_file,
        replace_rules=args.replace_rules,
        resume=args.resume,
        check_names=args.check_names,
        keep_blank_lines=args.keep_blank_lines,
        keep_separators=args.keep_separators,
        residual_check=not args.no_residual_check,
    )


if __name__ == "__main__":
    main()