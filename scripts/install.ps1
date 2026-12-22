# Install Shanidar's command line on this Windows PC, for you only (no administrator rights, no git):
#
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/peshawa65/shanidar/master/scripts/install.ps1 | iex"
#
# It installs uv first if it's missing (a program that installs Python programs, from astral.sh, into your user folder).
# Remove it again: uv tool uninstall shanidar
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$source = if ($env:SHANIDAR_SOURCE) { $env:SHANIDAR_SOURCE } else { 'https://github.com/peshawa65/shanidar/archive/refs/heads/master.zip' }
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    Write-Host 'Installing uv (from https://astral.sh/uv) into your user folder...'
    & powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
    $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (-not (Test-Path $uv)) { throw 'uv could not be installed. See https://docs.astral.sh/uv/' }
}
Write-Host 'Installing Shanidar...'
& $uv tool install --quiet --force --refresh-package shanidar --python 3.12 "shanidar @ $source"
if ($LASTEXITCODE -ne 0) { throw 'Installing Shanidar failed (see above).' }
if (-not $env:SHANIDAR_NO_PATH) { & $uv tool update-shell 2>$null | Out-Null }
$bin = (& $uv tool dir --bin).Trim()
Write-Host ''
Write-Host "Shanidar is installed in $bin" -ForegroundColor Green
Write-Host 'Open a NEW terminal, then for example:'
Write-Host '  shanidar pull gemma3:4b      download an AI model (3.3 GB, plus up to 0.7 GB for the engine)'
Write-Host '  shanidar run gemma3:4b       chat with it, on this PC only'
