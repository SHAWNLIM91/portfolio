# Requires Windows PowerShell 5.1 and an installed printowl server.
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open Windows PowerShell as administrator and run this installer there.'
}

$root = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'printowl'
$data = Join-Path $root 'data'
$runtime = Join-Path $root 'ollama'
$archive = Join-Path $env:USERPROFILE 'Downloads\printowl-ollama-0.40.21-amd64.zip'
$expectedSha = 'FA72024C5EFEA1161A595D09838E045F2A100FEB8AB0C01F4D5B3C9D92C64130'
$taskName = 'PrintowlVision'
$model = 'qwen3.5:9b-q4_K_M'
$ollamaUrl = 'http://127.0.0.1:11434'
$dashboard = 'http://127.0.0.1:8765'

if (-not (Get-ScheduledTask -TaskName 'PrintowlServer' -ErrorAction SilentlyContinue) -or
    -not (Test-Path -LiteralPath $data -PathType Container)) {
    throw 'Install and start the printowl Windows server first.'
}
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue

if (-not $existing) {
    if (Test-Path -LiteralPath $runtime) { throw "An Ollama folder already exists at $runtime." }
    if (Get-NetTCPConnection -State Listen -LocalPort 11434 -ErrorAction SilentlyContinue) {
        throw 'Port 11434 is already in use. Close that Ollama instance before installing the startup task.'
    }
    if (-not (Test-Path -LiteralPath $archive -PathType Leaf)) {
        throw "Download the official Ollama ZIP to $archive first."
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expectedSha) {
        throw 'The Ollama ZIP hash does not match the official Windows package.'
    }
    $stage = Join-Path $root ('ollama-stage-' + [Guid]::NewGuid().ToString('N'))
    $moved = $false
    try {
        Unblock-File -LiteralPath $archive
        Write-Host 'Extracting the verified Windows Ollama package.'
        Expand-Archive -LiteralPath $archive -DestinationPath $stage
        $executables = @(Get-ChildItem -LiteralPath $stage -Filter 'ollama.exe' -File -Recurse)
        if ($executables.Count -ne 1) { throw 'The Ollama executable layout did not match the Windows package.' }
        $relativeExe = $executables[0].FullName.Substring($stage.Length + 1)
        $execPath = Join-Path $runtime $relativeExe
        $modelPath = Join-Path $data 'ollama-models'
        $startup = @"
@echo off
setlocal
set "OLLAMA_HOST=127.0.0.1:11434"
set "OLLAMA_MODELS=%~dp0..\data\ollama-models"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_VULKAN=0"
set "CUDA_VISIBLE_DEVICES=-1"
set "ROCR_VISIBLE_DEVICES=-1"
set "HIP_VISIBLE_DEVICES=-1"
set "OLLAMA_NUM_PARALLEL=1"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_CONTEXT_LENGTH=4096"
"%~dp0$relativeExe" serve > "%~dp0..\data\ollama.log" 2>&1
exit /b %errorlevel%
"@
        [IO.File]::WriteAllText((Join-Path $stage 'Start-Ollama.cmd'), $startup, [Text.Encoding]::ASCII)
        [IO.Directory]::Move($stage, $runtime)
        $moved = $true
        New-Item -ItemType Directory -Path $modelPath -Force | Out-Null

        $launcher = Join-Path $runtime 'Start-Ollama.cmd'
        $workingDirectory = Split-Path -Parent $execPath
        $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\cmd.exe" `
            -Argument ('/d /s /c ""{0}""' -f $launcher) -WorkingDirectory $workingDirectory
        $service = [Security.Principal.SecurityIdentifier]::new('S-1-5-19').Translate([Security.Principal.NTAccount]).Value
        $taskUser = New-ScheduledTaskPrincipal -UserId $service -LogonType ServiceAccount -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 3 -RestartInterval ([TimeSpan]::FromMinutes(1))
        Register-ScheduledTask -TaskName $taskName -Action $action -Principal $taskUser `
            -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings `
            -Description 'Run the local Ollama Vision server for printowl.' | Out-Null
    } catch {
        if ($moved) {
            Remove-Item -LiteralPath $runtime -Recurse -Force
        }
        throw
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
}

if ((Get-ScheduledTask -TaskName $taskName).State -ne 'Running') {
    Start-ScheduledTask -TaskName $taskName
}
$ready = $false
for ($attempt = 0; $attempt -lt 20; $attempt++) {
    try {
        $version = Invoke-RestMethod -Uri "$ollamaUrl/api/version" -TimeoutSec 2
        $ready = [bool]$version.version
        if ($ready) { break }
    } catch {
        Start-Sleep -Seconds 1
    }
}
if (-not $ready) { throw "Ollama did not start. See $data\ollama.log." }
Write-Host "Local Ollama $($version.version) ready."

$ollama = @(Get-ChildItem -LiteralPath $runtime -Filter 'ollama.exe' -File -Recurse)
if ($ollama.Count -ne 1) { throw 'The installed Ollama executable could not be located.' }
$oldOllamaHost = $env:OLLAMA_HOST
try {
    $env:OLLAMA_HOST = '127.0.0.1:11434'
    Write-Host "Downloading the local model $model. This step can take several minutes."
    $pull = Start-Process -FilePath $ollama[0].FullName -ArgumentList @('pull', $model) -NoNewWindow -Wait -PassThru
    if ($pull.ExitCode -ne 0) { throw 'The model download did not finish. Run this installer again to retry.' }
} finally {
    $env:OLLAMA_HOST = $oldOllamaHost
}
$metadata = Invoke-RestMethod -Uri "$ollamaUrl/api/show" -Method Post -ContentType 'application/json' `
    -Body (@{model = $model} | ConvertTo-Json) -TimeoutSec 15
if ($metadata.details.format -ne 'gguf' -or 'vision' -notin $metadata.capabilities -or
    $metadata.remote_model -or $metadata.remote_host) {
    throw 'Ollama did not report the expected local Vision model.'
}
Write-Host "Local Vision model ready: $model"

$camera = Invoke-RestMethod -Uri "$dashboard/api/camera" -TimeoutSec 5
if ($camera.fresh -and -not $camera.vision.busy) {
    $oldMessage = $camera.vision.message
    $elapsed = [Diagnostics.Stopwatch]::StartNew()
    & curl.exe -fsS -o NUL --max-time 5 -H "Origin: $dashboard" `
        --data 'scenario=lan&view=print' "$dashboard/camera/vision"
    if ($LASTEXITCODE -eq 0) {
        Write-Host 'Testing one current P1S frame locally.'
        while ($elapsed.Elapsed.TotalSeconds -lt 195) {
            Start-Sleep -Seconds 2
            $camera = Invoke-RestMethod -Uri "$dashboard/api/camera" -TimeoutSec 5
            if (-not $camera.vision.busy -and $camera.vision.message -and $camera.vision.message -ne $oldMessage) {
                Write-Host ("Vision result ({0:N0} seconds): {1}" -f $elapsed.Elapsed.TotalSeconds, $camera.vision.message)
                break
            }
        }
    }
}
Write-Host 'PrintowlVision is set to start with Windows.'
