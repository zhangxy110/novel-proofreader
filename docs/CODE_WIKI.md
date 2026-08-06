# novel-proofreader Code Wiki

> 小说文本全流程清洗与校对工具的代码百科。
> 本文基于源码精读生成，所有函数签名与文件路径均来自实际仓库。

---

## 目录

1. [项目概述](#1-项目概述)
2. [整体架构](#2-整体架构)
3. [目录结构](#3-目录结构)
4. [核心模块与职责](#4-核心模块与职责)
5. [关键类与函数说明（API 参考）](#5-关键类与函数说明api-参考)
6. [依赖关系](#6-依赖关系)
7. [项目运行方式](#7-项目运行方式)
8. [数据流与完整性保护](#8-数据流与完整性保护)
9. [扩展点](#9-扩展点)

---

## 1. 项目概述

### 1.1 定位

`novel-proofreader` 是一个面向中文小说文本的**全流程清洗与校对工具**，覆盖从原始 txt 文件到校对成稿的完整链路：乱码修复、广告过滤、错别字纠错、标点规范化、排版格式化，并内置内容完整性保护机制防止正文丢失。

### 1.2 核心特性

| 特性 | 说明 |
|------|------|
| 编码修复 | 自动检测编码（UTF-8/GBK/GB18030），修复乱码，统一换行符 |
| 广告过滤 | 正则 + 模糊匹配 + 连续短行块检测，支持白名单和自定义规则 |
| 智能分片 | 按段落边界累积字符，段落内不截断，超长段落自动拆分 |
| 双模式纠错 | LLM API（DeepSeek/GLM/OpenAI 兼容）或本地模型（pycorrector MacBERT/T5/Kenlm 级联） |
| 标点纠错 | 省略号/破折号标准化、中文语境标点转换、HTML 标签保护、括号配对检测 |
| 排版格式化 | CJK 间距、全半角转换、多余空行压缩 |
| 完整性保护 | 每步备份 + 哈希校验 + 差异日志，防止正文丢失 |
| 章节增量校对 | 按章节检测变化，只校对修改的章节 |
| 断点续传 | 崩溃后从中断的分片继续 |
| 批量处理 | 一键处理目录下所有 txt 文件 |
| 质量评分 | 五维度加权评分（错别字/标点规范/格式一致/内容完整/后置校验） |
| 角色名一致性检查 | 检测全文中编辑距离为 1 的相似人名变体 |
| 对照报告 | HTML 格式原文 vs 纠错后 diff 报告 |

### 1.3 许可证与来源

- **许可证**：MIT
- **语言**：Python 100%
- **借鉴项目**：分片架构借鉴 [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer)，纠错引擎深度集成 [shibing624/pycorrector](https://github.com/shibing624/pycorrector)

---

## 2. 整体架构

### 2.1 处理流程

整个校对流水线由 7 个编号步骤组成，主入口 [`proofread()`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2024) 串联执行：

```
输入文件
    │
    ▼
步骤 0: 内容保护 ─── 创建备份 + 计算原始哈希 (IntegrityTracker)
    │
    ▼
步骤 1: 编码检测 ─── chardet 自动检测 → 转 UTF-8 → 繁简转换
    │
    ▼
步骤 2: 广告过滤 ─── 正则规则 + 模糊匹配 + 连续短行块检测
    │
    ▼
步骤 3: 智能分片 ─── 按段落边界切分（默认 3000 字符/片）
    │
    ▼
步骤 4: 并行校对 ─── 每个分片独立执行以下子步骤
    │                    │
    │               ┌────┼────┐
    │               ▼    ▼    ▼
    │          4a.中文纠错  4b.标点纠错  4c.排版格式化
    │          (LLM API /   (AutoCorrect (CJK间距+全半角)
    │          pycorrector)  +自定义规则)
    │               │    │    │
    │               └────┼────┘
    │                    ▼
    │            成功分片 / 失败分片（重试后回退原文）
    │                    │
    ▼                    ▼
步骤 5: 合并整合 ─── 按序拼接 + 二次校验（is_continuation 不插空行）
    │
    ▼
步骤 6: 完整性校验 ─── 对比哈希 + 差异日志 + 质量评分 + 章节统计
    │
    ▼
输出文件 + 错误统计报告 + （可选）HTML diff 报告
```

### 2.2 分层设计

代码按职责分为四层：

| 层次 | 职责 | 代表组件 |
|------|------|---------|
| **CLI 层** | 参数解析、日志初始化、批量调度 | `main()`、`_load_yaml_config()`、`setup_logging()` |
| **编排层** | 串联流水线、增量/分片决策、完整性追踪 | `proofread()`、`IntegrityTracker`、`ChapterIncrementalChecker` |
| **处理层** | 具体文本变换（编码/广告/纠错/标点/排版） | `fix_encoding()`、`remove_ads()`、`ChineseTextCorrector`、`PunctuationCorrector`、`TextFormatter` |
| **并行/IO 层** | 分片调度、合并、diff 报告 | `split_into_chunks()`、`process_chunks_parallel()`、`merge_chunks()`、`generate_diff_report()` |

### 2.3 双模式纠错架构

工具支持两种纠错引擎，通过 `--model` 参数切换：

- **LLM 模式**（`--model llm`，推荐）：通过 OpenAI 兼容 API 调用大模型（DeepSeek/GLM 等），零本地依赖，纠错质量最高，同时完成错别字+标点纠错，I/O 密集天然并行。
- **本地模型模式**（`--model macbert/t5/kenlm`）：深度集成 pycorrector，多模型级联 fallback（MacBERT → T5 → Kenlm），非线程安全，强制串行。

两种模式由 [`ChineseTextCorrector`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L522) 统一封装，内部根据 `model_name` 决定加载 `LLMCorrector` 还是 pycorrector 模型。

---

## 3. 目录结构

```
novel-proofreader/
├── README.md                   中文 README：特性/用法/参数表
├── README.en.md                英文 README
├── README.ja.md                日文 README
├── SKILL.md                    Skill 定义文件：架构/流程/步骤详解/参数/依赖（18.7 KB）
├── scripts/
│   └── novel_proofreader.py    核心校对脚本（142 KB，3158 行）
├── tests/                      单元测试（unittest）
│   ├── __init__.py
│   ├── test_ad_filter.py       广告过滤测试
│   ├── test_chunking.py        分片与合并测试
│   ├── test_encoding.py        编码检测测试
│   ├── test_incremental.py     增量校对测试
│   ├── test_integrity.py       完整性追踪测试
│   └── test_punctuation.py     标点纠错测试
├── references/                 参考文档
│   ├── ad-patterns.md          广告过滤规则分类说明
│   └── content-protection.md   内容保护机制（五层）说明
└── .gitignore
```

### 各文件职责一句话说明

| 文件 | 职责 |
|------|------|
| [scripts/novel_proofreader.py](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py) | 唯一的核心脚本，包含全部业务逻辑：编码修复、广告过滤、分片、纠错、合并、完整性校验、CLI |
| [SKILL.md](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/SKILL.md) | Skill 定义文件（含 YAML front matter），既是文档也是 Agent Skill 入口 |
| [references/ad-patterns.md](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/references/ad-patterns.md) | 广告过滤规则的 8 大分类参考（URL/推广语/网站标语/盗版站名/下载声明/翻页提示/分隔线/重复行） |
| [references/content-protection.md](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/references/content-protection.md) | 内容保护五层机制说明（原始备份/哈希链/异常检测/分片回退/校验报告） |
| tests/test_*.py | 6 个测试文件，覆盖分片合并、标点纠错、广告过滤、编码检测、增量校对、完整性追踪 |

---

## 4. 核心模块与职责

主脚本 [scripts/novel_proofreader.py](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py) 按编号步骤组织代码，每个步骤以 `# ============` 注释块分隔。

### 步骤 0：内容保护（[L87-L184](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L87-L184)）

- **类**：`IntegrityTracker`
- **职责**：在任何修改前创建原始备份，记录每步哈希，检测字符数异常变化（>10% 警告），生成完整性校验报告。
- **关键方法**：`backup_original()`、`record_step()`、`save_hashes()`、`generate_report()`

### 步骤 1：编码检测与乱码修复（[L186-L239](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L186-L239)）

- **函数**：`detect_encoding()`、`_try_common_encodings()`、`fix_encoding()`
- **辅助**：`convert_traditional_to_simplified()`（[L1142](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1142)）繁简转换
- **职责**：chardet 自动检测编码，GB2312/GBK 升级到超集 GB18030 避免丢字，去 BOM、去乱码字符、统一换行符、压缩多余空行。

### 步骤 2：广告内容过滤（[L242-L395](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L242-L395)）

- **函数**：`_load_ad_patterns()`、`_load_ad_whitelist()`、`_normalize_line()`、`remove_ads()`
- **职责**：内置 24 条广告正则模式，支持外部自定义模式文件、白名单保护、连续短行块检测（3+ 短行含广告词整块删除）、模糊重复行检测（归一化后重复 5+ 次的短行删除）。

### 步骤 3：智能分片（[L398-L515](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L398-L515)）

- **数据类**：`Chunk`（`@dataclass`）
- **函数**：`split_into_chunks()`、`save_chunks()`
- **职责**：按空行分割段落，累积字符达 `chunk_size`（默认 3000）时在段落边界切割；超长段落（>chunk_size×2）按句末标点硬切分；用 `is_continuation` 标记段落内延续的分片，合并时不插空行。分片信息写入 `chunks/manifest.json`。

### 步骤 4a：中文错别字纠错（[L518-L846](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L518-L846)）

- **类**：`ChineseTextCorrector`（统一封装）、`LLMCorrector`（LLM 引擎）
- **职责**：多模型级联 LLM → MacBERT → T5 → Kenlm 逐级 fallback；类级模型缓存避免分片模式重复加载；错误类型五分类（音似/形似/语法/成语/专名）；自定义混淆集和专名保护。
- **LLM Prompt**：`LLM_CORRECTION_SYSTEM_PROMPT`（[L856](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L856)）严格约束只纠错不改写，保留原文风格和段落结构。

### 步骤 4b：标点纠错（[L1175-L1376](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1175-L1376)）

- **类**：`PunctuationCorrector`
- **职责**：双层纠错。第 1 层自定义规则：省略号/破折号/波浪号标准化、中文语境标点转换（按上下文字符判断）、HTML 标签保护、括号配对告警、中英标点混用去重。第 2 层 AutoCorrect 引擎（可选）：CJK 间距、全半角转换。

### 步骤 4c：排版格式化（[L1378-L1436](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1378-L1436)）

- **类**：`TextFormatter`
- **职责**：中英文之间自动加空格、中文后跟英文标点回退不加空格、全角字母数字转半角（保留中文标点）、连续空格合并、行首尾空格清理。

### 步骤 4d/4e：单分片校对与并行调度（[L1439-L1623](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1439-L1623)）

- **函数**：`proofread_chunk()`（单分片）、`process_chunks_parallel()`（并行调度）
- **职责**：`ThreadPoolExecutor` 并行处理各分片；本地模型强制串行（max_workers=1），LLM 模式保留并行；失败分片批量重新提交线程池重试；断点续传跳过已完成的 `out/` 文件。

### 步骤 5：合并整合（[L1626-L1665](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1626-L1665)）

- **函数**：`merge_chunks()`
- **职责**：按 `chunk_id` 顺序读取分片输出；失败分片回退原始内容；`is_continuation=True` 的分片直接拼接不加空行；字符数变化 >5% 警告。
- **辅助**：`generate_diff_report()`（[L1672](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1672)）用 `difflib.HtmlDiff` 生成 HTML 对照报告。

### 步骤 5c/6：增量校对、质量评分与后置校验

- **类**：`ChapterIncrementalChecker`（[L1746](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1746)）——按章节标题（第X章/Chapter N）分割，哈希比对只校对变化章节
- **函数**：`generate_quality_score()`（[L2661](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2661)）——五维度加权评分
- **函数**：`post_check_punctuation()`（[L2751](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2751)）——后置校验连续重复标点/空引号
- **函数**：`count_errors_by_chapter()`（[L2769](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2769)）——按章节统计问题密度
- **函数**：`check_name_consistency()`（[L2577](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2577)）——角色名一致性检查（编辑距离=1）

### 主流程与 CLI（[L2020-L3158](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2020-L3158)）

- **函数**：`proofread()`（主编排）、`main()`（CLI 入口）、`batch_proofread()`、`check_incremental()`、`apply_replace_rules()`、`_load_yaml_config()`
- **职责**：串联全部步骤；根据文件大小（>500KB 或 >10万字符）决策分片；LLM 模式默认跳过标点纠错；LLM 无 Key 且无 pycorrector 回退时显式报错退出；dry-run 模式只检测不修改。

---

## 5. 关键类与函数说明（API 参考）

### 5.1 类

#### `IntegrityTracker`（完整性追踪器）

> 定义于 [L91](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L91)

追踪每一步的哈希值，防止内容丢失。

| 成员 | 签名 | 说明 |
|------|------|------|
| `__init__` | `(work_dir: str)` | 创建 `backup/` 目录，初始化 `hashes` 字典和 `warnings` 列表 |
| `backup_original` | `(input_path: str) -> str` | 复制原始文件到 `backup/original.txt`，计算 SHA256 并记录 |
| `record_step` | `(step_name: str, text: str, prev_step: str = "original") -> str` | 写入步骤快照文件，记录哈希/字符数/段落数；与上一步对比，变化 >10% 生成警告 |
| `save_hashes` | `() -> None` | 将 `hashes` 字典保存到 `backup/hashes.json` |
| `generate_report` | `(output_path: str) -> str` | 生成 `integrity_report.txt`，含各步骤哈希、原始 vs 输出字符数对比、警告汇总 |
| `_sha256_file` | `@staticmethod (file_path: str) -> str` | 流式计算文件 SHA256（64KB 块） |
| `_char_count` | `@staticmethod (file_path: str) -> int` | 读取文件返回字符数 |

**属性**：`work_dir`、`backup_dir`、`hashes: Dict[str, Dict]`、`warnings: List[str]`

#### `Chunk`（分片数据类）

> 定义于 [L402](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L402)

```python
@dataclass
class Chunk:
    chunk_id: int
    start_line: int
    end_line: int
    content: str
    char_count: int
    is_continuation: bool = False  # 是否是前一分片的段落内延续
```

#### `ChineseTextCorrector`（中文纠错器，统一封装）

> 定义于 [L522](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L522)

多模型级联纠错器，统一 LLM 和 pycorrector 接口。

| 方法 | 签名 | 说明 |
|------|------|------|
| `__init__` | `(model="macbert", custom_confusion=None, proper_name_path=None, language_model_path=None, llm_api_base=None, llm_api_key=None, llm_model_name="deepseek-chat", llm_context_window=16000, llm_temperature=0.1)` | 配置纠错参数 |
| `_init_corrector` | `() -> None` | 按优先级初始化：LLM → MacBERT → T5 → Kenlm |
| `correct` | `(text: str) -> Dict[str, Any]` | 纠错并返回 `{"target", "errors", "error_count", "error_types"}` |
| `correct_text` | `(text: str) -> str` | 批量纠错（LLM 委托 LLMCorrector，本地模型逐段落处理） |
| `detect_only` | `(text: str) -> List[Dict]` | 仅检测错误位置（LLM 模式不支持） |
| `get_stats` | `() -> Dict[str, int]` | 返回错误类型统计 |
| `_classify_error_type` | `@staticmethod (error_word, correct_word) -> str` | 推断错误类型：音似/形似/语法/成语/专名 |

**类级缓存**：`_MODEL_CACHE: Dict[tuple, Dict]` 避免分片模式重复加载本地模型（MacBERT ~500MB）。

#### `LLMCorrector`（大语言模型纠错器）

> 定义于 [L874](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L874)

通过 OpenAI 兼容 API 调用大模型纠错，零本地依赖。

| 方法 | 签名 | 说明 |
|------|------|------|
| `__init__` | `(api_base, api_key, model_name="deepseek-chat", max_tokens=4096, temperature=0.1, timeout=120, max_retries=3, context_window=16000)` | 初始化配置，线程锁保护并发统计 |
| `correct_text` | `(text: str) -> str` | 批量纠错：单次调用或自动分块（超 token 上限时） |
| `_batch_correct` | `(text: str, safe_limit: int) -> str` | 预构建所有 payload 后 ThreadPoolExecutor 并发发送（max 4 并发） |
| `_call_api_with_payload` | `(payload_bytes: bytes) -> Optional[str]` | 发送请求，处理重试/限流退避/认证错误/截断检测（finish_reason=length 回退原文） |
| `correct` | `(text: str) -> Dict[str, Any]` | 与 pycorrector.correct 接口对齐 |

**关键设计**：
- 输入 token 预算 = `context_window - max_tokens - 200`（开销余量）
- 上下文增强：每块附带前一块原文最后 2 段作为上下文
- 截断检测：`finish_reason == "length"` 时回退原文，避免残缺文本丢正文

#### `PunctuationCorrector`（标点纠错器）

> 定义于 [L1179](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1179)

| 方法 | 签名 | 说明 |
|------|------|------|
| `correct` | `(text: str) -> str` | 执行 7 步标点纠错：省略号→破折号→波浪号→中文语境转换→二次省略号→括号配对→AutoCorrect→混用去重 |
| `_fix_cn_punctuation_in_context` | `(text: str) -> str` | 按上下文字符判断是否转换英文标点（HTML 标签保护） |
| `_fix_bracket_pairs` | `(text: str) -> str` | 括号配对告警（不自动补全） |
| `_fix_mixed_punctuation` | `(text: str) -> str` | 跨语言重复标点去重（`。.` → `。`），不折叠同语言叠用标点 |
| `get_stats` | `() -> Dict[str, int]` | 返回修正类型统计 |

**类属性**：`CN_PUNCT_MAP`、`ELLIPSIS_PATTERNS`、`DASH_PATTERNS`、`TILDE_PATTERNS`、`BRACKET_PAIRS`

#### `TextFormatter`（排版格式化器）

> 定义于 [L1382](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1382)

| 方法 | 签名 | 说明 |
|------|------|------|
| `format` | `(text: str) -> str` | 中英文加空格、回退中文后英文标点空格、全角字母数字转半角、合并连续空格、清理行首尾空格 |
| `_fullwidth_to_halfwidth_alnum` | `@staticmethod (text: str) -> str` | 仅转换全角字母数字（0xFF10-0xFF5A），保留中文标点不变 |
| `get_stats` | `() -> Dict[str, int]` | 返回修正统计 |

#### `ChapterIncrementalChecker`（章节级增量校对器）

> 定义于 [L1746](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1746)

| 方法 | 签名 | 说明 |
|------|------|------|
| `__init__` | `(work_dir: str)` | 设置 `chapter_hashes.json` 路径 |
| `split_by_chapters` | `(text: str) -> List[Tuple[str, str]]` | 按 `第X章/节/回` 或 `Chapter N` 分割，返回 `[(标题, 正文)]`；无章节返回空列表 |
| `get_changed_chapters` | `(text: str) -> Tuple[List, List]` | 返回需校对的章节（哈希比对）；**不保存哈希**，校对成功后须调 `save_hashes()` |
| `save_hashes` | `(text: str) -> None` | 校对成功后保存章节哈希（失败时勿调，以便下次重校） |
| `merge_chapters` | `(original_chapters, changed_chapters_dict) -> str` | 合并：变化章节用纠错结果，未变化章节保留原文 |

**类属性**：`CHAPTER_PATTERN`（正则，支持中英文章节标题）

### 5.2 核心函数

#### 编码处理

| 函数 | 签名 | 说明 |
|------|------|------|
| `detect_encoding` | `(file_path: str) -> str` | chardet 检测，GB2312/GBK 升级 GB18030；无 chardet 回退 `_try_common_encodings` |
| `_try_common_encodings` | `(file_path: str) -> str` | 依次尝试 utf-8/gb18030/utf-16/big5 |
| `fix_encoding` | `(file_path: str, encoding: str) -> str` | 解码、去 BOM、去 `\ufffd`/`\x00`、统一换行、压缩 4+ 连续换行为 3 |
| `convert_traditional_to_simplified` | `(text: str) -> str` | 优先 OpenCC（语境感知），回退 pycorrector 逐字映射 |

#### 广告过滤

| 函数 | 签名 | 说明 |
|------|------|------|
| `_load_ad_patterns` | `(custom_path: Optional[str] = None) -> List[Tuple[str, str]]` | 返回内置 24 条模式；可追加外部文件（`正则\t描述` 格式） |
| `_load_ad_whitelist` | `(whitelist_path: Optional[str]) -> set` | 加载白名单保护词 |
| `_normalize_line` | `(line: str) -> str` | 归一化：去标点/空格/全半角差异，用于模糊匹配 |
| `remove_ads` | `(text: str, whitelist=None, custom_path=None) -> str` | 三重检测：连续短行块（3+ 短行含广告词）、模糊重复行（归一化后 5+ 次）、精确 pattern 匹配 |

#### 分片与合并

| 函数 | 签名 | 说明 |
|------|------|------|
| `split_into_chunks` | `(text: str, chunk_size: int = 3000) -> List[Chunk]` | 按段落边界切分，超长段落按句末标点硬切，标记 `is_continuation` |
| `save_chunks` | `(chunks: List[Chunk], work_dir: str) -> Path` | 创建 `chunks/{in,out,error}/` 目录，写 `manifest.json`，清理上次残留 |
| `merge_chunks` | `(chunks_dir: Path, original_text: str, chunks: List[Chunk]) -> tuple` | 返回 `(merged_text, failed_chunk_ids)`；失败分片回退原文；延续分片不插空行 |
| `proofread_chunk` | `(chunk_id, input_file, output_file, model="macbert", ...) -> Dict[str, Any]` | 校对单分片（中文纠错+标点+排版），返回 `{"chunk_id", "status", "chars", "stats"}` |
| `process_chunks_parallel` | `(chunks_dir, max_workers=3, model="macbert", ..., resume=False) -> Dict[str, Any]` | 线程池并行调度；本地模型强制串行；失败分片批量重试；断点续传跳过已完成分片 |

#### 主流程与辅助

| 函数 | 签名 | 说明 |
|------|------|------|
| `proofread` | `(input_path, output_path, ...) -> None` | **主编排函数**，串联全部步骤，参数 30+ 个 |
| `main` | `() -> None` | CLI 入口，argparse 参数解析，YAML 配置加载，批量模式分支 |
| `batch_proofread` | `(input_dir, output_dir, **kwargs) -> Dict[str, Any]` | 批量校对目录下所有 .txt，返回成功/失败统计 |
| `check_incremental` | `(input_path: str, work_dir: str) -> bool` | 增量检查：有章节结构做章节级哈希，无则文件级哈希；返回 True 表示可跳过 |
| `generate_diff_report` | `(original, corrected, output_path) -> str` | `difflib.HtmlDiff` 生成 HTML 对照报告（绿增红删黄改） |
| `generate_quality_score` | `(text, correction_stats, original_text, post_warnings=None) -> Dict[str, Any]` | 五维度加权评分：错别字30%+标点25%+格式15%+完整20%+后置10% |
| `post_check_punctuation` | `(text: str) -> List[str]` | 后置校验：连续重复标点、行内空格标点、空引号 |
| `count_errors_by_chapter` | `(text: str) -> List[Dict[str, Any]]` | 按章节统计连续标点/异常空行/英文标点/全角字符密度 |
| `check_name_consistency` | `(text: str, name_table=None) -> List[str]` | 提取高频人名（引号内词、"XXX说"模式），检测编辑距离=1 的相似词对 |
| `apply_replace_rules` | `(text: str, rules_path: Optional[str]) -> str` | 应用自定义替换规则（`正则\t替换为` 格式），校对后输出前执行 |
| `_apply_corrections` | `(text, model, ...) -> Tuple[str, Dict[str, Any]]` | 内部辅助：纯文本纠错流水线（无文件 IO），供章节增量复用 |
| `_edit_distance` | `(s1: str, s2: str) -> int` | Levenshtein 编辑距离（动态规划） |
| `setup_logging` | `(log_level="INFO", log_file=None) -> None` | 配置日志系统 |
| `_get_progress_bar` | `(iterable, total=None, desc="")` | tqdm 进度条，不可用时降级为普通迭代 |
| `_load_yaml_config` | `(config_path: str, args) -> Any` | 加载 YAML 配置，CLI 参数覆盖配置 |

### 5.3 模块级常量

| 常量 | 位置 | 说明 |
|------|------|------|
| `logger` | [L25](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L25) | 模块级 logger（`logging.getLogger("novel_proofreader")`） |
| `LLM_CORRECTION_SYSTEM_PROMPT` | [L856](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L856) | LLM 系统提示词（6 条规则约束只纠错不改写） |
| `LLM_CORRECTION_USER_TEMPLATE` | [L866](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L866) | LLM 用户消息模板 |
| `LLM_CORRECTION_USER_TEMPLATE_WITH_CONTEXT` | [L868](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L868) | 带前文上下文的用户消息模板 |
| `parser_defaults` | [L2868](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2868) | argparse 默认值字典，供 YAML 配置判断 |

---

## 6. 依赖关系

### 6.1 运行模式依赖矩阵

| 依赖 | LLM 模式 | 本地模型模式 | 说明 |
|------|:--------:|:----------:|------|
| Python 标准库 | ✅ 必需 | ✅ 必需 | `argparse`/`hashlib`/`json`/`logging`/`re`/`shutil`/`sys`/`os`/`time`/`concurrent.futures`/`dataclasses`/`pathlib`/`typing`/`collections`/`difflib`/`urllib.request` |
| `chardet>=5.0` | 可选 | 必需 | 编码自动检测（无则回退 `_try_common_encodings`） |
| `pycorrector>=1.1.0` | 不需要 | 必需 | MacBERT/T5/Kenlm 中文纠错引擎 |
| `autocorrect-py>=2.0` | 不需要 | 可选 | 增强标点纠错（AutoCorrect 引擎） |
| `pypinyin` | 不需要 | 可选 | 音似错误分类（拼音识别） |
| `opencc` | 可选 | 可选 | 繁简转换（语境感知，精度更高） |
| `tqdm` | 可选 | 可选 | 进度条显示 |
| `pyyaml` | 可选 | 可选 | `--config` YAML 配置文件支持 |

### 6.2 外部项目依赖

| 项目 | 用途 | 集成方式 |
|------|------|---------|
| [shibing624/pycorrector](https://github.com/shibing624/pycorrector) | 中文错别字纠错引擎 | `MacBertCorrector`/`T5Corrector`/`Corrector`（Kenlm） |
| [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer) | 分片架构设计理念 | 借鉴段落边界切分策略 |
| OpenAI 兼容 API | LLM 纠错 | `urllib.request` 直接调用，支持 DeepSeek/GLM/任意兼容接口 |

### 6.3 模块内调用关系

```
main()
 ├─ _load_yaml_config()  ── YAML 配置
 ├─ setup_logging()
 ├─ batch_proofread() ──── 批量模式
 │    └─ proofread() × N
 └─ proofread() ─────────── 主编排
      ├─ IntegrityTracker.backup_original()
      ├─ detect_encoding() / fix_encoding()
      ├─ convert_traditional_to_simplified()
      ├─ remove_ads() ── _load_ad_patterns() / _load_ad_whitelist() / _normalize_line()
      ├─ [章节增量] ChapterIncrementalChecker.split_by_chapters() / merge_chapters()
      │    └─ _apply_corrections() ── ChineseTextCorrector / PunctuationCorrector / TextFormatter
      ├─ [分片模式]
      │    ├─ split_into_chunks() ── Chunk
      │    ├─ save_chunks()
      │    ├─ process_chunks_parallel()
      │    │    └─ proofread_chunk() × N ── ChineseTextCorrector / PunctuationCorrector / TextFormatter
      │    └─ merge_chunks()
      ├─ [串行模式] ChineseTextCorrector / PunctuationCorrector / TextFormatter 直接调用
      ├─ apply_replace_rules()
      ├─ generate_diff_report() ── [可选]
      ├─ post_check_punctuation()
      ├─ count_errors_by_chapter()
      ├─ check_name_consistency() ── _edit_distance() ── [可选]
      └─ generate_quality_score()
```

**类内 fallback 链**（`ChineseTextCorrector._init_corrector`）：

```
LLM (LLMCorrector) → MacBERT → T5 → Kenlm → (不可用，纠错跳过)
```

---

## 7. 项目运行方式

### 7.1 环境准备

```bash
# LLM 模式（推荐，零额外依赖）
# 仅需 Python 3.8+ 标准库

# 本地模型模式
pip install chardet pycorrector autocorrect-py --break-system-packages
# 可选增强
pip install pypinyin opencc tqdm pyyaml
```

### 7.2 LLM 模式（推荐，纠错质量最高）

```bash
# 使用 DeepSeek
python scripts/novel_proofreader.py 小说.txt -o 小说_校对.txt \
  --model llm \
  --llm-api-base https://api.deepseek.com/v1 \
  --llm-api-key sk-your-key \
  --llm-model-name deepseek-chat

# 使用 GLM
python scripts/novel_proofreader.py 小说.txt \
  --model llm \
  --llm-api-base https://open.bigmodel.cn/api/paas/v4 \
  --llm-api-key your-key \
  --llm-model-name glm-4-plus

# 通过环境变量设置（避免命令行暴露 Key）
export LLM_API_KEY="sk-your-key"
export LLM_API_BASE="https://api.deepseek.com/v1"
python scripts/novel_proofreader.py 小说.txt --model llm --llm-model-name deepseek-chat
```

### 7.3 本地模型模式

```bash
# 默认 MacBERT
python scripts/novel_proofreader.py 小说.txt -o 小说_校对.txt --model macbert

# 轻量 Kenlm（CPU 友好）
python scripts/novel_proofreader.py 小说.txt --model kenlm

# 只检测不修改
python scripts/novel_proofreader.py 小说.txt --dry-run
```

### 7.4 高级用法

```bash
# 章节增量校对（只校对变化章节）
python scripts/novel_proofreader.py 小说.txt --incremental

# 批量处理目录
python scripts/novel_proofreader.py --batch ./novels/ -o ./proofread/

# 断点续传
python scripts/novel_proofreader.py 小说.txt --resume

# 生成 HTML 对照报告
python scripts/novel_proofreader.py 小说.txt --diff

# 自定义广告规则 + 角色名检查
python scripts/novel_proofreader.py 小说.txt \
  --ad-patterns-file my_patterns.txt \
  --check-names \
  --name-table my_names.txt

# 分片模式（大文件）
python scripts/novel_proofreader.py 小说.txt --chunk-size 3000 --parallel 4

# 自定义混淆集 + 专名保护
python scripts/novel_proofreader.py 小说.txt \
  --custom-confusion my_confusion.txt \
  --proper-name-path my_names.txt

# YAML 配置文件
python scripts/novel_proofreader.py 小说.txt --config config.yaml
```

### 7.5 CLI 参数一览

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `input` | - | 输入文件路径（`--batch` 模式可省略） |
| `-o, --output` | `<input>_proofread.txt` | 输出文件路径 |
| `--batch` | - | 批量模式：指定输入目录 |
| `--model` | `macbert` | 纠错模型：`macbert`/`t5`/`kenlm`/`qwen2.5`/`qwen3`/`gpt`/`llm` |
| `--chunk-size` | `3000` | 分片字符数（最小 100） |
| `--parallel` | `3` | 并行数（最小 1；本地模型自动降为 1） |
| `--no-ad-remove` | False | 跳过广告过滤 |
| `--no-spellcheck` | False | 跳过中文纠错 |
| `--no-punctuation` | False | 跳过标点纠错 |
| `--no-format` | False | 跳过排版格式化 |
| `--no-backup` | False | 跳过备份（不推荐） |
| `--custom-confusion` | - | 自定义混淆集文件（`错误词 正确词` 每行） |
| `--proper-name-path` | - | 专名文件（每行一个） |
| `--language-model-path` | - | kenlm 自定义语言模型 |
| `--work-dir` | `/tmp/novel_proofreader_<hash>` | 临时工作目录 |
| `--llm-api-base` | - | LLM API 地址（OpenAI 兼容格式） |
| `--llm-api-key` | - | LLM API Key（或环境变量 `LLM_API_KEY`） |
| `--llm-model-name` | `deepseek-chat` | LLM 模型名 |
| `--llm-context-window` | `16000` | LLM 上下文窗口大小 |
| `--temperature` | `0.1` | LLM 采样温度 |
| `--dry-run` | False | 只检测不修改，输出错误清单 |
| `--diff` | False | 生成 HTML 对照报告 |
| `--ad-whitelist` | - | 广告白名单文件（每行一个保护词） |
| `--ad-patterns-file` | - | 自定义广告模式文件（`正则\t描述`） |
| `--name-table` | - | 角色名/地名保护表 |
| `--incremental` | False | 增量校对 |
| `--replace-rules` | - | 自定义替换规则文件（`正则\t替换为`） |
| `--resume` | False | 断点续传 |
| `--check-names` | False | 角色名一致性检查 |
| `--log-level` | `INFO` | 日志级别 |
| `--log-file` | - | 日志输出文件 |
| `--config` | - | YAML 配置文件（CLI 参数覆盖配置） |

### 7.6 运行测试

```bash
python -m unittest discover tests/ -v
```

测试覆盖（6 个文件，均通过 `sys.path.insert` 导入 `scripts/novel_proofreader` 模块）：

| 测试文件 | 覆盖范围 |
|---------|---------|
| test_chunking.py | `split_into_chunks`/`save_chunks`/`merge_chunks`（段落边界、超长段落延续、回退） |
| test_punctuation.py | `PunctuationCorrector`（省略号/破折号/波浪号/中文语境/括号/HTML 保护/配对告警）、`post_check_punctuation` |
| test_ad_filter.py | `remove_ads`/`_normalize_line`（关键词/URL/白名单/模糊重复/短行块/正常文本保护） |
| test_encoding.py | `fix_encoding`/`_try_common_encodings`（BOM/换行/乱码/空行/UTF-8/GB18030） |
| test_incremental.py | `check_incremental`（首次/未变/变化/哈希文件编码） |
| test_integrity.py | `IntegrityTracker`（备份/哈希/字符数/警告阈值/报告/`_sha256_file`） |

---

## 8. 数据流与完整性保护

### 8.1 工作目录结构

```
<work_dir>/
├── backup/
│   ├── original.txt          # 原始文件备份（只读保护）
│   ├── encoding_fixed.txt    # 编码修复后
│   ├── ads_removed.txt       # 广告过滤后
│   ├── spellchecked.txt      # 纠错后（串行模式）
│   ├── punctuation_fixed.txt # 标点后（串行模式）
│   ├── formatted.txt         # 排版后（串行模式）
│   ├── final.txt             # 最终输出
│   └── hashes.json           # 哈希链记录
├── chunks/
│   ├── manifest.json         # 分片清单（含 is_continuation）
│   ├── in/                   # 分片输入（0000.txt, 0001.txt, ...）
│   ├── out/                  # 分片输出（校对后）
│   └── error/                # 失败分片错误信息
├── chapter_hashes.json       # 章节哈希（增量校对）
├── changed_chapters.json     # 变化章节清单
├── input_hash.json           # 文件级哈希（无章节结构时）
└── integrity_report.txt      # 完整性校验 + 质量评分报告
```

### 8.2 五层保护机制

1. **原始备份**：`IntegrityTracker.backup_original()` 在任何修改前复制原始文件，备份文件只读。
2. **哈希链追踪**：`record_step()` 每步记录 SHA256/字符数/段落数到 `hashes.json`。
3. **异常检测**：每步与上一步对比，变化 <5% 静默通过，5%~10% 警告，>10% 高亮警告。
4. **分片回退**：分片失败重试 3 次后回退原始内容，合并时保留所有分片（含回退分片）。
5. **校验报告**：`generate_report()` 生成 `integrity_report.txt`，追加质量评分。

### 8.3 哈希链记录格式

`backup/hashes.json` 示例：

```json
{
  "original": {
    "path": "/tmp/.../backup/original.txt",
    "sha256": "abc123...",
    "size_bytes": 102400,
    "char_count": 50000
  },
  "encoding_fixed": {
    "path": "/tmp/.../backup/encoding_fixed.txt",
    "sha256": "def456...",
    "char_count": 49800,
    "para_count": 1200
  },
  "ads_removed": { "sha256": "ghi789...", "char_count": 47000, "para_count": 1150 }
}
```

### 8.4 质量评分维度

`generate_quality_score()` 从五个维度加权评分：

| 维度 | 权重 | 评分依据 |
|------|:----:|---------|
| 错别字 | 30% | 纠错统计中的错别字纠正数（无统计时用 difflib 估算） |
| 标点规范 | 25% | 英文标点残留数 + 连续标点数 |
| 格式一致 | 15% | 全角字符数 + 异常空行数 |
| 内容完整 | 20% | 纠错前后字符数变化率 |
| 后置校验 | 10% | 后置校验警告数 |

总分 = 各维度得分 × 权重之和（满分 100），并输出改进建议。

---

## 9. 扩展点

### 9.1 自定义广告规则

**文件格式**：每行 `正则\t描述`，`#` 开头为注释。

```text
# my_patterns.txt
感谢.*打赏	打赏感谢
请访问.*novel123\.com	特定网站
```

**使用**：`--ad-patterns-file my_patterns.txt`，与内置 24 条模式合并（追加到末尾）。无效正则自动跳过并警告。加载逻辑见 [`_load_ad_patterns()`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L246)。

### 9.2 广告白名单

**文件格式**：每行一个保护词，`#` 开头为注释。含保护词的行不被删除。

**使用**：`--ad-whitelist whitelist.txt`，加载逻辑见 [`_load_ad_whitelist()`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L319)。

### 9.3 自定义混淆集

**文件格式**：每行 `错误词 正确词`（空格分隔），覆盖模型默认纠错行为，保护专有名词不被误纠。

**使用**：`--custom-confusion my_confusion.txt`

### 9.4 专名保护表

**文件格式**：每行一个专有名词（人名/地名），防止被误纠。

**使用**：`--proper-name-path my_names.txt`；`--name-table` 会与 `proper_name_path` 合并到 `merged_proper_names.txt`。

### 9.5 自定义替换规则

**文件格式**：每行 `正则\t替换为`，`#` 开头为注释。校对完成后、输出前执行。

```text
# my_rules.txt
老地方	秘密基地
\d+年\d+月\d+日	[日期]
```

**使用**：`--replace-rules my_rules.txt`，见 [`apply_replace_rules()`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L1968)。

### 9.6 YAML 配置文件

支持 `--config config.yaml`，参数名对应 CLI 参数名（下划线形式）。CLI 参数覆盖配置文件值。加载逻辑见 [`_load_yaml_config()`](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/scripts/novel_proofreader.py#L2820)。

```yaml
# config.yaml 示例
model: llm
llm_api_base: https://api.deepseek.com/v1
llm_model_name: deepseek-chat
chunk_size: 3000
parallel: 4
check_names: true
log_level: INFO
```

### 9.7 作为 Agent Skill 使用

[SKILL.md](file:///Users/mech_z/Library/Application%20Support/TRAE%20SOLO%20CN/ModularData/ai-agent/work-mode-projects/6a72d536fad36df14fefb495/novel-proofreader/SKILL.md) 包含 YAML front matter（`name: novel-proofreader`），可被 Agent 框架识别为 Skill。当用户提到"小说校对"、"小说纠错"、"清洗小说"、"去广告"、"修复乱码"、"proofread novel" 等关键词时触发，Agent 自动调用 `scripts/novel_proofreader.py` 完成校对。

---

> 本 Wiki 基于仓库 `zhangxy110/novel-proofreader` main 分支（commit b1da626）源码生成。
