# CloudRun FLP生成（最優先・最小構成）
Cloud Scheduler（定期 or 手動）→ Cloud Run Job → 作曲JSON生成 → FLP生成 → Drive保存
1日数曲のサンプル試走用。Gemini API or Muse生成JSONは差し替え可能。

## デプロイ・Manifest版ずれ防止手順
1. ビルド前に必ず `git pull --ff-only` を実行し、`flp-builder/manifests/papirun_generation_manifest.json` を最新版へ同期する。
2. `gcloud builds submit --project=gen-lang-client-0600701976 --account=dj.manabirds@gmail.com --config flp-trial/cloudrun/cloudbuild.yaml .` でビルドする。
3. `gcloud run jobs update flp-generator --region=asia-northeast1 --update-env-vars GEMINI_MODEL=gemini-3.5-flash-lite,MANIFEST_COMMIT=<commit>` でデプロイする。
