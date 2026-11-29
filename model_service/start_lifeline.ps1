# ONE command for Sahil (Windows): starts the model, the model service and the backend, each in its own window.
#   powershell -ExecutionPolicy Bypass -File model_service\start_lifeline.ps1
# Put Adnan's file at C:\lifeline-model\lifeline-lora.gguf first.
# First start downloads the base Gemma 4 E2B model (~5 GB, needs internet). After that it runs fully OFFLINE.
# Slow laptop (more than ~10 s per message)? add:  -BaseHf "ggml-org/gemma-4-E2B-it-GGUF:Q4_K_M"
param(
  [string]$Lora = "C:\lifeline-model\lifeline-lora.gguf",
  [string]$BaseHf = "ggml-org/gemma-4-E2B-it-GGUF:Q8_0",
  [string]$BaseFile = ""
)
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo

if (-not (Get-Command llama-server -ErrorAction SilentlyContinue)) {
  Write-Host "llama-server not found. Run:  winget install ggml.llamacpp  then open a NEW PowerShell window." -ForegroundColor Red; exit 1 }
if (-not (Test-Path $Lora)) { Write-Host "Model file not found: $Lora" -ForegroundColor Red; exit 1 }

# Use the already-downloaded base model if there is one (offline). Otherwise download it once.
if (-not $BaseFile) {
  $cache = Join-Path $env:LOCALAPPDATA "llama.cpp"
  if (Test-Path $cache) {
    $f = Get-ChildItem $cache -Recurse -Filter "*.gguf" -ErrorAction SilentlyContinue |
         Where-Object { $_.Name -match "gemma-4-E2B" -and $_.Name -notmatch "mmproj" } | Select-Object -First 1
    if ($f) { $BaseFile = $f.FullName }
  }
}
if ($BaseFile) { $baseArg = "-m `"$BaseFile`""; Write-Host "Base model (offline): $BaseFile" }
else { $baseArg = "-hf $BaseHf"; Write-Host "Base model will be downloaded once: $BaseHf" }

$py = Join-Path $Repo "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "1/3 MODEL window (llama-server on port 8081)"
Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "`$Host.UI.RawUI.WindowTitle='MODEL'; llama-server $baseArg --lora `"$Lora`" --port 8081 --jinja -c 4096"

Write-Host "    waiting for the model to load (first time: download, can take 10+ min)..."
$ok = $false
for ($i = 0; $i -lt 1800; $i++) {
  try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8081/health | Out-Null; $ok = $true; break } catch { Start-Sleep 1 }
}
if (-not $ok) { Write-Host "Model did not start. Look at the MODEL window." -ForegroundColor Red; exit 1 }

Write-Host "2/3 SERVICE window (model API on port 11500)"
Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "`$Host.UI.RawUI.WindowTitle='SERVICE'; Set-Location `"$Repo`"; & `"$py`" model_service\serve.py"
Start-Sleep 2

Write-Host "3/3 BACKEND window (dashboard http://127.0.0.1:8000)"
Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "`$Host.UI.RawUI.WindowTitle='BACKEND'; Set-Location `"$Repo`"; `$env:DISTILL_URL='http://127.0.0.1:11500/analyze'; & `"$py`" backend\server.py"

Write-Host ""
Write-Host "Test the model:  & `"$py`" model_service\lifeline_model.py `"hilfe wasser im keller 3 personen`"" -ForegroundColor Green
Write-Host "Dashboard: http://127.0.0.1:8000  (new reports should say 'AI reading')" -ForegroundColor Green
Write-Host "Phone: adb reverse tcp:8000 tcp:8000" -ForegroundColor Green
