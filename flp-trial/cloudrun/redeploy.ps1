param(
    [switch]$IfChanged,
    [switch]$SkipTests,
    [switch]$ExecuteAndVerify,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ProjectId = "gen-lang-client-0600701976"
$Account = "dj.manabirds@gmail.com"
$Region = "asia-northeast1"
$JobName = "flp-generator"
$ImageUri = "gcr.io/$ProjectId/flp-generator:latest"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $RepoRoot
try {
    # Guardrail: Manifest updates remain strictly approval-gated
    $manifestDirty = git status --porcelain -- "flp-builder/manifests/papirun_generation_manifest.json"
    if ($manifestDirty) {
        Write-Error "Refusing auto-redeploy: flp-builder/manifests/papirun_generation_manifest.json has uncommitted changes (Manifest updates are approval-gated)."
        exit 2
    }

    $headFull = (git rev-parse HEAD).Trim()
    $headShort = (git rev-parse --short HEAD).Trim()

    # Paths included in flp-trial/cloudrun/Dockerfile (excluding dynamic Manifest)
    $TrackedPaths = @(
        "flp-trial/cloudrun",
        "flp-builder/scripts",
        "flp-builder/presets",
        "flp-builder/templates",
        "flp-builder/schemas",
        "flp-builder/prompts",
        "flp-builder/projects/solaris_uplift_v13.json",
        "flp-builder/manifests/samples_manifest.json"
    )

    $deployedCommit = ""
    $jobJsonRaw = gcloud run jobs describe $JobName --region=$Region --project=$ProjectId --account=$Account --format=json 2>$null
    if ($LASTEXITCODE -eq 0 -and $jobJsonRaw) {
        $jobObj = $jobJsonRaw | ConvertFrom-Json
        $envs = $jobObj.spec.template.spec.template.spec.containers[0].env
        foreach ($e in $envs) {
            if ($e.name -eq "DEPLOYED_COMMIT") {
                $deployedCommit = "$($e.value)".Trim()
                break
            }
        }
    }

    if ($IfChanged -and $deployedCommit) {
        git cat-file -e "$deployedCommit^{commit}" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $changed = git diff --name-only $deployedCommit $headFull -- @TrackedPaths
            if (-not $changed) {
                Write-Output "[SKIP] No Dockerfile-tracked changes between DEPLOYED_COMMIT ($deployedCommit) and HEAD ($headShort)."
                exit 0
            }
            Write-Output "[TRIGGER] Detected changes since $deployedCommit`:`n$($changed -join "`n")"
        } else {
            Write-Output "[TRIGGER] DEPLOYED_COMMIT '$deployedCommit' not in local git history; proceeding with redeploy."
        }
    } else {
        Write-Output "[TRIGGER] Redeploying HEAD=$headShort (previous DEPLOYED_COMMIT='$deployedCommit')."
    }

    if (-not $SkipTests) {
        Write-Output "[GATE] Running pre-deploy Cloud Run unit tests..."
        python -m pytest flp-trial/cloudrun/test_vst_routing.py flp-trial/cloudrun/test_gemini_model_validation.py flp-trial/cloudrun/test_sample_guard.py flp-trial/cloudrun/test_unique_naming.py -q
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Pre-deploy tests failed. Aborting Cloud Run redeploy."
            exit $LASTEXITCODE
        }
    }

    if ($DryRun) {
        Write-Output "[DRY_RUN] Would run gcloud builds submit and gcloud run jobs update ($ImageUri, DEPLOYED_COMMIT=$headShort)."
        exit 0
    }

    Write-Output "[BUILD] Submitting Cloud Build ($ImageUri)..."
    gcloud builds submit --project=$ProjectId --account=$Account --config flp-trial/cloudrun/cloudbuild.yaml .
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Cloud Build failed."
        exit $LASTEXITCODE
    }

    Write-Output "[DEPLOY] Updating Cloud Run job '$JobName' (DEPLOYED_COMMIT=$headShort)..."
    gcloud run jobs update $JobName --region=$Region --project=$ProjectId --account=$Account --image=$ImageUri --update-env-vars="DEPLOYED_COMMIT=$headShort"
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Cloud Run job update failed."
        exit $LASTEXITCODE
    }

    if ($ExecuteAndVerify) {
        Write-Output "[VERIFY] Executing Cloud Run job '$JobName'..."
        gcloud run jobs execute $JobName --region=$Region --project=$ProjectId --account=$Account --wait
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Cloud Run job execution failed."
            exit $LASTEXITCODE
        }
    }

    Write-Output "[DONE] Cloud Run '$JobName' updated to DEPLOYED_COMMIT=$headShort."
}
finally {
    Pop-Location
}
