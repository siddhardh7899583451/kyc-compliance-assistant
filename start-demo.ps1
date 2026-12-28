param([switch]$SkipBrowser)

$ErrorActionPreference = "Stop"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (Get-Command python -ErrorAction Stop).Source

$env:PYTHONPATH = Join-Path $projectDir "backend/src"

if (-not (Test-Path (Join-Path $projectDir "data\specimens\cases.json"))) {
    Push-Location $projectDir
    try { & $python -m kyc_assistant.fixtures.cli --seed 42 --out data/specimens }
    finally { Pop-Location }
}

& $python -c "import fastapi, uvicorn, pydantic, pymupdf, PIL, rank_bm25, kyc_assistant"
if ($LASTEXITCODE -ne 0) {
    throw "Dependencies missing. Install requirements.txt in your Python environment, then rerun."
}

$proc = Start-Process -FilePath $python `
    -ArgumentList "-m uvicorn kyc_assistant.api.app:create_app --factory --host 127.0.0.1 --port 8001" `
    -WorkingDirectory $projectDir -PassThru -WindowStyle Minimized

for ($i = 0; $i -lt 45; $i++) {
    if (-not (Get-Process -Id $proc.Id -ErrorAction SilentlyContinue)) {
        throw "KYC server exited before becoming ready."
    }
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8001/health" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -eq 200) { break }
    } catch { Start-Sleep -Seconds 1 }
}

if (-not $SkipBrowser) { Start-Process "http://127.0.0.1:8001/" }
Write-Host "KYC Case Desk running at http://127.0.0.1:8001/ (PID $($proc.Id)). Close the minimized server window to stop."
