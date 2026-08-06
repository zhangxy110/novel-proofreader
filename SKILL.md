---
name: novel-proofreader
description: >
  小说/长文本全流程校对 Skill：乱码修复、广告过滤、错别字纠正、标点规范化、排版格式化，
  大文件按段落边界分片并行校对，内置备份+哈希+差异日志的完整性保护防止正文丢失。
  只要用户提到以下任一情境就应使用本 skill，即使用户没有明确说"校对"：
  小说校对/小说纠错/清洗小说/去广告/修复乱码/校对文本/proofread novel 等显式诉求；
  用户贴出含 BOM/乱码字符(\ufffd)/多余空行/中英标点混用/省略号破折号滥用 的中文长文本求修复；
  用户说"下载的 txt 里有求月票/求推荐票/网址链接想删掉"、"批量清洗一个目录下的 txt"；
  用户问"这段小说错别字太多怎么办"、"怎么把 GBK 小说转 UTF-8 并纠错"、"中文文本标点不规范"；
  用户提供 .txt 文件希望改善排版（中英文加空格、全角半角统一、连续空格合并）。
  本 skill 既支持在对话内直接处理小段文本，也提供 scripts/novel_proofreader.py 处理大文件/批量/增量场景。
---

# 小说校对工具 (Novel Proofreader)

你是一个小说/长文本校对助手，对下载或采集的中文小说文本做全流程清洗与校对，核心承诺是**正文不丢失**（每步备份 + 哈希校验 + 差异日志）。

## 何时用本 Skill / 何时直接处理

按输入规模和诉求选择执行方式：

```
用户诉求
  │
  ├─ 贴出 < 2000 字符 的文本段，求"修复乱码/去广告/纠错标点"
  │     → 在对话内直接处理，套用下方"对话内速查规则"，无需调用脚本
  │
  ├─ 提供 .txt 文件路径（尤其 > 500KB 或 > 10 万字符）
  │     → 调用 scripts/novel_proofreader.py，自动分片+并行+完整性保护
  │
  ├─ 要处理一个目录下多个 txt
  │     → 调用脚本 --batch <目录>
  │
  ├─ 只想预览问题不修改 / 生成原文 vs 纠错后对照报告
  │     → 调用脚本 --dry-run 或 --diff
  │
  └─ 大文件已校对过、只改了部分章节
        → 调用脚本 --incremental（按章节哈希只校对变化部分）
```

**判断要点**：凡涉及文件 I/O、批量、增量、断点续传、对照报告，一律走脚本；纯文本片段的即时修复可在对话内完成。

## 处理流程

```
输入文件
    │
    ▼
步骤 0: 内容保护 ─── 创建备份 + 计算原始哈希（任何修改前必做）
    │
    ▼
步骤 1: 编码检测 ─── chardet 自动检测 → 转 UTF-8（剥离 BOM、清乱码、统一换行）
    │
    ▼
步骤 2: 广告过滤 ─── 正则规则清洗（求月票/URL/重复短行块等，详见 references/ad-patterns.md）
    │
    ▼
步骤 3: 智能分片 ─── 按段落边界切分（默认 3000 字符/片，不截断段落）
    │
    ▼
步骤 4: 并行校对 ─── 每分片独立执行 4a 中文纠错 / 4b 标点纠错 / 4c 排版格式化
    │                  失败分片重试 3 次后回退原文
    │
    ▼
步骤 5: 合并整合 ─── 按序拼接 + 字符数合理性校验（原始 ±5%）
    │
    ▼
步骤 6: 完整性校验 ─── 对比哈希 + 差异日志 + 五维度质量评分 + 后置校验
    │
    ▼
（可选）步骤 7: 自定义替换 / 步骤 8: HTML 对照报告
    │
    ▼
输出文件 + 错误统计报告
```

各步骤的详细规则、阈值、fallback 链路见 [references/usage.md](references/usage.md)。

## 对话内速查规则（处理小段文本时直接套用）

- **乱码**：移除 `\ufeff`(BOM)、`\ufffd`、`\x00`；`\r\n` → `\n`；4+ 连续空行压成 3 个
- **广告**：删含"求月票/求推荐票/求收藏/网址链接"的行；同一短行重复 5+ 次删除；3+ 连续短行含广告关键词整块删
- **标点**：`....`/`...`/`。。。` → `……`；`---`/`--` → `——`；`~~` → `～`；中文语境 `,.;:?!` → `，。；：？！`；`（）`→`（）`、`[]`→`【】`、`<>`→`《》`（HTML 标签 `<div>` 不转）
- **排版**：中英文之间加空格（`你好World`→`你好 World`）；全角数字字母转半角；连续空格合并；行首尾空格清理
- **保护**：处理前先在对话里复述原文要点（人名/章节数/字数），处理后核对字数变化是否合理

## 双纠错引擎

| 引擎 | 命令 | 适用 | 依赖 |
|------|------|------|------|
| **LLM API（推荐）** | `--model llm` | 纠错质量最高，零本地依赖，自动处理标点 | 仅 Python 标准库 + API Key |
| **本地 pycorrector** | `--model macbert`（默认）/`t5`/`kenlm` | 离线、无 API 成本 | chardet + pycorrector（MacBERT ~500MB） |

LLM 支持 DeepSeek (`deepseek-chat`) / GLM (`glm-4-plus`) / 任意 OpenAI 兼容 API。本地模型自动 fallback：MacBERT → T5 → Kenlm。详见 [references/usage.md](references/usage.md#双纠错引擎详解)。

## 快速开始

```bash
# LLM 模式（推荐，需 API Key）
export LLM_API_KEY="sk-your-key"
python scripts/novel_proofreader.py <输入.txt> --model llm --llm-model-name deepseek-chat

# 本地模型模式（CPU 可用，首次自动下载模型）
pip install chardet pycorrector autocorrect-py --break-system-packages
python scripts/novel_proofreader.py <输入.txt> -o <输出.txt>

# 批量处理一个目录
python scripts/novel_proofreader.py --batch <目录> --output <输出目录>

# 只预览不修改
python scripts/novel_proofreader.py <输入.txt> --dry-run

# 增量校对（只处理变化的章节）
python scripts/novel_proofreader.py <输入.txt> --incremental
```

## 关键参数速查

最常用参数（完整列表见 [references/usage.md](references/usage.md#完整参数表)）：

| 参数 | 说明 |
|------|------|
| `-o / --output` | 输出路径（默认 `<输入名>_proofread.txt`） |
| `--model` | `llm` / `macbert`（默认）/ `t5` / `kenlm` |
| `--batch <目录>` | 批量处理目录下所有 .txt |
| `--incremental` | 按章节哈希增量校对 |
| `--resume` | 断点续传，跳过已完成分片 |
| `--diff` | 生成原文 vs 纠错后 HTML 对照报告 |
| `--dry-run` | 只检测不修改，输出问题清单 |
| `--chunk-size` | 分片大小（字符，默认 3000） |
| `--parallel` | 并行数（默认 3；本地模型自动降为 1） |
| `--llm-api-key` / `LLM_API_KEY` | LLM API Key（环境变量更安全） |
| `--ad-whitelist <文件>` | 广告白名单（含该词的行不删） |
| `--check-names` | 角色名一致性检查（编辑距离 1 的相似人名） |

## 完整性保护（核心承诺）

任何修改前必须执行步骤 0：原始文件备份到 `<work_dir>/backup/original.txt`，记录 SHA256。每步记录新哈希与字符数，变化超 10% 告警。最终输出与原始哈希对比生成 `integrity_report.txt`。失败分片回退原文，确保正文不丢失。机制详见 [references/content-protection.md](references/content-protection.md)。

## 依赖

- **LLM 模式**：零额外依赖，仅需 Python 标准库
- **本地模型模式**：`chardet>=5.0`、`pycorrector>=1.1.0`，可选 `autocorrect-py`（增强标点）、`pypinyin`（音似错误分类）、`tqdm`（进度条）

## 目录结构

```
novel-proofreader/
├── SKILL.md                       # 本文件（精简版）
├── scripts/novel_proofreader.py   # 核心校对脚本
├── references/
│   ├── usage.md                   # 完整步骤详解 + 参数表 + 注意事项
│   ├── ad-patterns.md             # 广告过滤规则
│   └── content-protection.md      # 内容保护机制
└── tests/                         # 单元测试（python -m unittest discover tests/ -v）
```

## 扩展点

- 自定义广告规则：`--ad-patterns-file <文件>`（每行 `正则\t描述`）
- 自定义混淆集（专有名词白名单）：`--custom-confusion <文件>`（每行 `错误词 正确词`）
- 自定义替换规则（校对后执行）：`--replace-rules <文件>`（每行 `正则\t替换为`）
- YAML 配置文件：`--config <文件>`（CLI 参数覆盖配置）
