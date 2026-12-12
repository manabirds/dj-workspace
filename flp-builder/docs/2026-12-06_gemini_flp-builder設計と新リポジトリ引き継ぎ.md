---
date: 2026-12-06
author: gemini
topic: flp-builder 設計まとめ & VST/ワンショット生成リポジトリ引き継ぎ
status: active
---

# flp-builder 設計・構築サマリ & 新スレッド引き継ぎメモ

## 1. 本ワークスペース（`dj-workspace`）で完了したこと
FL Studio Producer Edition（v26.1.7.5654）＋ Gross Beat ＋ reFX Nexus を前提に、**GAS + Gemini API + Git + ローカル Python** で `.flp` を構築するパイプライン基盤を `flp-builder/` に整備しました。

### 構築済みファイル
- スキーマ：`flp-builder/schemas/project_schema.json`
- Gemini 用プロンプト：`flp-builder/prompts/system_prompt.md`
- GAS（Gemini API → GitHub コミット）：`flp-builder/gas/Code.gs`
- ローカル素材／VST／`.fst` スキャナー：`flp-builder/scripts/scan_assets.py`
  - 実行済みマニフェスト：`flp-builder/manifests/samples_manifest.json`（3,484件）、`plugins_manifest.json`（`Nexus`）、`presets_manifest.json`
- MIDI ビルダー：`flp-builder/scripts/build_midi.py`
- `.flp` ビルダー：`flp-builder/scripts/build_flp.py`
  - `Project_1.flp` をテンプレートに `dist/example_track.flp` を生成し、FL Studio 26.1.7 で再生確認済み。
  - `.fst`（Channel state）を `flp-builder/presets/` に置くことで、曲ごとに必要なシンセを動的に追加できる仕組みまで実装済み。
- セットアップ手順：`flp-builder/SETUP_CHECKLIST.md` / `flp-builder/README.md`

### 本リポジトリの運用ルール（継続）
- `.wav` 等の大容量音声・`.flp`・`.vst3`・`.dll`・`.venv/` は `.gitignore` で除外し、テキスト資産（JSON/スクリプト/ドキュメント）のみ Git 管理する。

---

## 2. 別スレッド・別リポジトリへの引き継ぎ事項

### 目的
AI Studio（Gemini API Tier 1 / マルチモーダル生成）を活用し、以下を行う新プロジェクトを立ち上げる：
1. **テキスト生成 → VST3 音源・エフェクト開発**（FAUST または JUCE / nih-plug）
2. **ワンショットサンプリング生成**（Python DSP 合成スクリプトによる 44.1kHz/24bit `.wav` 生成、および必要に応じた音声生成 AI 併用）
3. **VST UI 画像・音源イメージ画像生成**（パネル背景、ノブ素材、ジャケット画像等）

### 配置・運用方針
- **リポジトリ**：`https://github.com/manabirds/dsp-studio.git`（`dsp-studio`）
- **ローカル配置**：`dj-workspace` の中に入れ子にせず、`02_artist/` 直下に並列配置する（`c:\workspace\bird\02_artist\dsp-studio`）。
- **Git 管理対象**：`.dsp`（FAUST）、Python / C++ ソース、UI 用軽量画像（PNG/SVG/WebP）、レシピ JSON。
- **Git 管理対象外**：生成されたワンショット `.wav` 本体（Dropbox / NAS / Google Drive へ保存・同期）、ビルド済み `.vst3` / `.dll` / `build/`。
- **将来の `dj-workspace` との連携**：
  - 新プロジェクトで生成したワンショット `.wav` をローカルのサンプルフォルダに保存すれば、`dj-workspace` 側の `scan_assets.py` が自動検出して `samples_manifest.json` に取り込める。
  - ビルドした `.vst3` も同様に `plugins_manifest.json` および `.fst` 音色パレット経由で `build_flp.py` から呼び出せる。
