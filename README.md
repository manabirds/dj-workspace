# dj-workspace

アーティスト「極楽鳥 / manabirds」の DJ 活動用ワークスペースリポジトリです。

## 概要
- セットリスト構成・タイムテーブルメモ
- DJ ソフトウェア（rekordbox / Serato / Traktor 等）や機材連携の設定・エクスポート用スクリプト
- パフォーマンス準備ドキュメント・AI 運用メモ

## ルール
AI エージェントおよび作業者は [AGENT.md](./AGENT.md) を参照してください。

## 波形・FLP・FST 解析 CLI（agy 向け）
生成WAV・FL Studio プロジェクト（`.flp`）・プリセット（`.fst`）の実バイナリ／実音声検証用 CLI を `tools/audio_inspect/` に配置しています（すべて `--json` および Markdown サマリー両対応）。

```bash
# 波形（WAV）解析：レベル・LUFS推定・帯域バランス・ステレオ/低域位相・4秒窓ダイナミクス
python tools/audio_inspect/analyze_wav.py <input.wav> [--json]

# FLP 解析：ヘッダ・テンポ・チャンネル/空プリセット・構成・チャンネル別ノート統計・自動警告
python tools/audio_inspect/analyze_flp.py <input.flp> [--json]

# FST プリセット解析・差分比較
python tools/audio_inspect/analyze_fst.py <input.fst> [--json]
python tools/audio_inspect/analyze_fst.py <a.fst> --diff <b.fst> [--json]
```
