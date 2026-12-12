# FL Studio 環境構築チェックリスト（Trance / flp-builder 用）

今回のプロジェクト（`Producer Edition` + `Gross Beat` + `reFX Nexus` + 厳選フリーパック）で必要な操作だけをまとめた手順です。

---

## 1. 本体・主要プラグインのインストールと認証
- [ ] **FL Studio Producer Edition** をインストールする
- [ ] FL Studio を起動し、`Help` → `Unlock FL Studio` から Image-Line アカウントでログイン・認証する
  - ※ これにより **Producer Edition** と所持ライセンスの **Gross Beat (FL Studio Only)** が同時に有効化されます
- [ ] **reFX Nexus**（VST3 推奨：`C:\Program Files\Common Files\VST3`）と必要な Expansion をインストール・認証する

---

## 2. FLEX パックのダウンロード（FL Studio 内で完結）
1. チャンネルラックで **FLEX** を立ち上げる
2. FLEX 画面内の **Free / Store**（ライブラリ一覧）を開く
3. 以下のパック横にある **ダウンロードアイコン（↓）** をクリックして導入する：
   - [ ] `Arksun Cityscape`（Trance パッド・リード・アルプ）
   - [ ] `Olbaid Compendium`（Supersaw・リード・汎用 EDM）
   - [ ] `Olbaid Bass Utopia`（Trance / EDM ベース）
   - [ ] `Mobile Synth Pluck`（プラック）
   - [ ] `Essential Pianos`（ブレイク用ピアノ）
   - [ ] `Essential Strings`（ブレイク用ストリングス）
   - [ ] （お好みで）`Saif Sameer Synthwave`

---

## 3. サンプル・ループパックのダウンロード（FL Studio 内で完結）
1. FL Studio 左側 **Browser 上部の「Library」タブ** を開く
2. 以下のパックを検索・選択し、ダウンロードアイコンをクリックして導入する：
   - [ ] `Airwave Triloops`（Trance ループ）
   - [ ] `DreamPads`（ブレイク用パッド）
   - [ ] `SFX` / `SFX Bundle`（ライザー・スウィープ・インパクト）
   - [ ] `Producer Essentials` / `FPC Free Kits`（基本ドラム・ワンショット）
   - [ ] （お好みで）`Progressive House Melodies` / `Deep Melodic Techno`
   - [ ] （お好みで）`LollieVox Vocal Loops` / `Tevlo Vocals Resynthesized`

---

## 4. 再ダウンロード不要にするバックアップ（任意）
上記 2・3 の導入後、以下のフォルダを外付け SSD やクラウド等へコピーしておくと、次回以降 FL Studio 上で再ダウンロードしなくて済みます。
- `ドキュメント\Image-Line\FLEX\Packs`
- `ドキュメント\Image-Line\FL Studio\Audio`（または `Downloads` 配下のパック保存先）

---

## 5. flp-builder 連携テスト（PC に戻った後）
1. ローカルのサンプル・VST 一覧を JSON 出力：
   ```powershell
   python flp-builder/scripts/scan_assets.py --samples-dir "$env:USERPROFILE\Documents\Image-Line"
   ```
2. サンプル楽曲 JSON から MIDI を生成して FL Studio で再生確認：
   ```powershell
   python flp-builder/scripts/build_midi.py flp-builder/projects/example_track.json
   ```
3. 問題なければ、`template.flp`（Nexus / Sytrus / FLEX + Gross Beat 配線済み）の作成と `.flp` 直接注入へ進みます。
