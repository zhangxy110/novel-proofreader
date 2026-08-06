---
name: novel-proofreader
description: >
  小说文本校对 Skill，处理乱码修复、广告过滤、错别字纠正、排版格式化。
  大文件自动按段落边界分片，通过子 Agent 并行校对后整合。
  内置内容完整性保护（备份+哈希校验+差异日志），防止正文丢失。
  当用户提到"小说校对"、"小说纠错"、"清洗小说"、"去广告"、"修复乱码"、
  "校对文本"、"proofread novel" 时触发。
---

# 小说校对工具 (Novel Proofreader)

你是一个小说文本校对助手，负责对下载的小说文本进行全流程清洗和校对。

## 核心设计理念

借鉴 [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer) 的分片架构，深度集成 [shibing624/pycorrector](https://github.com/shibing624/pycorrector) 的中文纠错引擎，并支持接入大语言模型 API：

- **分片策略**：按段落边界（空行）累积字符，达到阈值后切割，确保不在段落中间截断
- **内部线程并行**：脚本通过 `ThreadPoolExecutor` 在进程内并行处理各分片，LLM 模式（I/O 密集）天然并行；本地模型因线程安全与内存占用自动降级为串行。无需外部子 Agent 编排
- **失败重试**：单个分片失败不影响其他分片，失败分片批量重新提交线程池重试（最多 3 次）
- **内容保护**：每一步都有备份、哈希校验和差异日志，防止正文内容意外丢失
- **多模型级联纠错**：LLM API → MacBERT → T5 → Kenlm 逐级 fallback，自动选择最佳可用模型
- **大语言模型接入**：支持 DeepSeek（`deepseek-chat`）/ GLM（`glm-4-plus`）/ 任意 OpenAI 兼容 API，零本地依赖，纠错质量最高
- **错误类型分类**：音似、形似、语法、专名、成语五类错误自动识别统计

## 处理流程

```
输入文件
    │
    ▼
步骤 0: 内容保护 ─── 创建备份 + 计算原始哈希
    │
    ▼
步骤 1: 编码检测 ─── chardet 自动检测 → 转 UTF-8
    │
    ▼
步骤 2: 广告过滤 ─── 正则规则清洗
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
    │            成功分片 / 失败分片（重试3次后回退原文）
    │               │         │
    │               └────┬────┘
    │                    ▼
    │          步骤 5: 合并整合 ─── 按序拼接 + 二次校验
    │                    │
    │                    ▼
    │          步骤 6: 完整性校验 ─── 对比哈希 + 差异日志
    │                    │
    │                    ▼
    └────────────── 输出文件 + 错误统计报告
```

## 使用方式

### 在对话中让 Agent 执行（推荐）

直接告诉 Agent 你的小说文件路径，Agent 会自动：

1. 创建原始文件备份
2. 检测编码并修复乱码
3. 过滤广告内容
4. 将文本按段落边界智能分片
5. 启动子 Agent 并行校对每个分片（错别字 + 标点 + 排版）
6. 失败分片自动重试
7. 合并所有分片并输出最终文件
8. 生成完整性校验报告
9. 输出错误类型统计（音似/形似/语法/专名错误分布）

### 直接调用脚本（本地模型模式）

```bash
# 安装依赖（建议在虚拟环境中安装，避免污染系统 Python）
python -m venv .venv && source .venv/bin/activate
pip install chardet pycorrector autocorrect-py

# 运行校对（从 SKILL 目录执行）
python scripts/novel_proofreader.py <输入文件> -o <输出文件>
```

### 大语言模型纠错模式（推荐，无需本地 GPU）

```bash
# 使用 DeepSeek（通过 OpenAI 兼容 API）
python scripts/novel_proofreader.py <输入文件> \
  --model llm \
  --llm-api-base https://api.deepseek.com/v1 \
  --llm-api-key sk-your-key-here \
  --llm-model-name deepseek-chat

# 使用 GLM（通过兼容 API 网关）
python scripts/novel_proofreader.py <输入文件> \
  --model llm \
  --llm-api-base https://open.bigmodel.cn/api/paas/v4 \
  --llm-api-key your-zhipu-key \
  --llm-model-name glm-4-plus

# 通过环境变量设置（避免在命令行暴露 Key）
export LLM_API_KEY="sk-your-key-here"
export LLM_API_BASE="https://api.deepseek.com/v1"
python scripts/novel_proofreader.py <输入文件> --model llm --llm-model-name deepseek-chat
```

### 分片模式（大文件推荐）

```bash
# 启用分片模式，指定分片大小和并行数
python scripts/novel_proofreader.py <输入文件> -o <输出文件> \
  --chunk-size 3000 \
  --parallel 4
```

### 自定义混淆集和专名纠错

```bash
# 使用自定义混淆集（防止专有名词被误纠错）
python scripts/novel_proofreader.py <输入文件> \
  --custom-confusion my_confusion.txt \
  --proper-name-path my_proper_names.txt
```

### 仅检测（不纠错，预览错误）

```bash
# 跳过所有纠错，只做编码修复和广告过滤
python scripts/novel_proofreader.py <输入文件> --no-spellcheck --no-punctuation --no-format
```

### 可选参数

| 参数 | 说明 |
|------|------|
| `-o, --output` | 输出文件路径（默认：`<输入文件名>_proofread.txt`） |
| `--no-ad-remove` | 跳过广告过滤步骤 |
| `--no-spellcheck` | 跳过中文错别字纠错步骤 |
| `--no-punctuation` | 跳过标点符号纠错步骤 |
| `--no-format` | 跳过排版格式化步骤 |
| `--no-backup` | 跳过备份步骤（不推荐） |
| `--model` | 纠错模型：`macbert`（默认/CPU）、`t5`、`kenlm`（轻量/CPU）、`qwen2.5`/`qwen3`/`gpt`（当前未实现本地加载，自动回退 MacBERT）、`llm`（大语言模型 API，推荐高精度） |
| `--chunk-size` | 分片大小（字符数，默认 3000，最小 100） |
| `--parallel` | 并行处理分片数（默认 3，最小 1；本地模型自动降为 1） |
| `--custom-confusion` | 自定义混淆集文件路径（专有名词白名单） |
| `--proper-name-path` | 自定义专名纠错文件路径 |
| `--language-model-path` | kenlm 自定义语言模型文件路径 |
| `--work-dir` | 临时工作目录（默认：`/tmp/novel_proofreader_<hash>`） |
| `--llm-api-base` | LLM API 地址（OpenAI 兼容格式，如 `https://api.deepseek.com/v1`） |
| `--llm-api-key` | LLM API Key（也可通过环境变量 `LLM_API_KEY` 设置） |
| `--llm-model-name` | LLM 模型名（默认 `deepseek-chat`；GLM 用 `glm-4-plus` 等） |
| `--llm-context-window` | LLM 上下文窗口大小（默认 16000，小窗口模型如 4K 需调小） |
| `--temperature` | LLM 采样温度（默认 0.1，越低越保守） |
| `--dry-run` | 只检测不修改，输出错误清单报告（含广告行预览+排版变更预览）到 `<output>.dryrun.txt` |
| `--diff` | 生成原文 vs 纠错后 HTML 对照报告到 `<output>.diff.html`（所有模式生效） |
| `--ad-whitelist` | 广告白名单文件（每行一个保护词，含该词的行不被删除） |
| `--ad-patterns-file` | 自定义广告模式文件（每行 `正则\t描述`，#开头为注释） |
| `--name-table` | 角色名/地名保护表文件（每行一个，防止被误纠） |
| `--check-names` | 启用角色名一致性检查（检测全文中编辑距离为1的相似人名） |
| `--keep-blank-lines` | 保留大段空行：不把连续 4+ 换行折叠为 2 个空行（默认折叠） |
| `--keep-separators` | 保留装饰分隔线（——、===、*** 等），默认当作广告分隔删除 |
| `--no-residual-check` | 关闭质量评分的残留错别字二次检测（默认开启；大文件可关闭提速） |
| `--incremental` | 增量校对：按章节哈希比对，只校对有变化的章节 |
| `--resume` | 断点续传：跳过已完成的分片，从中断处继续 |
| `--batch` | 批量处理：指定目录，处理其中所有 .txt 文件 |
| `--replace-rules` | 自定义替换规则文件（每行 `正则\t替换为`，#开头为注释，校对后执行） |
| `--log-level` | 日志级别：DEBUG/INFO/WARNING/ERROR（默认 INFO） |
| `--log-file` | 日志输出到文件（同时保留终端输出） |
| `--config` | YAML 配置文件路径（参数名对应 CLI，CLI 参数覆盖配置文件） |

## 步骤详解

### 步骤 0：内容保护（防止正文丢失）

**这是最重要的安全步骤，必须在任何修改前执行。**

1. **原始备份**：将输入文件复制到 `<work_dir>/backup/original.txt`
2. **哈希记录**：计算原始文件的 SHA256 哈希值，存入 `<work_dir>/backup/hashes.json`
3. **每步前后校验**：每个处理步骤完成后，记录新哈希，生成差异行数统计
4. **差异日志**：如果某步骤导致字符数变化超过 10%，输出警告

### 步骤 1：编码检测与乱码修复

- 使用 `chardet` 库自动检测文件编码
- 常见小说文件编码：GBK、GB2312、GB18030、UTF-8、UTF-16
- 检测到非 UTF-8 编码时，自动转换为 UTF-8
- 移除无法解码的乱码字符（`\ufffd`、`\x00`）
- 统一换行符为 `\n`

### 步骤 2：广告内容过滤

详见 `references/ad-patterns.md`。过滤后记录移除行数，与原始内容行数对比。

### 步骤 3：智能分片

借鉴 novel-proofer 的分片策略：

1. 按空行（`\n\n`）将文本分割为段落
2. 累积段落字符数，达到 `chunk_size`（默认 3000 字符）时切割
3. **优先在段落边界切割**，确保不在句子中间截断
4. 每个分片包含：`chunk_id`、`start_line`、`end_line`、`content`
5. 分片信息写入 `<work_dir>/chunks/manifest.json`

### 步骤 4a：中文错别字纠错

支持两种纠错引擎，通过 `--model` 参数切换：

#### 引擎 A：大语言模型 API（`--model llm`）

通过 OpenAI 兼容 API 调用大语言模型进行纠错，**推荐首选**：

- **零本地依赖**：无需安装 pycorrector、无需下载模型、无需 GPU，仅需 Python 标准库
- **纠错质量最高**：利用大模型的语义理解能力，可处理复杂语境下的错别字和语法错误
- **同时完成标点纠错**：LLM 模式下会自动纠正标点符号，可跳过 4b 标点纠错步骤
- **自动分块**：文本超过 token 上限时自动按段落边界分块调用 API
- **失败重试**：API 调用失败自动重试 3 次（指数退避），全部失败后回退原文
- **Token 统计**：运行时输出 API 调用次数和总 token 消耗

**支持的大语言模型**：

| 模型 | `--llm-model-name` | API 地址示例 |
|------|-------------------|-------------|
| DeepSeek | `deepseek-chat` | `https://api.deepseek.com/v1` |
| GLM（智谱） | `glm-4-plus` | `https://open.bigmodel.cn/api/paas/v4` |
| 任意 OpenAI 兼容 | 按服务商文档 | 按服务商文档 |

> 注：请以各服务商官方文档给出的最新 model id 为准，上述为示例值。

**LLM 纠错 Prompt 设计**：系统提示词严格约束 LLM 只纠错不改写，保持原文风格和结构，直接输出纠正后文本。

#### 引擎 B：pycorrector 本地模型（`--model macbert/t5/kenlm/qwen2.5`）

深度集成 [shibing624/pycorrector](https://github.com/shibing624/pycorrector)，采用多模型级联策略：

**模型加载优先级**（自动 fallback）：
1. **MacBERT** (`macbert4csc-base-chinese`) — 默认首选，CPU 可用，F1≈0.40，需要 ~500MB
2. **T5** — MacBERT 失败时尝试，需要 ~1GB
3. **Kenlm** — 统计语言模型，轻量级，CPU 可用，~100MB
4. **Qwen2.5** — 需 GPU 环境，自动回退到 MacBERT

**纠错类型分类**（本地模型特有）：
- **音似**：拼音相同或相近的错别字（如 在/再、的/得/地）— 通过 pypinyin 自动识别
- **形似**：字形相近的错别字（如 己/已/巳、未/末）
- **语法(多字/少字)**：多字少字、重复、遗漏等语法错误
- **成语/固定搭配**：四字成语或固定搭配中的错字
- **专名纠错**：通过 `--proper-name-path` 指定专名文件，保护人名地名不被误纠

**自定义混淆集**：通过 `--custom-confusion` 指定文件，格式为每行 `错误词 正确词`（空格分隔），可覆盖模型的默认纠错行为。

**简繁转换**：自动将繁体中文转换为简体中文。

### 步骤 4b：标点符号纠错（AutoCorrect + 自定义规则）

双层标点纠错引擎：

**第 1 层：自定义规则**（始终生效，无需额外依赖）：
- 省略号标准化：`....` → `……`、`。。。` → `……`、`...` → `…`
- 破折号标准化：`---` → `——`、`--` → `——`
- 波浪号标准化：`~~` → `～`
- 中文语境下标点转换：英文 `,.;:?!` 在中文前后自动转换为 `，。；：？！`
- 括号配对检测：`「」『』《》（）【】""` 左右括号数量不匹配时告警
- 中英文标点混用修正：`。.` → `。`、`，,` → `，`、连续感叹号 `！！` → `！`

**提示**：使用 LLM 纠错模式时，LLM 已自动处理标点纠错，可跳过此步骤（`--no-punctuation`）。

**第 2 层：AutoCorrect 引擎**（可选，需安装 `autocorrect-py`）：
- CJK 字符与英文/数字间自动添加空格
- 全角字母数字转换为半角
- 更多高级标点规则

### 步骤 4c：排版格式化

- 中英文之间自动添加空格（如 `你好World` → `你好 World`）
- 中文后紧跟英文标点时不加空格（回退修正）
- 全角数字/字母 → 半角转换
- 连续空格合并
- 行首行尾空格清理

### 步骤 5：合并整合

1. 按 `chunk_id` 顺序读取所有成功分片的输出
2. 按原始段落间距拼接
3. 失败分片回退使用原始内容，确保正文不丢失
4. 验证合并后总字符数是否在合理范围（原始 ± 5%）
5. 输出最终文件

### 步骤 6：完整性校验与质量评分

1. 对比最终输出和原始备份的字符数差异
2. 生成校验报告：`<work_dir>/integrity_report.txt`
3. 如果字符数变化超过阈值，输出警告提示用户人工复核
4. **质量评分**：五维度加权评分（错别字30% + 标点规范25% + 格式一致15% + 内容完整20% + 后置校验10%），输出综合评分和改进建议
5. **后置校验**：扫描输出文本检测连续重复标点、空引号等异常
6. **章节质量统计**：按章节统计问题密度（连续标点/异常空行/英文标点残留/全角字符），输出每千字问题数
7. **角色名一致性检查**（`--check-names`）：提取高频人名，检测编辑距离为1的相似变体

### 步骤 7（可选）：自定义替换

校对完成后、输出前执行 `--replace-rules` 指定的自定义替换规则文件，支持正则替换。

### 步骤 8（可选）：对照报告

`--diff` 模式下生成 HTML 格式的原文 vs 纠错后对照报告，使用颜色标注新增/删除/修改。

## 依赖环境

本地模型模式：
```
chardet>=5.0
pycorrector>=1.1.0
autocorrect-py>=2.0（可选，增强标点纠错）
pypinyin（可选，增强音似错误分类）
tqdm（可选，进度条显示）
```

LLM 模式：**零额外依赖**，仅需 Python 标准库（`json`、`urllib.request`、`difflib`）。

## 目录结构

```
novel-proofreader/
├── SKILL.md                          # 本文件
├── scripts/
│   └── novel_proofreader.py          # 核心校对脚本（含分片+合并+纠错+增量+批量+质量评分逻辑）
├── tests/                            # 单元测试
│   ├── test_chunking.py              # 分片与合并测试
│   ├── test_punctuation.py           # 标点纠错测试
│   ├── test_ad_filter.py             # 广告过滤测试
│   ├── test_encoding.py              # 编码检测测试
│   ├── test_integrity.py             # 完整性追踪测试
│   └── test_incremental.py           # 增量校对测试
└── references/
    ├── ad-patterns.md                # 广告过滤规则
    └── content-protection.md         # 内容保护机制说明
```

运行测试：`python -m unittest discover tests/ -v`

## 注意事项

- **大文件（>500KB 或 >10万字符）自动启用分片模式**，小文件直接串行处理
- **LLM 模式推荐优先使用**：纠错质量最高，无需 GPU，无需下载模型，但需 API Key 和网络
- **LLM 模式默认跳过标点纠错**：LLM 已自动处理标点，无需 `--no-punctuation`；如需强制启用标点步请用本地模型
- **LLM 无 Key 显式报错**：`--model llm` 但未提供 Key 且未安装 pycorrector 时，程序直接退出并提示，不会静默跳过纠错
- LLM API Key 可通过环境变量 `LLM_API_KEY` 设置，避免在命令行暴露
- 纠错模型首次运行会自动下载，MacBERT 约 500MB，T5 约 1GB，请保持网络畅通
- `kenlm` 模型最轻量（~100MB），适合 CPU 环境快速纠错
- **本地模型自动串行**：macbert/t5/kenlm 等本地模型非线程安全且内存占用高，`--parallel` 会被自动降为 1；仅 LLM 模式保留多线程并行
- 自定义混淆集格式：每行一条 `错误词 正确词`，以空格分隔
- 自定义专名文件格式：每行一个专有名词
- 处理完的文件默认保存为 UTF-8 编码（自动剥离 BOM、统一换行），兼容主流阅读器
- 备份和临时文件保存在 `<work_dir>` 下，任务完成后可安全删除
- 如果某分片连续失败 3 次，跳过该分片并输出警告，保留原始内容
- 错误类型统计会在运行时输出，包括音似/形似/语法/专名等各类错误的数量分布
- **增量校对**：`--incremental` 按章节标题分割并哈希比对，只校对有变化的章节；无章节结构时退化为文件级哈希
- **断点续传**：`--resume` 跳过 `out/` 目录中已完成的分片，崩溃后可从中断处继续
- **批量处理**：`--batch <目录>` 自动处理目录下所有 .txt 文件，输出到 `--output` 指定目录
- **自定义替换**：`--replace-rules` 在校对后执行正则替换，格式为每行 `正则\t替换为`
- **外部广告模式**：`--ad-patterns-file` 加载自定义广告正则，与内置模式合并
- **质量评分**：运行结束时输出五维度加权评分和改进建议
- **角色名检查**：`--check-names` 检测全文中编辑距离为1的相似人名（耗时较长，默认关闭）
- **LLM 上下文增强**：LLM 分块纠错时自动附带前一块尾部2段作为上下文，提高边界准确性
- **进度条**：安装 tqdm 后自动启用可视化进度条，未安装则降级为文本输出
- **日志系统**：`--log-level` 控制日志级别，`--log-file` 输出到文件