# Novel Proofreader

A full-pipeline Chinese novel text cleaning and proofreading tool — encoding repair, ad filtering, typo correction, punctuation normalization, and layout formatting.

Built on the chunking architecture of [makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer), deeply integrated with [shibing624/pycorrector](https://github.com/shibing624/pycorrector)'s Chinese error correction engine, with support for large language model APIs.

## Key Features

- **Encoding Repair**: Auto-detect encoding (UTF-8/GBK/GB18030), fix mojibake, normalize line endings
- **Ad Filtering**: Regex + fuzzy matching + consecutive short-line block detection, with whitelist and custom rules
- **Smart Chunking**: Accumulates characters by paragraph boundaries; never splits within a paragraph; auto-splits oversized paragraphs
- **Dual-Mode Correction**: LLM API (DeepSeek/GLM/OpenAI compatible) or local model (pycorrector MacBERT/T5/Kenlm cascade)
- **Punctuation Correction**: Ellipsis/em-dash normalization, Chinese-context punctuation conversion, HTML tag protection, bracket pairing detection
- **Layout Formatting**: CJK spacing, fullwidth/halfwidth conversion, excess blank line compression
- **Integrity Protection**: Per-step backup + hash verification + diff logging to prevent content loss
- **Chapter Incremental Proofreading**: Detect changes by chapter and only proofread modified chapters
- **Resume from Checkpoint**: Continue from the interrupted chunk after a crash
- **Batch Processing**: Process all txt files in a directory in one command
- **Quality Scoring**: Five-dimension weighted scoring (typos, punctuation, formatting, completeness, post-check)
- **Character Name Consistency Check**: Detect similar name variants with edit distance of 1 across the entire text
- **Diff Report**: HTML side-by-side original vs. corrected diff report

## Quick Start

### Dependencies

LLM mode: **zero extra dependencies**, standard library only.

Local model mode:

```
chardet>=5.0
pycorrector>=1.1.0
autocorrect-py>=2.0 (optional, enhanced punctuation correction)
tqdm (optional, progress bar)
```

### Basic Usage

```bash
# LLM mode (recommended, highest correction quality)
python scripts/novel_proofreader.py novel.txt -o novel_proofread.txt --model llm --llm-api-key sk-xxx

# Local model mode
python scripts/novel_proofreader.py novel.txt -o novel_proofread.txt --model macbert

# Detect only, no modifications
python scripts/novel_proofreader.py novel.txt --dry-run

# Generate diff report
python scripts/novel_proofreader.py novel.txt --diff
```

### Advanced Usage

```bash
# Chapter incremental proofreading (only changed chapters)
python scripts/novel_proofreader.py novel.txt --incremental

# Batch processing
python scripts/novel_proofreader.py --batch ./novels/ -o ./proofread/

# Resume from checkpoint
python scripts/novel_proofreader.py novel.txt --resume

# Custom ad rules
python scripts/novel_proofreader.py novel.txt --ad-patterns-file my_patterns.txt

# Character name consistency check
python scripts/novel_proofreader.py novel.txt --check-names

# Log output to file
python scripts/novel_proofreader.py novel.txt --log-level DEBUG --log-file proofread.log
```

## Parameter Reference

| Parameter | Description |
|------|------|
| `input` | Input file path |
| `-o, --output` | Output file path (default: `<input>_proofread.txt`) |
| `--model` | Correction model: `macbert` (default/CPU), `t5`, `kenlm` (lightweight/CPU), `qwen2.5`/`qwen3`/`gpt` (local loading not yet implemented, auto-fallback to MacBERT), `llm` (LLM API, recommended for high accuracy) |
| `--llm-api-key` | LLM API key |
| `--llm-api-base` | LLM API base URL (default: DeepSeek) |
| `--llm-model` | LLM model name (default: `deepseek-chat`) |
| `--llm-temperature` | LLM temperature (default: 0.1) |
| `--chunk-size` | Chunk size in characters (default: 3000) |
| `--max-workers` | Parallel worker count (default: 3) |
| `--work-dir` | Working directory (default: `<output>.work`) |
| `--skip-spellcheck` | Skip typo correction |
| `--skip-punctuation` | Skip punctuation correction |
| `--skip-format` | Skip layout formatting |
| `--skip-ad-remove` | Skip ad filtering |
| `--skip-backup` | Skip backup and integrity checks |
| `--custom-confusion` | Custom confusion word file |
| `--dry-run` | Detect only, output error list |
| `--diff` | Generate HTML diff report |
| `--incremental` | Chapter incremental proofreading |
| `--resume` | Resume from checkpoint |
| `--batch` | Batch process a directory |
| `--ad-whitelist` | Ad whitelist file |
| `--ad-patterns-file` | Custom ad pattern file |
| `--name-table` | Character name protection table |
| `--check-names` | Character name consistency check |
| `--replace-rules` | Custom replace rules file |
| `--log-level` | Log level (DEBUG/INFO/WARNING/ERROR) |
| `--log-file` | Log output file |
| `--config` | YAML config file |
| `--keep-blank-lines` | Preserve large blank-line blocks: do not collapse 4+ consecutive newlines into 2 (collapsing is the default) |
| `--keep-separators` | Keep decorative separator lines (——, ===, *** etc.); by default they are removed as ad separators |
| `--no-residual-check` | Disable the quality score's residual-typo second-pass detection (enabled by default; disable for large files to speed up) |

## Pipeline

```
Input → Encoding Detection → Ad Filtering → Smart Chunking → Parallel Proofreading
    (typos + punctuation + formatting) → Merge → Integrity Check → Output
```

## Running Tests

```bash
python -m unittest discover tests/ -v
```

## License

MIT