# LifeLine command post: one command to start everything.
#
#   .\start.ps1            set up (first run), link the USB phones, start the backend, open the dashboard
#   .\start.ps1 -Test      run the backend tests instead
#   .\start.ps1 -NoBrowser don't open the browser
#   npm run dev / npm test do the same
#
# First run: creates backend\.venv, installs the packages and creates backend\.env with a random
# gateway token (type the same token into the app: Gateway mode -> Gateway token).
param([switch]$Test, [switch]$NoBrowser)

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
# adb reverse makes the phone's 127.0.0.1:8000 reach this laptop. It is lost whenever the cable is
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
                if (-not ($list -match "tcp:8000")) { & $adb -s $s reverse tcp:8000 tcp:8000 2>$null | Out-Null; "linked $s" }
            }
            Start-Sleep 5
        }
    }
    Say "USB link: watching for phones (adb reverse tcp:8000)."
} else {
    Say "adb not found: the gateway phone cannot reach the laptop over USB. Install Android platform-tools."
}

# ---------------------------------------------------------------- 5. open the dashboard once it answers
if (-not $NoBrowser) {
    Start-Job -ArgumentList $Url -ScriptBlock {
        param($url)
        for ($i = 0; $i -lt 60; $i++) {
            try { Invoke-WebRequest "$url/api/state" -UseBasicParsing -TimeoutSec 1 | Out-Null; Start-Process $url; return } catch { Start-Sleep -Milliseconds 500 }
        }
    } | Out-Null
}

# ---------------------------------------------------------------- 6. the backend (Ctrl+C to stop)
Say "Starting the backend. Press Ctrl+C to stop."
try {
    & $Py -u (Join-Path $Backend "server.py")
} finally {
    if ($usbJob) { Stop-Job $usbJob -ErrorAction SilentlyContinue; Remove-Job $usbJob -Force -ErrorAction SilentlyContinue }
    Get-Job | Where-Object { $_.State -ne "Running" } | Remove-Job -Force -ErrorAction SilentlyContinue
}
