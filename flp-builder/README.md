# flp-builder

GAS + Gemini API (AI Studio) + Git + ローカル Python で FL Studio 用の楽曲設計（JSON / MIDI）と `.flp` 構築を行うパイプライン基盤です。

## ディレクトリ構成

- `schemas/project_schema.json` — Gemini Structured Outputs 用の楽曲設計 JSON スキーマ
- `prompts/system_prompt.md` — Gemini 用のシステムプロンプト
- `gas/Code.gs` — Google Apps Script（Gemini API 呼び出し → GitHub へ JSON を自動コミット）
- `scripts/scan_assets.py` — ローカルのサンプルフォルダ・VST フォルダをスキャンし、`manifests/` にテキスト一覧を出力
- `scripts/build_midi.py` — 楽曲設計 JSON から標準 MIDI ファイル（`.mid`）を生成
- `projects/` — Gemini が生成した楽曲設計 JSON の保存先

## PC に戻った後のセットアップ手順

1. **ローカル素材・プラグインのマニフェスト生成**
   ```powershell
   python flp-builder/scripts/scan_assets.py --samples-dir "D:\Samples"
   ```
   ※ `flp-builder/manifests/` に `samples_manifest.json` / `plugins_manifest.json` が出力されます（波形や DLL 本体は対象外）。

2. **サンプル JSON から MIDI 生成テスト**
   ```powershell
   python flp-builder/scripts/build_midi.py flp-builder/projects/example_track.json
   ```
   ※ `dist/example_track.mid`（`.gitignore` 対象）が出力されます。

3. **GAS の設定**
   - Google Apps Script プロジェクトに `gas/Code.gs` を貼り付け、Script Properties に `GEMINI_API_KEY`, `GITHUB_TOKEN`, `GITHUB_OWNER`, `GITHUB_REPO` を設定します。

4. **次のステップ（FL Studio 再インストール後）**
   - FL Studio 上で標準シンセ（`Sytrus`, `3x Osc`, `FLEX`, `FPC`）や所持 VST（`reFX Nexus` 等）＋ミキサー配線（`Gross Beat` 等）を組んだ `template.flp` を作成し、`PyFLP` を使った `.flp` 直接注入スクリプトを追加します。

### 推奨 `template.flp` 構成例（Trance 向け）

外部 VST（`reFX Nexus` 等）はプリセットのバイナリ状態をスクリプトから直接生成するのが難しいため、**あらかじめテンプレート側に定番音色を読み込んだチャンネルを用意**し、スクリプトから MIDI ノートだけを流し込む運用が最も安定します。

| Channel ID | 役割 | 推奨音源 | Mixer Insert / エフェクト例 |
| :--- | :--- | :--- | :--- |
| `ch_lead` | Main Lead (Supersaw) | `reFX Nexus` または `Sytrus` / `FLEX` | Insert 1 (`Gross Beat` 1/4 サイドチェイン + EQ) |
| `ch_pluck` | Pluck / Arp | `reFX Nexus` または `FLEX (Mobile Synth Pluck)` | Insert 2 (`Gross Beat` Trance Gate + Delay/Reverb) |
| `ch_bass` | Rolling / Offbeat Bass | `3x Osc` / `FLEX (Olbaid Bass Utopia)` | Insert 3 (`Gross Beat` 1/4 サイドチェイン + Low-pass) |
| `ch_backing` | Pad / Strings | `FLEX (Arksun Cityscape / Essential Strings)` | Insert 4 (`Gross Beat` 1/4 サイドチェイン) |
| `ch_drums` | Drums | `FPC` | Insert 5 (Kick / Hat / Clap) |
