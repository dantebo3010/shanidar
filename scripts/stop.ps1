# Stop everything scripts\start.ps1 started. Tailscale serve config is left in place (harmless when
# nothing listens on port 8000); remove it with: tailscale serve --https=443 off
#
# Only processes that are provably ours are stopped: same PID AND same start time as recorded by start.ps1
# (see pidfile.ps1). Entries left from before a reboot, or from an older launcher, are never acted on.
param(
    [string]$PidFile = (Join-Path (Split-Path $PSScriptRoot -Parent) 'data\pids.json'),
    [switch]$KeepContainers   # tests: don't touch Docker containers
)
. (Join-Path $PSScriptRoot 'pidfile.ps1')

if (-not (Test-Path $PidFile)) { Write-Host 'Nothing to stop (no data\pids.json).'; return }
$entries = Read-PidFile $PidFile
$stale = @()
foreach ($e in $entries) {
    switch ($e.Status) {
        'ours' {
            Stop-Process -Id $e.Pid -Force -ErrorAction SilentlyContinue
            Write-Host "stopped $($e.Name) (pid $($e.Pid))"
        }
        'unverified' {
            Write-Host "pids.json has no start time for $($e.Name) (pid $($e.Pid), older format): not stopped. If it is still running, stop it from Task Manager."
        }
        'unreadable' { Write-Host "pids.json could not be read ($($e.Detail)); nothing was stopped." }
        default { $stale += "$($e.Name) (pid $($e.Pid))" }   # gone, or the PID now belongs to another program
    }
}
if ($stale.Count) { Write-Host "pids.json was stale (left from before a restart?): ignored and cleared: $($stale -join ', ')" }

if (-not $KeepContainers) {
    # job containers started by our workers
    $dockerUp = $false
    try { $dockerUp = [bool](& docker version --format '{{.Server.Version}}' 2>$null) } catch { }
    if ($dockerUp) {
        # only those of the workers start.ps1 starts: this PC may also be a worker in someone else's group
        $root = Split-Path $PSScriptRoot -Parent
        $py = Join-Path $root '.venv\Scripts\python.exe'
        Push-Location $root
        foreach ($homeArgs in @(@(), @('--home', 'data\cpu-worker'))) {
            $tag = (& $py -m shanidar.worker.agent @homeArgs --print-tag) 2>$null
            if ($tag -match '^[0-9a-f]{12}$') {
                docker ps -aq --filter "label=shanidar.worker=$tag" 2>$null | ForEach-Object { docker rm -f $_ | Out-Null; Write-Host "removed job container $_" }
            }
        }
        Pop-Location
    }
}
Remove-Item $PidFile -ErrorAction SilentlyContinue
