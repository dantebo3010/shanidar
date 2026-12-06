# Stop everything scripts\start.ps1 started. Tailscale serve config is left in place (harmless when
# nothing listens on port 8000); remove it with: tailscale serve --https=443 off
$root = Split-Path $PSScriptRoot -Parent
$pidFile = Join-Path $root 'data\pids.json'
if (-not (Test-Path $pidFile)) { Write-Host 'Nothing to stop (no data\pids.json).'; return }
$pids = Get-Content $pidFile -Raw | ConvertFrom-Json
foreach ($p in $pids.PSObject.Properties) {
    $proc = Get-Process -Id $p.Value -ErrorAction SilentlyContinue
    if ($proc -and $proc.Path -like "*python*") { Stop-Process -Id $p.Value -Force; Write-Host "stopped $($p.Name) (pid $($p.Value))" }
}
# job containers started by our workers
docker ps -q --filter 'name=shanidar-job-' 2>$null | ForEach-Object { docker rm -f $_ | Out-Null; Write-Host "removed job container $_" }
Remove-Item $pidFile
