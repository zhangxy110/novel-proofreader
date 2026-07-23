# 内容保护机制说明

本文档说明小说校对 Skill 中防止正文内容丢失的保护机制。

## 设计原则

借鉴 [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer) 的输入缓存（input cache）设计理念：

> 输入缓存是 durable truth — 如果输入缓存缺失，恢复能力应该明确失败，而不是偷偷退回猜测。

## 保护层级

### 第一层：原始备份

- 在任何修改操作前，将原始文件完整复制到 `<work_dir>/backup/original.txt`
- 备份文件是 **只读保护** 的，不会被任何后续步骤修改
- 任务完成后，用户可自行决定是否删除备份

### 第二层：哈希链追踪

每个处理步骤完成后，记录：

| 字段 | 说明 |
|------|------|
| `sha256` | 当前步骤输出文件的 SHA256 哈希值 |
| `char_count` | 字符总数 |
| `path` | 中间文件路径 |

所有哈希记录保存在 `<work_dir>/backup/hashes.json`：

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
    "char_count": 49800
  },
  "ads_removed": {
    "path": "/tmp/.../backup/ads_removed.txt",
    "sha256": "ghi789...",
    "char_count": 47000
  }
}
```

### 第三层：异常检测

每个步骤完成后，自动对比前一步的字符数：

- 变化 < 5%：正常范围，静默通过
- 变化 5%~10%：打印警告信息
- 变化 > 10%：**打印高亮警告**，强烈建议人工复核

### 第四层：分片回退

在分片并行校对模式中：

- 每个分片独立处理，互不影响
- 分片失败时自动重试最多 3 次
- 3 次重试仍失败的分片，**回退到原始内容**，不会丢失
- 合并时保留所有分片（含回退分片），确保完整性

### 第五层：完整性校验报告

任务完成后，自动生成 `<work_dir>/integrity_report.txt`，包含：

- 各步骤哈希记录
- 原始 vs 最终字符数对比
- 差异率分析
- 所有警告信息汇总

## 工作目录结构

```
<work_dir>/
├── backup/
│   ├── original.txt          # 原始文件备份
│   ├── encoding_fixed.txt    # 编码修复后
│   ├── ads_removed.txt       # 广告过滤后
│   ├── spellchecked.txt      # 纠错后（串行模式）
│   ├── formatted.txt         # 排版后（串行模式）
│   ├── final.txt             # 最终输出
│   └── hashes.json           # 哈希链记录
├── chunks/
│   ├── manifest.json         # 分片清单
│   ├── in/                   # 分片输入
│   │   ├── 0000.txt
│   │   └── 0001.txt
│   ├── out/                  # 分片输出（校对后）
│   │   └── 0000.txt
│   └── error/                # 失败分片
│       └── 0001.txt
└── integrity_report.txt      # 完整性校验报告
```

## 安全删除

任务完成并确认输出无误后，可以安全删除整个工作目录：

```bash
rm -rf <work_dir>
```

删除工作目录不会影响最终输出文件（已保存在 `--output` 指定的路径）。

## 跳过保护

如果确实不需要保护（例如测试环境），使用 `--no-backup` 参数：

```bash
python scripts/novel_proofreader.py 小说.txt --no-backup
```

**不推荐在生产环境中跳过保护。**