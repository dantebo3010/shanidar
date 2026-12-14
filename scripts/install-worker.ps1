# Join this Windows PC to a Shanidar coordinator as a volunteer worker.
#
#   powershell -ExecutionPolicy Bypass -File install-worker.ps1 -Url https://<coordinator> -Code ABCD-EFGH-JKMN
#
# What it does (and doesn't):
#   * checks for uv (Python manager), Ollama (AI models) and Docker (sandboxed jobs) and tells you what is
#     missing - it never installs system software for you;
#   * installs Shanidar into its own folder (default %LOCALAPPDATA%\Shanidar), nothing system-wide;
#   * joins this PC with your one-time code (as an untrusted volunteer) and writes a limits file you can edit;
#   * does NOT start anything automatically at login; it creates start-worker.cmd for you to run.
param(
    [Parameter(Mandatory = $true)][string]$Url,
    [Parameter(Mandatory = $true)][string]$Code,
    [string]$Name = $env:COMPUTERNAME,
    [string]$Source = '',   # default: <Url>/install/shanidar.zip, the exact code the coordinator runs
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Shanidar'),
    [string]$ApiKey = $env:SHANIDAR_API_KEY,   # optional: add this PC to an account you already have
    [string]$WorkerHome = (Join-Path $env:USERPROFILE '.shanidar\worker'),   # this PC's worker settings
    [ValidateSet('ask', 'yes', 'no')][string]$Sandbox = 'ask'   # download the AI sandbox? (asked, never silent)
)
$ErrorActionPreference = 'Stop'

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

Say "Shanidar volunteer setup for '$Name' -> $Url" 'Cyan'

# 1. Requirements -------------------------------------------------------------------------------------------
if (-not (Have 'uv')) {
    Say "uv (the Python installer we use) is not installed. Install it, open a NEW terminal, and run this again:" 'Yellow'
    Say "    winget install --id astral-sh.uv -e        (or see https://docs.astral.sh/uv/)" 'Yellow'
    exit 1
}
$ollama = $false
try { Invoke-WebRequest 'http://127.0.0.1:11434/api/version' -UseBasicParsing -TimeoutSec 3 | Out-Null; $ollama = $true } catch { }
if ($ollama) { Say "  Ollama: running (this PC can answer AI chat/embedding jobs)" 'Green' }
elseif (Have 'ollama') { Say "  Ollama: installed but not running - start it from the Start menu to offer AI jobs" 'Yellow' }
else { Say "  Ollama: not installed - optional; without it this PC only takes non-AI jobs. Get it at https://ollama.com" 'Yellow' }
$docker = $false
if (Have 'docker') { try { $docker = [bool](& docker version --format '{{.Server.Version}}' 2>$null) } catch { } }
if ($docker) { Say "  Docker: running (this PC can take sandboxed batch jobs)" 'Green' }
else { Say "  Docker: not running - optional; without it this PC takes no batch jobs. https://docs.docker.com/desktop/" 'Yellow' }
try { Invoke-WebRequest "$($Url.TrimEnd('/'))/health" -UseBasicParsing -TimeoutSec 10 | Out-Null; Say "  Coordinator: reachable" 'Green' }
catch { Say "Cannot reach $Url ($($_.Exception.Message)). Check the address (and Tailscale, if your group uses it)." 'Red'; exit 1 }

# 2. Install into its own folder ----------------------------------------------------------------------------
if (Test-Path (Join-Path $WorkerHome 'worker.json')) {
    Say "This PC already has worker settings in $WorkerHome. Run 'shanidar worker leave' first, or pass -WorkerHome <another folder>." 'Red'; exit 1
}
if (-not $Source) { $Source = "$($Url.TrimEnd('/'))/install/shanidar.zip" }
$venv = Join-Path $InstallDir 'venv'
$py = Join-Path $venv 'Scripts\python.exe'
New-Item -ItemType Directory -Force $InstallDir | Out-Null
Say "Installing Shanidar into $InstallDir (uv may download its own Python 3.12 into its cache)..."
& uv venv $venv --python 3.12 --quiet
if ($LASTEXITCODE -ne 0) { Say 'Creating the Python environment failed (see above).' 'Red'; exit 1 }
& uv pip install --python $py --quiet $Source
if ($LASTEXITCODE -ne 0) { Say "Installing from $Source failed (see above)." 'Red'; exit 1 }

# 3. Owner limits (first, so the very first capabilities sent already respect them), then join ----------------
$home_ = $WorkerHome
& $py -c "import psutil; from pathlib import Path; from shanidar.worker.limits import write_default; print(write_default(Path(r'$home_'), psutil.cpu_count(logical=False) or 1, psutil.virtual_memory().total / 2**30))" | Out-Null
$joinArgs = @('-m', 'shanidar.worker.agent', '--url', $Url, '--join', $Code, '--name', $Name, '--home', $home_, '--register-only')
if ($ApiKey) { $joinArgs += @('--api-key', $ApiKey) }
& $py @joinArgs
if ($LASTEXITCODE -ne 0) { Say 'Joining failed (see the message above). Ask for a new code if yours expired.' 'Red'; exit 1 }

# 4. Start script -------------------------------------------------------------------------------------------
$start = Join-Path $InstallDir 'start-worker.cmd'
Set-Content -Encoding ascii $start "@echo off`r`n`"$py`" -m shanidar.worker.agent --url $Url --home ""$home_"" --auto-pause`r`n"
$cli = Join-Path $venv 'Scripts\shanidar.exe'

# 5. The AI sandbox: other people's AI jobs only ever run inside it ------------------------------------------
$state = $null
try { $state = (& $cli sandbox status --json 2>$null) | ConvertFrom-Json } catch { }
Say ''
if ($state -and $state.missing -eq 'image') {
    $gb = '{0:N1}' -f ($state.image_mb / 1024)
    Say "AI jobs from other people run on this PC only inside an AI sandbox: llama.cpp in a locked container in" 'Cyan'
    Say "Docker's virtual machine, with no network and the model read-only. Nothing is kept afterwards." 'Cyan'
    Say "It needs a one-time download of about $gb GB ($($state.backend) version). Without it this PC still helps with" 'Cyan'
    Say "other work, but takes no AI chats from others." 'Cyan'
    $answer = $Sandbox
    if ($answer -eq 'ask') {
        if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
            $answer = if ((Read-Host "Download the AI sandbox now (about $gb GB)? [y/N]") -match '^(y|yes)$') { 'yes' } else { 'no' }
        } else { $answer = 'no' }
    }
    if ($answer -eq 'yes') {
        & $cli sandbox pull
        if ($LASTEXITCODE -eq 0) { & $cli sandbox check }
    } else {
        Say "Skipped. You can do it any time: `"$cli`" sandbox pull" 'Yellow'
    }
} elseif ($state -and $state.missing -eq 'vm') {
    Say "This PC takes no AI jobs from other people: $($state.reason)." 'Yellow'
} elseif ($state -and $state.missing -eq 'docker') {
    Say "To take AI jobs from other people later, start Docker Desktop and run: `"$cli`" sandbox pull" 'Yellow'
}
if ($state -and -not $state.models) {
    Say "To answer AI questions, download a model, e.g.: `"$cli`" pull gemma3:4b   (3.3 GB)" 'Yellow'
}

Say ''
Say 'Done. This PC has joined as a volunteer.' 'Green'
Say "  Start sharing:   $start      (keep that window open; close it to stop)"
Say "  Your limits:     $home_\limits.json   (CPUs, RAM, GPU on/off, hours - edits apply within seconds)"
Say "  Status / pause:  `"$cli`" worker status --home `"$home_`"     (also: pause, resume; says if it takes AI jobs)"
Say "  Leave for good:  `"$cli`" worker leave --home `"$home_`"      (deregisters this PC and deletes its local data)"
Say "  What runs here and what we can see: $($Url.TrimEnd('/'))/install/guide.md"
