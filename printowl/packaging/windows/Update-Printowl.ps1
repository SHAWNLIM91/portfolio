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
$pushPayloadName = 'printowl-push-cp314-win_amd64.zip'
$pushDigestName = "$pushPayloadName.sha256"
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

function Initialize-PrintowlVideos([string] $Candidate) {
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $profile = [Environment]::GetFolderPath('UserProfile')
    $cloud = $desktop -notlike "$profile\*" -or $desktop -match '(?i)OneDrive|Dropbox|iCloud|Google Drive'
    if (!$cloud) {
        $cloud = [bool]((Get-Item -LiteralPath $desktop).Attributes -band [IO.FileAttributes]::ReparsePoint)
    }
    # No writes to a synchronised desktop. Use a local directory in that case.
    $parent = if ($cloud) { $local } else { $desktop }
    $path = Join-Path $parent 'Printowl Videos'
    $old = Join-Path $app 'recording-path.txt'
    if (Test-Path -LiteralPath $path) {
        if (!(Test-Path -LiteralPath $old -PathType Leaf) -or [IO.File]::ReadAllText($old) -ne $path) {
            $path += ' ' + [Guid]::NewGuid().ToString('N').Substring(0,8)
        }
    }
    if (!(Test-Path -LiteralPath $path)) {
        # Only the new user video folder. Never change an existing directory's ACL.
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetAccessRuleProtection($true,$false)
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
        foreach ($sid in @($identity.User, [Security.Principal.SecurityIdentifier]::new('S-1-5-19'))) {
            $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
                $sid, 'Modify', $inherit, 'None', 'Allow'))
        }
        [IO.Directory]::CreateDirectory($path, $acl) | Out-Null
    }
    Assert-RegularPath $path 'Container'
    [IO.File]::WriteAllText((Join-Path $Candidate 'recording-path.txt'), $path, [Text.UTF8Encoding]::new($false))
    Write-Host "Local Printowl Videos: $path"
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

function Expand-AllowedArchive([string] $Archive, [string] $Destination, [string] $Allowed,
                               [int] $MaxFiles, [long] $MaxEntryBytes, [long] $MaxTotalBytes) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $entries = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $total = [long]0
        if ($zip.Entries.Count -gt $MaxFiles) { throw 'Unexpected number of files in the update.' }
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -cnotmatch $Allowed -or !$entries.Add($entry.FullName) -or $entry.Length -gt $MaxEntryBytes) {
                throw 'The update contains an unexpected file.'
            }
            $total += $entry.Length
            if ($total -gt $MaxTotalBytes) { throw 'The update payload is too large.' }
        }
    } finally {
        $zip.Dispose()
    }
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Destination)
}

function Expand-VerifiedWheel([string] $Wheel, [string] $Destination, [string] $Version) {
    $prefix = [regex]::Escape("printowl-$Version.dist-info")
    $allowed = '^(?:print_guardian\.py|guardian/[A-Za-z0-9_]+\.py|guardian/pwa/[a-z0-9-]+\.(?:css|html|js|png|webmanifest)|guardian/fixtures/(?:mock/[A-Za-z0-9_.-]+\.json|replay/microsd-sample\.json|ui/pictogram\.svg)|' +
        $prefix + '/(?:METADATA|WHEEL|entry_points\.txt|top_level\.txt|RECORD))$'
    Expand-AllowedArchive $Wheel $Destination $allowed 200 4194304 8388608
}

function Expand-VerifiedPush([string] $Source, [string] $Destination, [string] $Digest) {
    Assert-RegularPath $Source 'Leaf'
    if ((Get-Item -LiteralPath $Source).Length -gt 16777216) { throw 'The push payload is too large.' }
    $archive = Join-Path $Destination $pushPayloadName
    Copy-Item -LiteralPath $Source -Destination $archive
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Digest) {
        throw 'The push payload does not match its SHA-256 digest.'
    }
    $modules = '(?:anyio|certifi|cffi|cryptography|h11|h2|hpack|httpcore|httpx|hyperframe|idna|pycparser|typing_extensions)'
    $segment = '[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?'
    $allowed = '\A(?:typing_extensions\.py|_cffi_backend\.cp314-win_amd64\.pyd|cryptography/hazmat/bindings/_rust\.pyd|' +
        $modules + '/(?:' + $segment + '/)*' + $segment + '\.(?:py|pyi|typed|pem|h|cfg|md|txt)|' +
        $modules + '-[0-9.]+\.dist-info/(?:INSTALLER|METADATA|RECORD|REQUESTED|WHEEL|entry_points\.txt|top_level\.txt|(?:licenses/)?LICENSE(?:\.[A-Za-z]+)?|sboms/' + $segment + '\.json))\z'
    $ble = '\A(?:winrt/_winrt\.cp314-win_amd64\.pyd|(?:bleak|winrt)/(?:' + $segment + '/)*' + $segment +
        '\.(?:py|pyi|typed|pywinrt)|(?:bleak|winrt_[a-z_]+)-[0-9.!]+\.dist-info/(?:METADATA|WHEEL|licenses/LICENSE(?:\.txt)?))\z'
    Expand-AllowedArchive $archive $Destination ($allowed + '|' + $ble) 1200 16777216 33554432
    [IO.File]::WriteAllText((Join-Path $Destination $pushDigestName), $Digest, [Text.Encoding]::ASCII)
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
    $installedPush = Join-Path $app $pushPayloadName
    $installedPushDigest = Join-Path $app $pushDigestName
    $previousDigest = $null
    if ((Test-Path -LiteralPath $installedPush) -or (Test-Path -LiteralPath $installedPushDigest)) {
        Assert-RegularPath $installedPush 'Leaf'
        Assert-RegularPath $installedPushDigest 'Leaf'
        if ((Get-Item -LiteralPath $installedPushDigest).Length -ne 64) { throw 'The installed push digest is invalid.' }
        $previousDigest = [IO.File]::ReadAllText($installedPushDigest)
        if ($previousDigest -notmatch '\A[0-9A-Fa-f]{64}\z') { throw 'The installed push digest is invalid.' }
    }
    $pushSource = $null
    $pushDigest = $previousDigest
    if ($manifest.PSObject.Properties.Name -contains 'push_sha256') {
        if ($manifest.push_sha256 -isnot [string] -or $manifest.push_sha256 -notmatch '\A[0-9A-Fa-f]{64}\z') {
            throw 'The push payload digest is invalid.'
        }
        $pushDigest = $manifest.push_sha256
        $pushSource = Join-Path $PSScriptRoot $pushPayloadName
    } elseif ($previousDigest) {
        $pushSource = $installedPush
    }
    $installedHealth = Get-Health
    if ($installedHealth.ok -eq $true -and $installedHealth.release -ceq $version -and
        $pushDigest -eq $previousDigest -and (Test-PrivateListener)) {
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
        if ($manifest.PSObject.Properties.Name -contains 'vision_sha256') {
            $vision = Join-Path $PSScriptRoot 'vision.zip'
            Assert-RegularPath $vision 'Leaf'
            $digest = [string]$manifest.vision_sha256
            if ($digest -notmatch '\A[0-9A-Fa-f]{64}\z' -or (Get-FileHash -LiteralPath $vision -Algorithm SHA256).Hash -ne $digest) {
                throw 'Vision package verification failed.'
            }
            $allowedVision = '\A(?:obico\.onnx|(?:cv2|numpy|numpy\.libs|(?:numpy|opencv_python_headless)-[0-9.]+\.dist-info)/(?:[A-Za-z0-9_][-A-Za-z0-9_.]*/)*[A-Za-z0-9_][-A-Za-z0-9_.]*)\z'
            Expand-AllowedArchive $vision $candidate $allowedVision 3000 230686720 524288000
        }
        $probeMode = 'core'
        if ($pushSource) {
            Expand-VerifiedPush $pushSource $candidate $pushDigest
            $probeMode = 'push'
        }
        $probe = Join-Path $stage 'preflight.py'
        $probeCode = @'
from pathlib import Path
import sys
candidate = Path(sys.argv[1]).resolve()
old_app = Path(sys.argv[3]).resolve()
sys.path[:] = [str(candidate)] + [entry for entry in sys.path if Path(entry).resolve() != old_app]
from guardian import __version__
from guardian.server import serve
from guardian.web_app import asset
from guardian.store import Store
if __version__ != sys.argv[2] or not Path(sys.modules['guardian'].__file__).is_relative_to(candidate):
    raise SystemExit('The staged printowl release did not match.')
Store(':memory:').close()
if (candidate / 'obico.onnx').exists():
    from guardian.fast_vision import Detector
    detector = Detector(candidate / 'obico.onnx')
    if not 0 <= detector.score(detector.np.zeros((416, 416, 3), dtype='uint8')) <= 1:
        raise SystemExit('Vision preflight failed.')
    print('OpenCV and Obico CPU model OK')
asset('/app/sw.js')  # Reads and validates the presence of every home-screen asset.
if sys.argv[4] == 'push':
    if (candidate / 'bleak').is_dir():
        from bleak import BleakScanner
        from winrt.windows.devices.bluetooth.advertisement import BluetoothLEAdvertisementWatcher
    import sysconfig
    if sys.version_info[:2] != (3, 14) or sysconfig.get_platform() != 'win-amd64':
        raise SystemExit('The staged push libraries require Windows CPython 3.14 x64.')
    from guardian.native_push import supported
    import _cffi_backend
    import h2
    import httpx
    from cryptography.hazmat.bindings import _rust
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    if not supported() or not all(Path(module.__file__).resolve().is_relative_to(candidate)
                                  for module in (_cffi_backend, h2, httpx, _rust)):
        raise SystemExit('The staged push libraries did not load from the update.')
    with httpx.Client(http1=False, http2=True, trust_env=False):
        key = ec.generate_private_key(ec.SECP256R1())
        algorithm = ec.ECDSA(hashes.SHA256())
        sample = b'printowl push package preflight'
        key.public_key().verify(key.sign(sample, algorithm), sample, algorithm)
'@
        [IO.File]::WriteAllText($probe, $probeCode, [Text.UTF8Encoding]::new($false))
        & $python -B $probe $candidate $version $app $probeMode
        if ($LASTEXITCODE -ne 0) { throw 'The staged app failed the existing Python runtime check.' }

        if ((Get-PrintowlTask).State -eq 'Running') { [IO.File]::WriteAllText($restartOld, '') }
        if (Test-Path -LiteralPath (Join-Path $candidate 'guardian\recording.py')) {
            Initialize-PrintowlVideos $candidate
        }
        Stop-PrintowlServer
        [IO.Directory]::Move($app, $previous)
        [IO.Directory]::Move($candidate, $app)
        Start-PrintowlServer $version
        $backup = Join-Path $root ('app-backup-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '-' +
            [Guid]::NewGuid().ToString('N').Substring(0, 8))
        [IO.Directory]::Move($previous, $backup)
        Write-Host "printowl $version is running. Previous app files: $backup"
        Write-Host 'Open your private printowl address with /app/ in Safari and choose Add to Home Screen.'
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
