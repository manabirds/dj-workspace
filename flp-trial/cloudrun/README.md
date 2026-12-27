# CloudRun FLP生成（最優先・最小構成）
Cloud Scheduler（定期 or 手動）→ Cloud Run Job → 作曲JSON生成 → FLP生成 → Drive保存
1日数曲のサンプル試走用。Gemini API or Muse生成JSONは差し替え可能。

## 再デプロイ自動化フロー（承認待ち滞留の解消）
`flp-trial/cloudrun/redeploy.ps1` および `automation/dj_inbox_watcher/watch_dj_inbox.py` により、コード変更時の再デプロイを自動実行する。

- **発火条件**:
  1. `watch_dj_inbox.py` が `agy` による改修指示書の自動実行（exit 0）を完了した後、`auto_redeploy_cloudrun`（デフォルト `true`）が有効な場合に `redeploy.ps1 -IfChanged` を自動起動する。
  2. `redeploy.ps1 -IfChanged` は Cloud Run ジョブ `flp-generator` の環境変数 `DEPLOYED_COMMIT` と現在の `HEAD` を比較し、`Dockerfile` に含まれるパス（`flp-trial/cloudrun/`, `flp-builder/scripts/`, `flp-builder/presets/`, `flp-builder/templates/`, `flp-builder/schemas/`, `flp-builder/prompts/`, `flp-builder/projects/solaris_uplift_v13.json`, `flp-builder/manifests/samples_manifest.json`）に差分がある場合のみビルド＆デプロイを実行する。
  3. 事前テストゲート（`pytest`）を通過した場合のみ `gcloud builds submit` と `gcloud run jobs update` を実行し、`DEPLOYED_COMMIT` を更新する。
- **承認制の維持**: `flp-builder/manifests/papirun_generation_manifest.json` の変更・push は引き続き承認制（未コミット変更がある場合は自動デプロイを拒否、本番では GitHub から動的取得）。

## 手動実行コマンド
```powershell
# 差分がある場合のみ自動再デプロイ
powershell -NoProfile -ExecutionPolicy Bypass -File flp-trial/cloudrun/redeploy.ps1 -IfChanged

# 強制再デプロイ＋1バッチ実行検証
powershell -NoProfile -ExecutionPolicy Bypass -File flp-trial/cloudrun/redeploy.ps1 -ExecuteAndVerify
```
