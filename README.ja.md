# 小説校正ツール (Novel Proofreader)

中国語小説テキストの全工程クリーニング・校正ツール — 文字化け修復、広告除去、誤字訂正、句読点正規化、レイアウト整形。

[makoMakoGo/novel-proofer](https://github.com/makoMakoGo/novel-proofer) のチャンク分割アーキテクチャを基盤とし、[shibing624/pycorrector](https://github.com/shibing624/pycorrector) の中国語誤り訂正エンジンを深く統合。大規模言語モデル API にも対応。

## 主な機能

- **エンコーディング修復**: エンコーディング自動検出（UTF-8/GBK/GB18030）、文字化け修正、改行コード統一
- **広告除去**: 正規表現 + あいまい一致 + 連続短文ブロック検出、ホワイトリストとカスタムルール対応
- **スマートチャンク分割**: 段落境界で文字を蓄積、段落内で分割しない、長大段落は自動分割
- **デュアルモード訂正**: LLM API（DeepSeek/GLM/OpenAI 互換）またはローカルモデル（pycorrector MacBERT/T5/Kenlm カスケード）
- **句読点訂正**: 省略記号/ダッシュの正規化、中国語文脈での句読点変換、HTMLタグ保護、括弧ペア検出
- **レイアウト整形**: CJK 文字間隔、全角/半角変換、余分な空行の圧縮
- **整合性保護**: ステップごとのバックアップ + ハッシュ検証 + 差分ログで本文消失を防止
- **章別増分校正**: 章ごとに変更を検出し、修正された章のみ校正
- **チェックポイント再開**: クラッシュ後に中断したチャンクから続行
- **バッチ処理**: ディレクトリ内の全 txt ファイルを一括処理
- **品質スコア**: 5次元加重スコア（誤字/句読点/書式/完全性/事後チェック）
- **キャラクター名の一貫性チェック**: 編集距離1の類似人名バリアントを全文から検出
- **差分レポート**: HTML 形式の原文 vs 訂正後の差分レポート

## クイックスタート

### 依存関係

LLM モード: **追加依存なし**、Python 標準ライブラリのみ。

ローカルモデルモード:

```
chardet>=5.0
pycorrector>=1.1.0
autocorrect-py>=2.0（オプション、句読点訂正の強化）
tqdm（オプション、プログレスバー）
```

### 基本的な使い方

```bash
# LLM モード（推奨、最高の訂正品質）
python scripts/novel_proofreader.py 小説.txt -o 小説_校正済.txt --model llm --llm-api-key sk-xxx

# ローカルモデルモード
python scripts/novel_proofreader.py 小説.txt -o 小説_校正済.txt --model macbert

# 検出のみ（修正なし）
python scripts/novel_proofreader.py 小説.txt --dry-run

# 差分レポート生成
python scripts/novel_proofreader.py 小説.txt --diff
```

### 高度な使い方

```bash
# 章別増分校正（変更された章のみ）
python scripts/novel_proofreader.py 小説.txt --incremental

# バッチ処理
python scripts/novel_proofreader.py --batch ./novels/ -o ./proofread/

# チェックポイント再開
python scripts/novel_proofreader.py 小説.txt --resume

# カスタム広告ルール
python scripts/novel_proofreader.py 小説.txt --ad-patterns-file my_patterns.txt

# キャラクター名の一貫性チェック
python scripts/novel_proofreader.py 小説.txt --check-names

# ログをファイルに出力
python scripts/novel_proofreader.py 小説.txt --log-level DEBUG --log-file proofread.log
```

## パラメータ一覧

| パラメータ | 説明 |
|------|------|
| `input` | 入力ファイルパス |
| `-o, --output` | 出力ファイルパス（デフォルト: `<input>_proofread.txt`） |
| `--model` | 訂正モデル: `macbert`（デフォルト/CPU）、`t5`、`kenlm`（軽量/CPU）、`qwen2.5`/`qwen3`/`gpt`（ローカル読み込みは未実装、自動的に MacBERT にフォールバック）、`llm`（大規模言語モデル API、高精度推奨） |
| `--llm-api-key` | LLM API キー |
| `--llm-api-base` | LLM API ベース URL（デフォルト: DeepSeek） |
| `--llm-model` | LLM モデル名（デフォルト: `deepseek-chat`） |
| `--llm-temperature` | LLM 温度パラメータ（デフォルト: 0.1） |
| `--chunk-size` | チャンクサイズ（文字数、デフォルト: 3000） |
| `--max-workers` | 並列ワーカー数（デフォルト: 3） |
| `--work-dir` | 作業ディレクトリ（デフォルト: `<output>.work`） |
| `--skip-spellcheck` | 誤字訂正をスキップ |
| `--skip-punctuation` | 句読点訂正をスキップ |
| `--skip-format` | レイアウト整形をスキップ |
| `--skip-ad-remove` | 広告除去をスキップ |
| `--skip-backup` | バックアップと整合性検証をスキップ |
| `--custom-confusion` | カスタム混同語ファイル |
| `--dry-run` | 検出のみ、エラー一覧を出力 |
| `--diff` | HTML 差分レポートを生成 |
| `--incremental` | 章別増分校正 |
| `--resume` | チェックポイント再開 |
| `--batch` | ディレクトリをバッチ処理 |
| `--ad-whitelist` | 広告ホワイトリストファイル |
| `--ad-patterns-file` | カスタム広告パターンファイル |
| `--name-table` | キャラクター名保護テーブル |
| `--check-names` | キャラクター名の一貫性チェック |
| `--replace-rules` | カスタム置換ルールファイル |
| `--log-level` | ログレベル（DEBUG/INFO/WARNING/ERROR） |
| `--log-file` | ログ出力ファイル |
| `--config` | YAML 設定ファイル |
| `--keep-blank-lines` | 大量の空行ブロックを保持：連続する 4 行以上の改行を 2 行に折りたたまない（デフォルトは折りたたむ） |
| `--keep-separators` | 装飾的な区切り線（——、===、*** など）を保持；デフォルトでは広告区切りとして削除される |
| `--no-residual-check` | 品質スコアの残留誤字二次検出を無効化（デフォルト有効；大きなファイルの高速化に無効化可） |

## 処理パイプライン

```
入力 → エンコーディング検出 → 広告除去 → スマートチャンク分割 → 並列校正
    (誤字 + 句読点 + 整形) → マージ → 整合性チェック → 出力
```

## テスト実行

```bash
python -m unittest discover tests/ -v
```

## ライセンス

MIT