---
date: 2026-12-07
author: gemini
topic: Trance 制作・音圧・ミキシング・FX 構築ルール（実機検証フィードバック）
status: active
---

# Trance Production Rules（実機フィードバック知見）

`uplifting_trance_v3.flp` の実機試聴フィードバックから得た、Trance らしい音圧・低域・恍惚感を出すための必須ルール。

---

## 1. 低域設計（Bass: 20Hz〜500Hz）
- **NG**：オクターブ比や FM 倍音が強い汎用プリセット（`Sytrus` の一部内蔵プリセット等）に頼ること。低い MIDI ノートを置いても中高域ばかり鳴ってしまう。
- **MUST**：
  1. **Sub Bass（20Hz〜120Hz）**：純粋な Sine / Triangle 波（例：`3x Osc` で Osc1=Sine Coarse `-24`, Osc2/3 Off または `-12` でローパス）。基音をしっかり鳴らす。
  2. **Mid/Rolling Bass（100Hz〜500Hz）**：`Sylenth1` または `3x Osc` Saw ベースに **Low-Pass フィルター（~500Hz 付近）** と **Gross Beat（1/4 サイドチェイン）** を掛け、Kick とぶつからないようにしつつ 100〜500Hz を埋める。

## 2. ドラム音圧設計（Kick: 20Hz〜200Hz）
- **NG**：`FPC` の `Default.fst` 素鳴らし＋ミキサー処理なし。20Hz〜200Hz が抜けてスカスカになる。
- **MUST**：
  1. **音源**：トランス向けの太い Kick サンプル（`dsp-studio` 生成または厳選サンプル）を使用する。
  2. **ミキサー処理（Kick / Drums Insert）**：
     - `Fruity Parametric EQ 2`（55〜65Hz のサブ帯域と 100Hz 付近のパンチを整理／補強、不要な超低域 25Hz 以下はカット）
     - `Fruity Compressor` / `Maximus` / `Fruity Soft Clipper`（アタックを残しつつ音圧を持ち上げる）
  3. **マスキング回避**：Bass・Pad・Lead の各 Insert に `Gross Beat`（1/4 サイドチェイン）を挿し、Kick のアタック時に他パートの低域を確実にダッキングさせる。

## 3. Trance の恍惚感（空間・FX・オートメーション）
- **NG**：ノート単位の `cutoff`（Mod X）だけでスウィープすること（VST に効かず、空間の広がりも出ない）。
- **MUST**：
  1. **空間系（Lead / Pluck / Pad）**：`Fruity Reeverb 2`（Decay 長め・Low Cut あり）＋ `Fruity Delay 3`（Ping-Pong 1/8 or 3/16）をミキサーで掛ける。
  2. **モジュレーション**：Pluck / Pad / Acid に `Fruity Flanger` / `Fruity Phaser` を薄く掛けてうねりを出す。
  3. **展開の自動化（今後の実装対象）**：
     - ブレイク〜ビルドアップ用の **Bus フィルター（`Fruity Free Filter` / `Fruity Love Philter`）** と **Reverb Wet / Volume オートメーション**
     - ビルドアップ終盤の **White Noise Riser / Downlifter / Impact（`audio_clips`）** の自動配置
