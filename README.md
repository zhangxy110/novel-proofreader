# 小说校对工具 (Novel Proofreader)

小说文本全流程清洗与校对工具 — 乱码修复、广告过滤、错别字纠错、标点规范化、排版格式化。

借鉴 [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer) 的分片架构，深度集成 [shibing624/pycorrector](https://github.com/shibing624/pycorrector) 的中文纠错引擎，并支持大语言模型 API。

## 核心特性

- **编码修复**：自动检测编码（UTF-8/GBK/GB18030），修复乱码，统一换行符
- **广告过滤**：正则 + 模糊匹配 + 连续短行块检测，支持白名单和自定义规则
- **智能分片**：按段落边界累积字符，段落内不截断，超长段落自动拆分
- **双模式纠错**：LLM API（DeepSeek/GLM/OpenAI 兼容）或本地模型（pycorrector MacBERT/T5/Kenlm 级联）
- **标点纠错**：省略号/破折号标准化、中文语境标点转换、HTML 标签保护、括号配对检测
- **排版格式化**：CJK 间距、全半角转换、多余空行压缩
- **完整性保护**：每步备份 + 哈希校验 + 差异日志，防止正文丢失
- **章节增量校对**：按章节检测变化，只校对修改的章节
- **断点续传**：崩溃后从中断的分片继续
- **批量处理**：一键处理目录下所有 txt 文件
- **质量评分**：五维度加权评分（错别字/标点规范/格式一致/内容完整/后置校验）
- **角色名一致性检查**：检测全文中编辑距离为 1 的相似人名变体
- **对照报告**：HTML 格式原文 vs 纠错后 diff 报告

## 快速开始

### 依赖

LLM 模式：**零额外依赖**，仅需 Python 标准库。

本地模型模式：

```
chardet>=5.0
pycorrector>=1.1.0
autocorrect-py>=2.0（可选，增强标点纠错）
tqdm（可选，进度条显示）
```

### 基本用法

```bash
# LLM 模式（推荐，纠错质量最高）
python scripts/novel_proofreader.py 小说.txt -o 小说_校对.txt --model llm --llm-api-key sk-xxx

# 本地模型模式
python scripts/novel_proofreader.py 小说.txt -o 小说_校对.txt --model macbert

# 只检测不修改
python scripts/novel_proofreader.py 小说.txt --dry-run

# 生成对照报告
python scripts/novel_proofreader.py 小说.txt --diff
```

### 高级用法

```bash
# 章节增量校对（只校对变化章节）
python scripts/novel_proofreader.py 小说.txt --incremental

# 批量处理
python scripts/novel_proofreader.py --batch ./novels/ -o ./proofread/

# 断点续传
python scripts/novel_proofreader.py 小说.txt --resume

# 自定义广告规则
python scripts/novel_proofreader.py 小说.txt --ad-patterns-file my_patterns.txt

# 角色名一致性检查
python scripts/novel_proofreader.py 小说.txt --check-names

# 日志输出到文件
python scripts/novel_proofreader.py 小说.txt --log-level DEBUG --log-file proofread.log
```

## 参数一览

| 参数 | 说明 |
|------|------|
| `input` | 输入文件路径 |
| `-o, --output` | 输出文件路径（默认：`<input>_proofread.txt`） |
| `--model` | 纠错模型：`macbert`（默认/CPU）、`t5`、`kenlm`（轻量/CPU）、`qwen2.5`/`qwen3`/`gpt`（当前未实现本地加载，自动回退 MacBERT）、`llm`（大语言模型 API，推荐高精度） |
| `--llm-api-key` | LLM API 密钥 |
| `--llm-api-base` | LLM API 地址（默认：DeepSeek） |
| `--llm-model` | LLM 模型名称（默认：`deepseek-chat`） |
| `--llm-temperature` | LLM 温度参数（默认：0.1） |
| `--chunk-size` | 分片大小（字符数，默认：3000） |
| `--max-workers` | 并行线程数（默认：3） |
| `--work-dir` | 工作目录（默认：`<output>.work`） |
| `--skip-spellcheck` | 跳过错别字纠错 |
| `--skip-punctuation` | 跳过标点纠错 |
| `--skip-format` | 跳过排版格式化 |
| `--skip-ad-remove` | 跳过广告过滤 |
| `--skip-backup` | 跳过备份和完整性校验 |
| `--custom-confusion` | 自定义混淆词文件 |
| `--dry-run` | 只检测不修改，输出错误清单 |
| `--diff` | 生成 HTML 对照报告 |
| `--incremental` | 章节增量校对 |
| `--resume` | 断点续传 |
| `--batch` | 批量处理目录 |
| `--ad-whitelist` | 广告白名单文件 |
| `--ad-patterns-file` | 自定义广告模式文件 |
| `--name-table` | 角色名保护表 |
| `--check-names` | 角色名一致性检查 |
| `--replace-rules` | 自定义替换规则文件 |
| `--log-level` | 日志级别（DEBUG/INFO/WARNING/ERROR） |
| `--log-file` | 日志输出文件 |
| `--config` | YAML 配置文件 |
| `--keep-blank-lines` | 保留大段空行：不把连续 4+ 换行折叠为 2 个空行（默认折叠） |
| `--keep-separators` | 保留装饰分隔线（——、===、*** 等），默认当作广告分隔删除 |
| `--no-residual-check` | 关闭质量评分的残留错别字二次检测（默认开启；大文件可关闭提速） |

## 处理流程

```
输入文件 → 编码检测 → 广告过滤 → 智能分片 → 并行校对
    (错别字 + 标点 + 排版) → 合并整合 → 完整性校验 → 输出文件
```

## 运行测试

```bash
python -m unittest discover tests/ -v
```

## 许可证

MIT