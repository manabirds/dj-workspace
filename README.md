# dj-workspace

アーティスト「極楽鳥 / manabirds」の DJ 活動用ワークスペースリポジトリです。

## 概要
- セットリスト構成・タイムテーブルメモ
- DJ ソフトウェア（rekordbox / Serato / Traktor 等）や機材連携の設定・エクスポート用スクリプト
- パフォーマンス準備ドキュメント・AI 運用メモ

## ルール
AI エージェントおよび作業者は [AGENT.md](./AGENT.md) を参照してください。

## 波形・FLP・FST・MIDI・VST 解析 CLI（agy 向け・低トークン運用）
生成WAV・FL Studio プロジェクト（`.flp`）・プリセット（`.fst`）・MIDI（`.mid`）・ローカル VST 環境の実バイナリ／実音声検証用 CLI を `tools/audio_inspect/` に配置しています（すべて `--json`、LLM 向けの 1 KB 未満 `--compact` 出力に対応）。

### 導入手順
```bash
# 1. 導入済みツール・ライブラリ確認
python tools/audio_inspect/check_env.py --compact

# 2. 不足 Python ライブラリのインストール（numpy, scipy, soundfile, pyloudnorm, mido, pytest）
python -m pip install -r tools/audio_inspect/requirements-inspect.txt
```

### 低トークン（--compact）実行例
```bash
# 波形（WAV）解析：ITU-R BS.1770 LUFS (pyloudnorm)・ピーク・低域相関・4秒窓ダイナミクス
python tools/audio_inspect/analyze_wav.py <input.wav> --compact

# FLP 解析：ヘッダ・テンポ・構成・自動警告フラグ
python tools/audio_inspect/analyze_flp.py <input.flp> --compact

# FST プリセット解析・差分比較
python tools/audio_inspect/analyze_fst.py <input.fst> --compact
python tools/audio_inspect/analyze_fst.py <a.fst> --diff <b.fst> --compact

# MIDI 解析：テンポ・音数・平均ベロシティ・自動警告フラグ
python tools/audio_inspect/analyze_midi.py <input.mid> --compact

# ローカル VST2/VST3 プラグイン一覧スキャン（読み取り専用・出力JSONは .gitignore 対象）
python tools/audio_inspect/scan_vst_inventory.py --output tools/audio_inspect/vst_inventory.json --compact
```
