# Requires Windows PowerShell 5.1.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $launch = @{
        FilePath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        Verb = 'RunAs'
        ArgumentList = @('-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File', ('"{0}"' -f $PSCommandPath))
        Wait = $true
        PassThru = $true
    }
    $process = Start-Process @launch
    exit $process.ExitCode
}

$taskName = 'PrintowlServer'
$serviceSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-19')
$adminSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$installRoot = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'printowl'
$dataRoot = Join-Path $installRoot 'data'
$configRoot = Join-Path $installRoot 'config'
$tailscale = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$utf8 = [Text.UTF8Encoding]::new($false)
$created = $false
$registered = $false
$result = 0

function Get-PrintowlDirectoryAcl([Security.AccessControl.FileSystemRights] $serviceRights) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner($adminSid)
    $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    foreach ($sid in @($adminSid, $systemSid)) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', $inherit, 'None', 'Allow'))
    }
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $serviceSid, $serviceRights, $inherit, 'None', 'Allow'))
    return $acl
}

function Get-TailscaleJson([string[]] $Command) {
    $output = & $tailscale @Command
    if ($LASTEXITCODE -ne 0) { throw 'Tailscale could not read its configuration.' }
    return (($output -join [Environment]::NewLine) | ConvertFrom-Json)
}

try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw '64-bit Windows is required.' }
    if (-not (Test-Path -LiteralPath $tailscale -PathType Leaf)) { throw 'Install Tailscale and sign in first.' }
    if ((Test-Path -LiteralPath $installRoot) -or (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue)) {
        throw "A printowl installation or task already exists at $installRoot. Check it in Task Scheduler."
    }
    if (Get-NetTCPConnection -State Listen -LocalPort 8765,8770 -ErrorAction SilentlyContinue) {
        throw 'Port 8765 or 8770 already has a listener. Check that service before installing.'
    }

    $status = Get-TailscaleJson @('status', '--json')
    if ($status.BackendState -ne 'Running' -or $status.Self.Tags) {
        throw 'Connect this Windows machine to your own Tailscale account first.'
    }
    $dns = ([string]$status.Self.DNSName).TrimEnd('.')
    $owner = [string]$status.User.PSObject.Properties[[string]$status.Self.UserID].Value.LoginName
    if ($dns -notmatch '^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9-]*\.ts\.net$' -or
        $owner -notmatch '^[!-~]{1,254}$' -or $owner.Contains(',')) {
        throw 'Could not identify the Tailscale DNS name and account.'
    }
    $serveName = "${dns}:8443"
    $currentServe = Get-TailscaleJson @('serve', 'status', '--json')
    if (($currentServe.TCP -and $currentServe.TCP.PSObject.Properties['8443']) -or
        ($currentServe.Web -and $currentServe.Web.PSObject.Properties[$serveName])) {
        throw 'Tailscale Serve already uses port 8443 on this Windows machine.'
    }

    $sourceCA = Join-Path $PSScriptRoot 'printer.cer'
    if (-not (Test-Path -LiteralPath $sourceCA -PathType Leaf)) {
        $sourceCA = Join-Path $env:ProgramFiles 'Bambu Studio\resources\cert\printer.cer'
    }
    if (-not (Test-Path -LiteralPath $sourceCA -PathType Leaf)) {
        throw 'The Bambu Studio printer.cer is required.'
    }
    $preset = Join-Path $PSScriptRoot 'printer-preset.json'
    if (Test-Path -LiteralPath $preset -PathType Leaf) {
        $printer = Get-Content -LiteralPath $preset -Raw | ConvertFrom-Json
    } else {
        $printer = @{host = Read-Host 'P1S local IP address'; serial = Read-Host 'P1S serial number'}
    }
    if ([string]$printer.host -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or
        [string]$printer.serial -notmatch '^[A-Za-z0-9]{6,40}$') {
        throw 'The P1S IP address or serial number has an invalid format.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'runtime\python.exe') -PathType Leaf)) {
        throw 'Extract the entire printowl-windows ZIP before running this installer.'
    }

    $secureCode = Read-Host 'P1S LAN Access Code' -AsSecureString
    Add-Type -AssemblyName System.Security
    $codePointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureCode)
    try {
        $code = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($codePointer)
        if ($code -notmatch '^[!-~]{1,64}$') { throw 'The LAN Access Code must be entered without spaces.' }
        $plain = $utf8.GetBytes($code)
        try {
            $protected = [Security.Cryptography.ProtectedData]::Protect(
                $plain, $null, [Security.Cryptography.DataProtectionScope]::LocalMachine)
        } finally {
            [Array]::Clear($plain, 0, $plain.Length)
        }
    } finally {
        Remove-Variable code -ErrorAction SilentlyContinue
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($codePointer)
        $secureCode.Dispose()
    }

    [IO.Directory]::CreateDirectory($installRoot, (Get-PrintowlDirectoryAcl ReadAndExecute)) | Out-Null
    $created = $true
    [IO.Directory]::CreateDirectory($configRoot, (Get-PrintowlDirectoryAcl ReadAndExecute)) | Out-Null
    [IO.Directory]::CreateDirectory($dataRoot, (Get-PrintowlDirectoryAcl Modify)) | Out-Null
    foreach ($entry in @('runtime', 'app', 'run_printowl.py')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $entry) -Destination $installRoot -Recurse
    }
    Copy-Item -LiteralPath $sourceCA -Destination (Join-Path $configRoot 'printer.cer')
    $weather = Join-Path $PSScriptRoot 'weather-location.json'
    if (Test-Path -LiteralPath $weather -PathType Leaf) {
        Copy-Item -LiteralPath $weather -Destination $configRoot
    }
    [IO.File]::WriteAllBytes((Join-Path $configRoot 'access-code.dpapi'), $protected)
    $settings = @{
        host = [string]$printer.host
        serial = [string]$printer.serial
        remote = @{owner = $owner; hostname = $serveName; port = 8770}
    } | ConvertTo-Json -Depth 3
    [IO.File]::WriteAllText((Join-Path $configRoot 'settings.json'), $settings, $utf8)

    $python = Join-Path $installRoot 'runtime\python.exe'
    $runner = Join-Path $installRoot 'run_printowl.py'
    $action = New-ScheduledTaskAction -Execute $python -Argument ('"{0}"' -f $runner) -WorkingDirectory $installRoot
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $service = $serviceSid.Translate([Security.Principal.NTAccount]).Value
    $taskUser = New-ScheduledTaskPrincipal -UserId $service -LogonType ServiceAccount -RunLevel Limited
    $taskSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 -RestartInterval ([TimeSpan]::FromMinutes(1))
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $taskUser `
        -Settings $taskSettings -Description 'Receive P1S status and camera on this PC.' | Out-Null
    $registered = $true
    Start-ScheduledTask -TaskName $taskName

    $started = $false
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        try {
            Invoke-RestMethod -TimeoutSec 2 -Uri 'http://127.0.0.1:8765/api/camera' | Out-Null
            $started = $true
            break
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if (-not $started) { throw "The task was registered. Check $dataRoot\server.log before continuing." }
    Write-Host 'Local printowl is running. Open http://127.0.0.1:8765/?view=print'
    if (-not (Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort 8770 -ErrorAction SilentlyContinue)) {
        throw "Local printowl works. Check the private listener in $dataRoot\server.log before configuring Serve."
    }

    & $tailscale set --unattended=true
    if ($LASTEXITCODE -ne 0) { throw 'Local printowl works. Enable Tailscale Run unattended and retry Serve.' }
    & $tailscale serve --bg --https=8443 http://127.0.0.1:8770
    if ($LASTEXITCODE -ne 0) { throw 'Local printowl works. Tailscale Serve setup still needs attention.' }
    Write-Host "Private printowl address: https://$serveName/"
    Write-Host 'Check that the P1S camera and status update here before changing your iPhone address.'
} catch {
    if ($created -and -not $registered) {
        Remove-Item -LiteralPath $installRoot -Recurse -Force
    }
    Write-Host $_.Exception.Message -ForegroundColor Red
    $result = 1
} finally {
    [void](Read-Host 'Press Enter to close this installer')
}
exit $result
