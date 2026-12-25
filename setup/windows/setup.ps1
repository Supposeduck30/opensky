# Sets up Freefall in this folder. Asks for no keys and installs nothing system-wide.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location -LiteralPath $root

function Fail($why) { Write-Host ""; Write-Host "Stopped: $why" -ForegroundColor Red; exit 1 }

# Is this command (a program, then what to pass it) a 64-bit Python 3.12 or 3.13?
# Speech has no parts for other versions. Python answers with one word and not
# with its path: PowerShell would garble a path like C:\Users\Jose with an accent.
function Test-Python($command) {
    $ErrorActionPreference = "Continue"
    $more = @($command | Select-Object -Skip 1)
    $ask = "import sys; print('fits' if sys.version_info[:2] in ((3, 12), (3, 13)) and sys.maxsize > 2**32 else 'no')"
    try { return @(& @($command)[0] @more -c $ask 2>$null) -contains "fits" } catch { return $false }
}

Write-Host "1/4  Python"
# Some parts have long names, and Windows stops at 260 letters for a whole path.
if ($root.Length -gt 110) { Fail "the way to this folder is too long for Windows: $root. Move the Freefall folder, for example into $env:USERPROFILE, and run Setup there." }
$venv = ".venv\Scripts\python.exe"
if (-not (Test-Python @($venv))) {
    # The py launcher comes only with some installs, and a Python installed a
    # moment ago may not be on PATH yet, so look in its usual folders too.
    $python = $null
    foreach ($try in @("py", "-3.12"), @("py", "-3.13"), @("python"),
        @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"), @("$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"),
        @("$env:ProgramFiles\Python312\python.exe"), @("$env:ProgramFiles\Python313\python.exe")) {
        if (Test-Python $try) { $python = $try; break }
    }
    if (-not $python) { Fail "Python 3.12 or 3.13 is missing. Install it with:  winget install Python.Python.3.12   then run Setup again." }
    $more = @($python | Select-Object -Skip 1)
    & $python[0] @more -m venv --clear .venv
    if ($LASTEXITCODE) { Fail "could not make .venv in $root. Close Freefall if it is open. The folder must be one you may write to, for example in $env:USERPROFILE, not in Program Files." }
}

Write-Host "2/4  Freefall and its parts (a few minutes the first time)"
& .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -e ".[voice,local-stt,words]"
if ($LASTEXITCODE) {
    # Reading words off the screen is only for apps that do not name their buttons: go on without it.
    & .venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -e ".[voice,local-stt]"
}
if ($LASTEXITCODE) { Fail "pip could not install the parts; its message is above. Close Freefall if it is open, then run Setup again." }

Write-Host "3/4  Settings"
# USERPROFILE is where Freefall looks. PowerShell's own HOME can be a network drive on a work computer.
$folder = Join-Path $env:USERPROFILE ".config\freefall"
$config = Join-Path $folder "config.toml"
if (Test-Path -LiteralPath $config) {
    Write-Host "     kept your $config"
    & .venv\Scripts\python.exe setup/new_settings.py $config setup/windows/config.toml
} else {
    New-Item -ItemType Directory -Force $folder | Out-Null
    Copy-Item "setup\windows\config.toml" -Destination $config
    Write-Host "     wrote $config"
}

Write-Host "4/4  Speech model (large download, stays on this computer)"
& .venv\Scripts\python.exe -m freefall.cli speech-model install parakeet:v3
if ($LASTEXITCODE) { Write-Host "     not installed: voice will not work yet, typing will" -ForegroundColor Yellow }

# Optional: speech on an NVIDIA graphics card. Whatever goes wrong here, speech stays on the processor.
$card = $null
try { $card = & nvidia-smi --query-gpu=name --format=csv,noheader; if ($LASTEXITCODE) { $card = $null } } catch { $card = $null }
if ($card) {
    Write-Host "     $($card | Select-Object -First 1): adding the parts for speech on it (3 GB the first time, can take a while)"
    try { & .venv\Scripts\python.exe setup\windows\gpu_speech.py } catch { Write-Host "     Speech stays on the processor: $_" }
}

Write-Host ""
Write-Host "Checking Codex"
& .venv\Scripts\python.exe -c "from freefall.providers import chatgpt; p = chatgpt.find_codex(); print('     found', p) if p else print('     not found')"
Write-Host "If Codex was not found:  npm install -g @openai/codex"
Write-Host "Then sign in once with:  codex login"
Write-Host ""
Write-Host "Done. Try 'Freefall (dry run).cmd' first: it shows what it would do and never touches the mouse."
