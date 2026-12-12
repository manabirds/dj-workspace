---
date: 2026-12-08
author: gemini
target: human
type: design
project: trance-auto-reviewer
---

# 新規トラック制作設計書：Euphoric Horizon (Classic & Uplifting TRANCE)

`classic_trance_production_guide.md` の制作哲学（ノーサイドチェイン原則・ハードウェア質感・192小節構成）に完全準拠した、FL Studio 用トラック設計書です。

---

## 1. 基本スペック
* **BPM:** `138`
* **Key / Scale:** `F# minor`（平行調 `A major`）
* **Total Length:** `192 Bars`（約 5分34秒）
* **ダイナミクス目標:**
  * マスター（リミッター前）ピーク: `-6.0 〜 -3.0 dBFS`
  * マスタリング後ラウドネス: `-10.5 〜 -11.5 LUFS`
  * ステレオ位相相関係数: `+0.30` 以上

---

## 2. 192小節 全体アレンジメント構成

| セクション | 小節範囲 | 長さ | 主な展開・エネルギー設計 |
| :--- | :--- | :--- | :--- |
| **Intro (DJ Mix-in)** | Bar 1 - 32 | 32 Bars | Kick + Closed Hat + Sub Bass のみ（Bar 17〜 Clap / Open Hat / Ride 追加） |
| **Verse / Bassline Groove** | Bar 33 - 64 | 32 Bars | Mid Rolling Bass 参戦、Pluck Arp（LPF閉め気味）が徐々に顔を出す |
| **Breakdown (静寂と叙情)** | Bar 65 - 88 | 24 Bars | Kick/Sub 抜け。Pad + Strings + Piano + Main Lead（LPF閉状態）でコード展開 |
| **Buildup (高揚・緊張)** | Bar 89 - 96 | 8 Bars | Snare Roll（16分→32分）+ Noise Riser + Lead LPF指数カーブ解放。**Bar 96の4拍目は無音（残響のみ）** |
| **Climax / Drop 1** | Bar 97 - 128 | 32 Bars | 全要素フル解放。Main Supersaw Lead + Pluck + Rolling Bass + Full Drums |
| **Bridge / Groove Keep** | Bar 129 - 144 | 16 Bars | Lead を一旦引き、Acid/Arp とベースラインの疾走感を維持 |
| **Drop 2 / Peak** | Bar 145 - 160 | 16 Bars | Main Lead 再登場（オクターブ上のカウンターメロディ追加） |
| **Outro (DJ Mix-out)** | Bar 161 - 192 | 32 Bars | 要素を16小節単位で引き算し、Bar 177〜 Kick + Sub + Hat のみでフェードアウト |

---

## 3. コード進行設計（Key: F# minor / 8小節1ループ）

### メイン・エモーショナル進行（Breakdown / Climax 共通）
1〜4小節で上昇感を作り、5〜8小節で切なさと解決への緊張（`Esus4 → E`）を作る王道進行です。

| 小節 | コード | 構成音 (MIDI目安) | ベースルート (Sub / Mid) | 機能・ニュアンス |
| :--- | :--- | :--- | :--- | :--- |
| Bar 1 | **F#m** | `F#3 - A3 - C#4` | `F#1` (46.2Hz) | トニック：深い悲しみと決意 |
| Bar 2 | **D** | `D3 - F#3 - A3` | `D1` (36.7Hz) | サブドミナント代理：視界が開ける |
| Bar 3 | **A** | `A3 - C#4 - E4` | `A1` (55.0Hz) | 平行長調トニック：一気に高揚（Euphoria） |
| Bar 4 | **E** | `E3 - G#3 - B3` | `E1` (41.2Hz) | ドミナント：次への推進力 |
| Bar 5 | **F#m7** | `F#3 - A3 - C#4 - E4` | `F#1` | セブンスを加えて浮遊感を強調 |
| Bar 6 | **Dmaj7** | `D3 - F#3 - A3 - C#4` | `D1` | 切ない響きを維持 |
| Bar 7 | **Bm7** | `B2 - D3 - F#3 - A3` | `B1` (61.7Hz) | サブドミナント：ビルドへの助走 |
| Bar 8 | **Esus4 → E** | `E3 - A3 - B3` → `E3 - G#3 - B3` | `E1` | 3〜4拍目で `A→G#` へ解決しドロップへ導く |

> **ポイント:** `F#1 (46.2Hz)`〜`B1 (61.7Hz)` は、まさにキックの芯（`50〜65Hz`）と近接するため、**ノーサイドチェイン原則**に基づき「8分裏中心のSub Bass音価」と「Kickの`55Hz`ブースト＋Subの`105Hz`ハイカット」で厳密に棲み分けます。

---

## 4. メロディ & MIDI 打ち込みガイド

### A. Sub Bass (`3x Osc` / サイン波)
* **パターン:** 4つ打ちキックの裏拍（8分裏：`1 & 2 & 3 & 4 &` の `&`）を中心に配置。
* **音価（Gate）:** 16分音符3つ分（拍の頭＝キックのアタック直前 1/16 は必ず休符にして被りをゼロにする）。

### B. Mid Rolling Bass (`Sylenth1` / Saw + Lowpass)
* **パターン:** 16分音符のローリング（`x - B - B - B`：1拍目頭を休符、残りの16分×3を鳴らす）。
* **ベロシティ:** 2つ目の16分を `75%`、3つ目を `90%`、4つ目を `100%` にしてうねりを作る。

### C. Main Lead (`Sylenth1` Supersaw + `Synth1` Pluck)
* **音域:** `F#4 〜 A5` を中心に、オクターブレイヤー（`F#5` 上乗せ）は Climax のみ。
* **モチーフ例（1〜2小節、F#m → D）:**
  * Bar 1 (`F#m`): `C#5` (付点8分) → `A4` (16分) → `F#4` (8分) → `A4` (8分) → `C#5` (8分) → `E5` (8分) → `C#5` (4分)
  * Bar 2 (`D`): `D5` (付点8分) → `A4` (16分) → `F#4` (8分) → `A4` (8分) → `D5` (8分) → `F#5` (8分) → `E5` (4分)
  * *リズムのコツ:* 付点8分＋16分＋8分音符のシンコペーションを使い、4つ打ちに対して前に押し出す推進力を作る。

---

## 5. FL Studio パート別パラメータ & EQ 基準

| パート | 使用音源例 | 必須EQ処理 (`Fruity Parametric EQ 2`) | 空間・ダイナミクス処理 |
| :--- | :--- | :--- | :--- |
| **Kick** | 909系ワンショット | `25Hz` 24dB/oct HPF / `55Hz` +2.5dB / `320Hz` -4.5dB / `4kHz` +2.0dB | `Fruity WaveShaper` でピークを 1〜2dB ソフトクリップ |
| **Sub Bass** | `3x Osc` (Sine, Phase Rand 0%) | `30Hz` 24dB/oct HPF / `105Hz` 48dB/oct LPF | 完全モノラル（Mixer Stereo Separation = 100% Merged） |
| **Mid Bass** | `Sylenth1` (Retrig ON) | `110Hz` 24dB/oct HPF / `280Hz` -3.0dB / `1.2kHz` +2.0dB | `200Hz以下` モノラル、Bass Busで軽くグルーコンプ |
| **Main Lead** | `Sylenth1` (Retrig OFF) + `Synth1` (Retrig ON) | `150Hz` HPF / `350Hz` -2.0dB / `2.5kHz` +1.5dB / `12kHz` 緩やかLPF | `Fruity Delay 3` (Dotted 1/8 Ping-Pong) + `Fruity Reeverb 2` (Pre-delay 30ms) |
| **Pads / Strings** | `FLEX` / `Sylenth1` | `180Hz` HPF / M/S処理で **Midの `1〜4kHz` を -3.5dB** | Pre-delay `5ms`、リバーブ内EQ（`300Hz` LowCut / `5kHz` HighCut） |

---

## 6. オートメーション設計（FL Studio Automation Clips）

1. **Main Lead LPF（`Fruity Love Philter` or `Sylenth1 Cutoff`）**
   * Bar 65（Breakdown開始）: `220Hz` 付近まで絞る
   * Bar 65 → 88: `220Hz` → `800Hz` へ緩やかに上昇
   * Bar 89 → 96.3（Buildup）: `800Hz` → `18,000Hz` へ**指数関数カーブ（Exponential）**で一気に解放
2. **Master / Drum Bus HPF（ビルドアップの低域抜き）**
   * Bar 89 → 96.3: `20Hz` → `220Hz` へスイープし、ドロップ直前の低域を完全に空ける
   * Bar 97.1（Drop頭）: 瞬時に `20Hz`（バイパス）へ戻し、サブベースの衝撃を最大化
3. **ドロップ直前1拍の無音ブレイク（Bar 96.4）**
   * Bar 96 の 4拍目頭で、Snare Roll・Lead・Bass・Riser の Mixer Mute / Volume を `0%` に落とす（ただし **Reverb/Delay Send のリターン音だけは残す**）ことで、クラシカルかつ劇的なドロップを実現。
