---
date: 2026-12-15
author: gemini
target: all
type: design
project: flp-builder / trance-auto-reviewer
---

# CloudRun FLP 自動生成＆レビューパイプライン 確定仕様案

[cloudrun_flp_pipeline_design.md](../../cloudrun_flp_pipeline_design.md) の未決定事項に対する、コスト・試聴負荷・品質管理の観点からの推奨確定仕様です。

---

## 1. トリガー頻度・生成曲数
* **定期トリガー:** 1日1回（例: JST 02:00 / Cloud Scheduler）＋ 手動トリガー（随時）
* **1回あたりの生成曲数:** **3〜5 案 / 回**
  * 理由: Selector 通過率を 40〜60% と仮定すると、毎朝 1〜3 曲の試聴候補（MP3 + レポート）が届く計算になり、人間の試聴・選別負荷と API コストのバランスが最も良いため。

---

## 2. Gemini API / Muse / ローカルスクリプトの分担
| 工程 | 担当 | コスト・役割 |
| :--- | :--- | :--- |
| **1. 作曲JSON量産** | **Gemini API**（`gemini-3.8-flash` 等） | Manifest v0.28.0 準拠のコード・メロディ・構成案をバッチ生成 |
| **2. 一次機械選別（Selector）** | **ローカル / Cloud Run (`reviewer.py --analyze-only`)** | API消費ゼロ。FLPバイナリ検証（`event 216`, `event 233`, Invalid data無し）、Mixer重複、不協和音、リード比率、FX役割を自動採点 |
| **3. FLPビルド & 書き出し** | **Windows ローカル (`build_flp.py` + `FL64.exe /R`)** | Selector 通過案のみ `.flp` 生成 → `.mp3`（試聴用）/ `.wav`（本添削用）書き出し |
| **4. 音響解析 & 詳細添削** | **`reviewer.py` + Gemini API / Muse** | 書き出し音源の LUFS・ピーク・クレスト・位相・時間帯別ダイナミクスを計測し添削レポート出力 |
| **5. 採用・ブラッシュアップ** | **人間（試聴選別）+ Muse** | 採用曲のメロディ・音色・オートメーションの最終仕上げ |

---

## 3. Selector（自動選別）スコア閾値（100点満点）
`reviewer.py` の `compute_selector_score()` に実装済みの判定基準：

* **配点内訳:**
  * FLP 構造健全性（20点）: バイナリ正常 + `event 216`（Automation/Link）あり + `event 233`（Playlist クリップ）あり
  * ミキサー・FX 健全性（25点）: 非SFXチャンネルの Insert 重複なし、低域モジュレーション/Reeverb後段EQ欠如なし
  * 和声・MIDI・Manifest 健全性（30点）: 半音衝突なし、スケール外音抑制、Kick拍頭Bass被りなし、リード比率基準達成
  * 音響メトリクス（25点・音源あり時）: LUFS `-14.0〜-9.0`、ピーク `<= -0.3 dBFS`、クレストファクター `>= 6.5 dB`、位相相関係数 `>= +0.30`
* **採用閾値:**
  * **80点以上 (`adopt`)**: 試聴候補として Drive へアップロード
  * **55〜79点 (`fix`)**: 自動リペアまたは Muse / Gemini へ差し戻し（最大2回リトライ）
  * **55点未満 (`regenerate`)**: 破棄して別案を再生成

> **要確認事項:** 「リード比率：7度以上 60% 以上」について、現在 `reviewer.py` ではルート基準オクターブ内 `>= 10半音`（短7度・長7度）で仮計算していますが、メジャースケール/マイナースケールでの「5度（7半音）以上」や「特定オクターブ以上のハイトーン比率」を意味する場合は、`Manifest v0.28.0` の定義に合わせて計算式を1行変更します。

---

## 4. Google Drive フォルダ構成案
```text
dj-workspace-pipeline/
├── 01_candidates/     # Selector >= 80 点の試聴候補（.mp3, .flp, _review.md）
├── 02_adopted/        # 試聴で採用された曲（.wav 書き出し＆詳細添削・ブラッシュアップ用）
├── 03_archive/        # 過去バージョン・見送り案
└── 99_logs/           # バッチ実行ログ・Selector 判定 JSON
```

* **Git 管理との境界:** Drive にはバイナリ（`.mp3`, `.wav`, `.flp`）を含めて全成果物を保存し、Git リポジトリ（`dj-workspace`）にはコード・Manifest・JSON・`.md` レポートのみを管理します（`push` は承認制）。
