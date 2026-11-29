# LifeLine command post: one command to start everything.
#
#   .\start.ps1            set up (first run), link the USB phones, start the backend, open the dashboard
#   .\start.ps1 -Test      run the backend tests instead
#   .\start.ps1 -NoBrowser don't open the browser
#   .\start.ps1 -NoAI      never start Gemma (briefing = plain template)
#   npm run dev / npm test do the same
#
# First run: creates backend\.venv, installs the packages and creates backend\.env with a random
# gateway token (type the same token into the app: Gateway mode -> Gateway token).
param([switch]$Test, [switch]$NoBrowser, [switch]$NoAI)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Backend = Join-Path $PSScriptRoot "backend"
$Venv = Join-Path $Backend ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"
$Url = "http://127.0.0.1:8000"

function Say($text) { Write-Host "  $text" }

# ---------------------------------------------------------------- 1. Python environment
if (-not (Test-Path $Py)) {
    Say "Creating the Python environment (first run)..."
    $base = Get-Command py -ErrorAction SilentlyContinue
    if ($base) { & py -3 -m venv $Venv } else { & python -m venv $Venv }
    if (-not (Test-Path $Py)) { throw "Could not create backend\.venv. Install Python 3.10+ from python.org first." }
}

# Install packages only when the requirement files changed since the last install.
$reqFile = if ($Test) { "requirements-dev.txt" } else { "requirements.txt" }
$reqText = (Get-Content (Join-Path $Backend "requirements.txt") -Raw) + (Get-Content (Join-Path $Backend $reqFile) -Raw)
$hash = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($reqText)))
$stamp = Join-Path $Venv ".installed-$reqFile"
if (-not (Test-Path $stamp) -or (Get-Content $stamp -Raw).Trim() -ne $hash) {
    Say "Installing packages from $reqFile..."
    & $Py -m pip install --disable-pip-version-check -q -r (Join-Path $Backend $reqFile)
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    Set-Content -Path $stamp -Value $hash -Encoding ascii
}

# ---------------------------------------------------------------- tests only
if ($Test) {
    & $Py -m pytest (Join-Path $Backend "tests") -q
    exit $LASTEXITCODE
}

# ---------------------------------------------------------------- 2. settings (.env)
$EnvFile = Join-Path $Backend ".env"
if (-not (Test-Path $EnvFile)) {
    # 20 characters, no look-alikes (0/o, 1/l), easy to type on a phone: about 100 bits.
    $alphabet = "abcdefghijkmnpqrstuvwxyz23456789".ToCharArray()
    $bytes = New-Object byte[] 20
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $token = -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
    $example = Get-Content (Join-Path $Backend ".env.example") -Raw
    $content = $example -replace "(?m)^LIFELINE_GATEWAY_TOKEN=.*$", "LIFELINE_GATEWAY_TOKEN=$token"
    [IO.File]::WriteAllText($EnvFile, $content)
    Say "Created backend\.env with a new gateway token: $token"
    Say "Type it into the gateway phone: LifeLine app -> Gateway mode -> Gateway token."
}

# ---------------------------------------------------------------- 3. already running?
$busy = $false
try { $busy = (New-Object Net.Sockets.TcpClient("127.0.0.1", 8000)).Connected } catch {}
if ($busy) {
    Say "Something is already running on port 8000 (an older backend?). Stop it first, then run this again."
    exit 1
}

# ---------------------------------------------------------------- 4. USB link to the gateway phone
# adb reverse makes the phone's 127.0.0.1:8443 (the HTTPS gateway) reach this laptop. It is lost whenever the cable is
# replugged, so a background job re-applies it every 5 s for every connected phone.
$Adb = Join-Path $env:LOCALAPPDATA "Android\Sdk\platform-tools\adb.exe"
if (-not (Test-Path $Adb)) { $cmd = Get-Command adb -ErrorAction SilentlyContinue; if ($cmd) { $Adb = $cmd.Source } else { $Adb = $null } }
$usbJob = $null
if ($Adb) {
    $usbJob = Start-Job -ArgumentList $Adb -ScriptBlock {
        param($adb)
        while ($true) {
            $serials = & $adb devices 2>$null | Select-String "\tdevice$" | ForEach-Object { ($_ -split "\t")[0] }
            foreach ($s in $serials) {
                $list = & $adb -s $s reverse --list 2>$null
                if (-not ($list -match "tcp:8443")) { & $adb -s $s reverse tcp:8443 tcp:8443 2>$null | Out-Null; "linked $s" }
            }
            Start-Sleep 5
        }
    }
    Say "USB link: watching for phones (adb reverse tcp:8443)."
} else {
    Say "adb not found: the gateway phone cannot reach the laptop over USB. Install Android platform-tools."
}

# ---------------------------------------------------------------- 4b. gateway over Wi-Fi (no cable)
# The gateway phone can also join this laptop's Wi-Fi (Windows Mobile Hotspot works without internet)
# and send to the address below over HTTPS (port 8443, the laptop's own pinned certificate). Only the
# token-protected gateway endpoints answer other devices; the dashboard (port 8000) is this laptop only.
$wifi = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notmatch "^(127\.|169\.254\.)" -and $_.AddressState -eq "Preferred" -and $_.InterfaceAlias -notmatch "vEthernet|WSL|Hyper-V|VirtualBox|VMware|Loopback" } |
    ForEach-Object { "{0}  ({1})" -f $_.IPAddress, $_.InterfaceAlias }
if ($wifi) {
    Say "Gateway over Wi-Fi: on the gateway phone, join this laptop's Wi-Fi/hotspot and type as Laptop address:"
    foreach ($w in $wifi) { Say "    $w" }
    $rule = Get-NetFirewallRule -DisplayName "LifeLine gateway HTTPS (port 8443)" -ErrorAction SilentlyContinue
    if (-not $rule) {
        Say "    First time only: allow port 8443 through the Windows firewall. In an ADMIN PowerShell run:"
        Say "    New-NetFirewallRule -DisplayName 'LifeLine gateway HTTPS (port 8443)' -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Any"
    }
    if (Get-NetFirewallRule -DisplayName "LifeLine gateway (port 8000)" -ErrorAction SilentlyContinue) {
        Say "    The old plain-HTTP rule for port 8000 is no longer needed. In an ADMIN PowerShell:"
        Say "    Remove-NetFirewallRule -DisplayName 'LifeLine gateway (port 8000)'"
    }
} else {
    Say "Gateway over Wi-Fi: no network yet. Turn on Mobile Hotspot (Settings -> Network) and restart this."
}

# ---------------------------------------------------------------- 5. AI model (kept running)
# The friend's trained model: llama-server with Gemma 4 E2B + models\lifeline-lora.gguf (port 8081)
# and model_service\serve.py (port 11500), which reads every report. The briefing asks the same
# llama-server with the adapter switched off. Both stay up until Ctrl+C. Already running? Reused.
$aiProcs = @()
function Test-Port($port) { try { return (New-Object Net.Sockets.TcpClient("127.0.0.1", $port)).Connected } catch { return $false } }
function Find-LlamaServer {
    if ($env:LLAMA_SERVER) { return $env:LLAMA_SERVER }
    $c = Get-Command llama-server -ErrorAction SilentlyContinue; if ($c) { return $c.Source }
    $pkgs = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
    if (Test-Path $pkgs) { $f = Get-ChildItem $pkgs -Recurse -Filter llama-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1; if ($f) { return $f.FullName } }
    return $null
}
function Find-BaseModel {
    if ($env:LIFELINE_BASE_MODEL) { return $env:LIFELINE_BASE_MODEL }
    $root = if ($env:OLLAMA_MODELS) { $env:OLLAMA_MODELS } else { Join-Path $HOME ".ollama\models" }
    $manifest = Join-Path $root "manifests\registry.ollama.ai\library\gemma4\e2b"
    if (Test-Path $manifest) {
        $layer = (Get-Content $manifest -Raw | ConvertFrom-Json).layers | Where-Object { $_.mediaType -eq "application/vnd.ollama.image.model" } | Select-Object -First 1
        if ($layer) { $blob = Join-Path $root ("blobs\" + ($layer.digest -replace ":", "-")); if (Test-Path $blob) { return $blob } }
    }
    $cache = Join-Path $env:LOCALAPPDATA "llama.cpp"
    if (Test-Path $cache) { $f = Get-ChildItem $cache -Recurse -Filter *.gguf -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "gemma-4-E2B" -and $_.Name -notmatch "mmproj" } | Select-Object -First 1; if ($f) { return $f.FullName } }
    return $null
}

if ($NoAI) {
    Say "AI: off (-NoAI). Reports use the keyword guess, briefings the plain template."
} else {
    $Lora = Join-Path $PSScriptRoot "models\lifeline-lora.gguf"
    $Logs = Join-Path $Backend "data"; New-Item -ItemType Directory -Force $Logs | Out-Null
    $modelUp = Test-Port 8081
    if ($modelUp) {
        Say "AI: a model is already running on port 8081; using it."
    } else {
        $exe = Find-LlamaServer; $base = Find-BaseModel
        if (-not $exe) { Say "AI: llama-server not installed (winget install ggml.llamacpp). Running without the model." }
        elseif (-not $base) { Say "AI: no Gemma 4 E2B model file (ollama pull gemma4:e2b, or set LIFELINE_BASE_MODEL). Running without the model." }
        elseif (-not (Test-Path $Lora)) { Say "AI: the LifeLine adapter is missing ($Lora). Running without the model." }
        else {
            Say "AI: loading the model (Gemma 4 E2B + LifeLine adapter), about a minute..."
            $aiProcs += Start-Process $exe -PassThru -WindowStyle Hidden `
                -ArgumentList @("-m", "`"$base`"", "--lora", "`"$Lora`"", "--host", "127.0.0.1", "--port", "8081", "--jinja", "-c", "4096") `
                -RedirectStandardOutput (Join-Path $Logs "llama-server.log") -RedirectStandardError (Join-Path $Logs "llama-server.err.log")
            for ($i = 0; $i -lt 240 -and -not $modelUp; $i++) {
                if ($aiProcs[-1].HasExited) { break }
                try { Invoke-WebRequest "http://127.0.0.1:8081/health" -UseBasicParsing -TimeoutSec 2 | Out-Null; $modelUp = $true } catch { Start-Sleep 1 }
            }
            if (-not $modelUp) { Say "AI: the model did not start; see backend\data\llama-server.err.log. Running without it." }
        }
    }
    if ($modelUp) {
        if (-not (Test-Port 11500)) {
            $aiProcs += Start-Process $Py -PassThru -WindowStyle Hidden -WorkingDirectory $PSScriptRoot `
                -ArgumentList @("-u", "`"$(Join-Path $PSScriptRoot 'model_service\serve.py')`"") `
                -RedirectStandardOutput (Join-Path $Logs "model-service.log") -RedirectStandardError (Join-Path $Logs "model-service.err.log")
            for ($i = 0; $i -lt 30 -and -not (Test-Port 11500); $i++) { Start-Sleep 1 }
        }
        if (Test-Port 11500) {
            $env:DISTILL_URL = "http://127.0.0.1:11500/analyze"
            # Warm-up: the first answer after loading is the slow one; take it now, not on a real report.
            try { Invoke-RestMethod $env:DISTILL_URL -Method Post -ContentType "application/json" -TimeoutSec 120 -Body '{"id":"warmup","text":"test message, all fine"}' | Out-Null } catch {}
            Say "AI: model ready. Reports are read by the LifeLine model; briefings are written by Gemma."
        } else {
            Say "AI: the model service did not start; see backend\data\model-service.err.log. Reports use the keyword guess."
        }
    }
}

# ---------------------------------------------------------------- 6. open the dashboard once it answers
if (-not $NoBrowser) {
    Start-Job -ArgumentList $Url -ScriptBlock {
        param($url)
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-WebRequest "$url/api/state" -UseBasicParsing -TimeoutSec 1 | Out-Null; Start-Process $url; return } catch { Start-Sleep -Milliseconds 500 }
        }
    } | Out-Null
}

# ---------------------------------------------------------------- 7. the backend (Ctrl+C to stop)
Say "Starting the backend. Press Ctrl+C to stop."
try {
    & $Py -u (Join-Path $Backend "server.py")
} finally {
    if ($usbJob) { Stop-Job $usbJob -ErrorAction SilentlyContinue; Remove-Job $usbJob -Force -ErrorAction SilentlyContinue }
    # Only what this script started: a model that was already running stays up.
    foreach ($p in $aiProcs) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }
    Get-Job | Where-Object { $_.State -ne "Running" } | Remove-Job -Force -ErrorAction SilentlyContinue
}
