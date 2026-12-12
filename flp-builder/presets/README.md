# presets（音色パレット `.fst` 置き場）

FL Studio のチャンネルラックから **お気に入りのシンセ＋プリセット設定を 1 チャンネル単位の `.fst` ファイルとして保存** し、ここに配置します。

## 保存手順（FL Studio 側）
1. チャンネルラックで `Nexus` / `FLEX` / `Sytrus` / `3x Osc` / `FPC` 等の音色を作る
2. チャンネル設定ウィンドウ左上の **`▼` メニュー** → **`Save channel state as...`** をクリック
3. ファイル名を分かりやすく付けて（例: `Nexus_Lead_Supersaw.fst`, `FLEX_Strings.fst`, `3xOsc_SubBass.fst`）、この `flp-builder/presets/` フォルダに保存する
4. `python flp-builder/scripts/scan_assets.py` を実行すると `manifests/presets_manifest.json` が更新され、Gemini が曲ごとに好きな音色を選んで `.flp` を動的構築できるようになります。
