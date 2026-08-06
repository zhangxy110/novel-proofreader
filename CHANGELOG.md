# Changelog

## [Unreleased] — 2026-08-06

### 功能性 Bug 修复

#### 质量评分
- **错别字(30%)维度失效**：`generate_quality_score` 误读不存在的 `tracker.steps`（实际属性为 `tracker.hashes`），且 `record_step` 从未持久化纠错器统计 → `spell_errors` 永远为 0。已修复为从 `tracker.hashes` 读取真实 `total_errors`。
- **错别字维度语义反转**：原来用"纠正了多少处"扣分（纠得越多分越低），已改为用 **残留错误数**（`residual_errors`）衡量——对最终文本再跑一次 `detect_only` 检测，纠错成功的分片残留≈0→高分，失败回退原文的分片残留>0→低分。纠正数量仅作信息打印，不影响得分。
- **内容完整(20%)维度惩罚去广告**：`original_text` 取在广告过滤之前 → 去广告导致字符下降被误判为"内容丢失"。已新增 `baseline_text` 参数，`proofread` 在广告过滤后记录 `post_ad_text` 作为完整性基准。

#### 广告过滤
- **纯数字行/纯符号行对每行精确误删**：页码 `1`、年份 `2023`、分隔线 `————` 等合法短行会被单行删除。已将精确匹配切换为 `ad_patterns`（不含这两种通用格式模式）；它们仍参与块检测但不触发单行删除。
- **模糊重复行过度删除**：任何重复≥5次且≤30字的短行都被删，不要求匹配广告正则 → 可能误删「（本章完）」「你好世界」等合法重复行。已增加条件：**必须同时命中广告正则**才删除。
- **装饰分隔线可关**：新增 `--keep-separators` 开关，关闭后 `====`、`----`、`***` 等分隔线不再被当作广告删除（默认仍删除，保持原行为）。

#### 编码与排版
- **换行折叠可关**：`fix_encoding` 默认将 4+ 连续换行压缩为 2 个空行，可能与作者意图冲突。新增 `--keep-blank-lines` 开关保留大段留白（默认仍折叠）。

#### 增量校对
- **增量检查哈希不一致**（`--keep-blank-lines` 时）：`check_incremental()` 固定折叠换行计算哈希，但主流程可能不折叠 → 哈希永远不匹配。已在 `check_incremental` 增加 `collapse_newlines` 参数并保持与主流程一致。
- **增量模式统计被覆盖**：`proofread` 增量路径用 `dict.update()` 累加各章节的 `total_errors`，但各章独立 corrector → 只剩最后一章。已改为逐键累加。

### 准确性修复
- **`--model qwen2.5/qwen3/gpt` 静默回退误导**：`_try_load_gpt` 现在明确打印"请求的本地模型未实现，已回退到 MacBERT"，不再仅提示"需 GPU 环境"。SKILL.md 同步修正。

### 安全与健壮性
- **模型缓存并发安全**：`ChineseTextCorrector._MODEL_CACHE` 写入新增 `threading.Lock` 保护，避免 `proofread_chunk` 被外部并行调用时的竞态。
- **`work_dir` 安全校验**：指向系统根目录 `/` 或家目录时拒绝并退出；自定义 `work_dir` 时打印明确提示。
- **安装依赖说明**：移除所有 `pip install ... --break-system-packages` 建议，改为 venv 方式安装。SKILL.md 与脚本帮助文本同步更新。
- **批量模式 `work_dir` 隔离**：`--batch` 模式下显式 `--work-dir` 时，每个文件现在派生独立子目录（`<work_dir>/<文件stem>`），避免 `backup/`、`integrity_report.txt`、`chapter_hashes.json` 互相覆盖。`work_dir=None` 时原本就按输入文件 md5 自动派生，无需额外处理。

### 性能优化
- **分片模式复用纠错器**：`process_chunks_parallel` 现在预构建一个 `ChineseTextCorrector`/`PunctuationCorrector`/`TextFormatter` 实例并在各分片间共享，避免每个分片重复创建、重复 `import`、重复打印加载提示。`proofread_chunk` 新增可选参数以保持向后兼容（传 `None` 时仍自建）。

### 新增测试
- `tests/test_ad_safety.py` — 广告安全性（孤立页码/年份保留；`--keep-separators` 生效；广告块仍删除）
- `tests/test_quality.py` — 质量评分（完整性基准不惩罚去广告；残留错误驱动错别字维度；纠正数量不扣分）
- `tests/test_pipeline.py` — 主流程端到端（广告删除、完整性报告、work_dir 拒绝、`--keep-blank-lines` 开关）

### 新增 CLI 参数
- `--keep-blank-lines` — 保留大段空行
- `--keep-separators` — 保留装饰分隔线
- `--no-residual-check` — 关闭残留错别字二次检测（大文件可提速）
