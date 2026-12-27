# Auto-sync D:\Detroit-AI to GitHub.
# Every $IntervalSec seconds: if anything changed (respecting .gitignore), commit and push.
# Run hidden:  powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "D:\Detroit-AI\auto-sync.ps1"
param([int]$IntervalSec = 30)

$ErrorActionPreference = 'Continue'
$repo = $PSScriptRoot
$log  = Join-Path $repo 'auto-sync.log'
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
Set-Location $repo

# Single instance only
$mutex = New-Object System.Threading.Mutex($false, 'Global\DetroitAI-AutoSync')
if (-not $mutex.WaitOne(0)) { exit }

function Write-Log($msg) {
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path $log -Value $line -Encoding UTF8
    # keep the log small
    if ((Get-Item $log).Length -gt 1MB) { Get-Content $log -Tail 500 | Set-Content $log -Encoding UTF8 }
}

Write-Log "auto-sync started (every $IntervalSec s)"
while ($true) {
    try {
        $changes = git status --porcelain
        if ($changes) {
            git add -A 2>$null
            $n = @($changes).Count
            git commit -q -m ("auto-sync: {0} file(s) @ {1}" -f $n, (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) 2>$null
            Write-Log "committed $n change(s)"
        }
        # push anything not yet on GitHub (also retries earlier failed pushes)
        $ahead = git rev-list --count '@{u}..HEAD' 2>$null
        if ($ahead -and [int]$ahead -gt 0) {
            git push -q origin main 2>$null
            if ($LASTEXITCODE -eq 0) { Write-Log "pushed $ahead commit(s)" } else { Write-Log "push failed (will retry)" }
        }
    } catch { Write-Log "error: $_" }
    Start-Sleep -Seconds $IntervalSec
}
