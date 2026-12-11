# Shared by start.ps1 and stop.ps1 (dot-sourced). data\pids.json records each process this launcher started
# with its PID AND its start time. A PID alone is not proof: after a reboot Windows hands the same numbers to
# unrelated programs. An entry counts as ours only if a process with that PID exists and started at exactly
# the recorded time. Works in Windows PowerShell 5.1 and PowerShell 7.
#
#   format 2: {"format": 2, "procs": {"coordinator": {"pid": 1234, "started": "2026-12-12T03:15:00.1234567Z"}}}
#   format 1 (older launchers): {"coordinator": 1234}  -> read, but never trusted: nothing is stopped on it

function Get-ProcStart([int]$ProcId) {
    # UTC start time as a round-trip string, or $null if the process is gone or we may not see it
    try {
        $p = Get-Process -Id $ProcId -ErrorAction Stop
        return $p.StartTime.ToUniversalTime().ToString('o')
    } catch { return $null }
}

function New-PidEntry([System.Diagnostics.Process]$Proc) {
    $start = Get-ProcStart $Proc.Id
    if (-not $start) { $start = $Proc.StartTime.ToUniversalTime().ToString('o') }
    return [ordered]@{ pid = $Proc.Id; started = $start }
}

function Save-PidFile([string]$Path, $Entries) {
    # $Entries: ordered hashtable name -> New-PidEntry
    $doc = [ordered]@{ format = 2; procs = $Entries }
    $doc | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 $Path
}

function Read-PidFile([string]$Path) {
    # One object per entry: Name, Pid, Status = ours | gone | reused | unverified, and the file's problem if any
    $out = @()
    if (-not (Test-Path $Path)) { return ,$out }
    try { $doc = Get-Content $Path -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop }
    catch { return ,@([pscustomobject]@{ Name = '(file)'; Pid = 0; Status = 'unreadable'; Detail = $_.Exception.Message }) }
    if ($null -eq $doc) { return ,$out }
    $isV2 = ($doc.PSObject.Properties.Name -contains 'format') -and ($doc.format -eq 2)
    if ($isV2) {
        foreach ($e in $doc.procs.PSObject.Properties) {
            $procId = 0
            [void][int]::TryParse([string]$e.Value.pid, [ref]$procId)
            $now = if ($procId -gt 0) { Get-ProcStart $procId } else { $null }
            $status = if (-not $now) { 'gone' } elseif ($now -eq [string]$e.Value.started) { 'ours' } else { 'reused' }
            $out += [pscustomobject]@{ Name = $e.Name; Pid = $procId; Status = $status; Detail = '' }
        }
    } else {
        foreach ($e in $doc.PSObject.Properties) {
            $procId = 0
            [void][int]::TryParse([string]$e.Value, [ref]$procId)
            $out += [pscustomobject]@{ Name = $e.Name; Pid = $procId; Status = 'unverified'; Detail = '' }
        }
    }
    return ,$out
}
