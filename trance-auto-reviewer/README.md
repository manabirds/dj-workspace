# trance-auto-reviewer

FL Studio（Windows環境）での Classic & Uplifting TRANCE（BPM 136〜140）制作に向けた、音響解析・FLP構造解析・Gemini API 自動添削パイプラインです。

## ディレクトリ構成

- `classic_trance_production_guide.md`: 制作・ミキシング基準（System Instruction）
- `reviewer.py`: 差分検知・音響解析（時間帯別ダイナミクス推移・複数ステム比較対応）・FLP解析・Gemini API添削・Git自動コミット
- `run_reviewer.ps1`: Windows タスクスケジューラー／手動実行用ラッパー
- `requirements.txt`: Python 依存パッケージ
- `workspace/`: 解析対象の `.wav` / `.flp` 配置先（複数ステム比較時は `workspace/stems/<track_name>/*.wav`）
- `reports/`: 自動生成される添削レポート（`.md`）出力先
- `designs/`: 新規トラック制作設計書（コード進行・メロディ・オートメーション）

## セットアップ

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

環境変数 `GEMINI_API_KEY` を設定してください：

```powershell
$env:GEMINI_API_KEY = "YOUR_API_KEY"
```

## 使い方

- **通常実行（未処理WAV・ステムを添削）**:
  ```powershell
  .\.venv\Scripts\python.exe reviewer.py
  ```
- **ローカル解析のみ（APIキー不要・JSON出力テスト）**:
  ```powershell
  .\.venv\Scripts\python.exe reviewer.py --analyze-only
  ```
- **特定ファイル／特定ステムフォルダを指定**:
  ```powershell
  .\.venv\Scripts\python.exe reviewer.py --file workspace\my_track.wav
  .\.venv\Scripts\python.exe reviewer.py --stems workspace\stems\my_track
  ```
- **Git 自動コミット連携（`reports/*.md` のみ安全にコミット）**:
  ```powershell
  .\.venv\Scripts\python.exe reviewer.py --git-commit
  ```

## Windows タスクスケジューラー登録例

`run_reviewer.ps1` を指定して定期実行（例：15分おき）できます。
- プログラム/スクリプト: `powershell.exe`
- 引数: `-NoProfile -ExecutionPolicy Bypass -File "c:\workspace\bird\02_artist\dj-workspace\trance-auto-reviewer\run_reviewer.ps1" -GitCommit`
