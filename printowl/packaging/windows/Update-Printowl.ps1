# Requires Windows PowerShell 5.1 and an existing PrintowlServer installation.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $process = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Verb RunAs -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File', ('"{0}"' -f $PSCommandPath)) `
        -Wait -PassThru
    exit $process.ExitCode
}

$taskName = 'PrintowlServer'
$taskPath = '\'
$root = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'printowl'
$app = Join-Path $root 'app'
$python = Join-Path $root 'runtime\python.exe'
$runner = Join-Path $root 'run_printowl.py'
$stage = Join-Path $root 'upgrade-stage'
$previous = Join-Path $stage 'previous-app'
$restartOld = Join-Path $stage 'was-running'
$healthUri = 'http://127.0.0.1:8765/healthz'
$lock = $null
$result = 0

function Assert-RegularPath([string] $Path, [string] $PathType) {
    if (-not (Test-Path -LiteralPath $Path -PathType $PathType) -or
        ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected an existing printowl $PathType at $Path."
    }
}

function Get-PrintowlTask {
    Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath
}

function Test-PrivateListener {
    [bool](Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort 8770 -ErrorAction SilentlyContinue)
}

function Get-Health {
    try { Invoke-RestMethod -Uri $healthUri -TimeoutSec 2 -MaximumRedirection 0 } catch { $null }
}

function Stop-PrintowlServer {
    if ((Get-PrintowlTask).State -eq 'Running') {
        Stop-ScheduledTask -TaskName $taskName -TaskPath $taskPath
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        if ((Get-PrintowlTask).State -eq 'Ready' -and -not (Get-NetTCPConnection -State Listen `
            -LocalPort 8765,8770 -ErrorAction SilentlyContinue)) { return }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'The printowl task or an existing listener did not stop.'
}

function Start-PrintowlServer([string] $ExpectedRelease = '') {
    if ((Get-PrintowlTask).State -ne 'Running') {
        Start-ScheduledTask -TaskName $taskName -TaskPath $taskPath
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(35)
    do {
        $health = Get-Health
        if ($health.ok -eq $true -and (!$ExpectedRelease -or $health.release -ceq $ExpectedRelease) -and
            (Get-PrintowlTask).State -eq 'Running' -and (Test-PrivateListener)) { return }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'The printowl health or private relay check did not pass.'
}

function Restore-PrintowlApp {
    if (Test-Path -LiteralPath $previous) {
        Assert-RegularPath $previous 'Container'
        Stop-PrintowlServer
        if (Test-Path -LiteralPath $app) {
            Assert-RegularPath $app 'Container'
            [IO.Directory]::Move($app, (Join-Path $stage ('failed-app-' + [Guid]::NewGuid().ToString('N'))))
        }
        [IO.Directory]::Move($previous, $app)
    }
    if ((Test-Path -LiteralPath $restartOld) -and (Get-PrintowlTask).State -ne 'Running') {
        Start-PrintowlServer
    }
}

function Expand-VerifiedWheel([string] $Wheel, [string] $Destination, [string] $Version) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $prefix = [regex]::Escape("printowl-$Version.dist-info")
    $allowed = '^(?:print_guardian\.py|guardian/[A-Za-z0-9_]+\.py|guardian/fixtures/(?:mock/[A-Za-z0-9_.-]+\.json|replay/microsd-sample\.json|ui/pictogram\.svg)|' +
        $prefix + '/(?:METADATA|WHEEL|entry_points\.txt|top_level\.txt|RECORD))$'
    $entries = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $zip = [IO.Compression.ZipFile]::OpenRead($Wheel)
    try {
        $total = 0
        if ($zip.Entries.Count -gt 200) { throw 'Unexpected number of files in the update.' }
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -cnotmatch $allowed -or !$entries.Add($entry.FullName) -or $entry.Length -gt 4194304) {
                throw 'The update contains an unexpected file.'
            }
            $total += $entry.Length
            if ($total -gt 8388608) { throw 'The update payload is too large.' }
        }
    } finally {
        $zip.Dispose()
    }
    [IO.Compression.ZipFile]::ExtractToDirectory($Wheel, $Destination)
}

try {
    Assert-RegularPath $root 'Container'
    $task = Get-PrintowlTask
    if ($task.State -notin @('Running', 'Ready') -or @($task.Actions).Count -ne 1 -or
        $task.Actions[0].Execute -ne $python -or $task.Actions[0].WorkingDirectory -ne $root -or
        $task.Actions[0].Arguments -ne ('"{0}"' -f $runner)) {
        throw 'The scheduled task does not match the original printowl installation.'
    }
    Assert-RegularPath (Join-Path $root 'runtime') 'Container'
    Assert-RegularPath $python 'Leaf'
    Assert-RegularPath $runner 'Leaf'

    $lockPath = Join-Path $root 'upgrade.lock'
    if (Test-Path -LiteralPath $lockPath) { Assert-RegularPath $lockPath 'Leaf' }
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
    if (Test-Path -LiteralPath $stage) {
        Assert-RegularPath $stage 'Container'
        Restore-PrintowlApp
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
    Assert-RegularPath $app 'Container'

    $manifestPath = Join-Path $PSScriptRoot 'update-manifest.json'
    Assert-RegularPath $manifestPath 'Leaf'
    if ((Get-Item -LiteralPath $manifestPath).Length -gt 4096) { throw 'The update manifest is too large.' }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    $version = [string]$manifest.release
    $wheelName = "printowl-$version-py3-none-any.whl"
    if ($version -notmatch '\A[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\z' -or
        $manifest.wheel -cne $wheelName -or [string]$manifest.sha256 -notmatch '\A[0-9A-Fa-f]{64}\z') {
        throw 'The update manifest is invalid.'
    }
    $installedHealth = Get-Health
    if ($installedHealth.ok -eq $true -and $installedHealth.release -ceq $version -and (Test-PrivateListener)) {
        Write-Host "printowl $version is already running."
        exit 0
    }
    if ($installedHealth.release -match '\A[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\z' -and
        [version]$installedHealth.release -gt [version]$version) {
        throw 'The running printowl release is newer than this update.'
    }

    $sourceWheel = Join-Path $PSScriptRoot $wheelName
    Assert-RegularPath $sourceWheel 'Leaf'
    if ((Get-Item -LiteralPath $sourceWheel).Length -gt 4194304) { throw 'The update wheel is too large.' }
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    try {
        $wheel = Join-Path $stage 'payload.whl'
        Copy-Item -LiteralPath $sourceWheel -Destination $wheel
        if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $manifest.sha256) {
            throw 'The update wheel does not match its SHA-256 digest.'
        }
        $candidate = Join-Path $stage 'candidate-app'
        Expand-VerifiedWheel $wheel $candidate $version
        $probe = Join-Path $stage 'preflight.py'
        $probeCode = @'
from pathlib import Path
import sys
candidate = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(candidate))
from guardian import __version__
from guardian.server import serve
from guardian.store import Store
if __version__ != sys.argv[2] or not Path(sys.modules['guardian'].__file__).is_relative_to(candidate):
    raise SystemExit('The staged printowl release did not match.')
Store(':memory:').close()
'@
        [IO.File]::WriteAllText($probe, $probeCode, [Text.UTF8Encoding]::new($false))
        & $python -B $probe $candidate $version
        if ($LASTEXITCODE -ne 0) { throw 'The staged app failed the existing Python runtime check.' }

        if ((Get-PrintowlTask).State -eq 'Running') { [IO.File]::WriteAllText($restartOld, '') }
        Stop-PrintowlServer
        [IO.Directory]::Move($app, $previous)
        [IO.Directory]::Move($candidate, $app)
        Start-PrintowlServer $version
        $backup = Join-Path $root ('app-backup-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '-' +
            [Guid]::NewGuid().ToString('N').Substring(0, 8))
        [IO.Directory]::Move($previous, $backup)
        Write-Host "printowl $version is running. Previous app files: $backup"
        Write-Host 'Use the same private address in the iPhone app.'
    } catch {
        $updateError = $_.Exception.Message
        try {
            Restore-PrintowlApp
        } catch {
            throw "Automatic recovery could not finish. Keep $stage and reopen this updater after checking the PrintowlServer task."
        }
        throw $updateError
    }
    Remove-Item -LiteralPath $stage -Recurse -Force
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    $result = 1
} finally {
    if ($lock) { $lock.Dispose() }
}
exit $result
