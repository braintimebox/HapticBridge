<#
.SYNOPSIS
    HapticBridge installer. Run as Administrator.

.DESCRIPTION
    Installs ViGEmBus (virtual XInput bus), the HidFilter driver (hides physical pads),
    registers the autostart task and starts the bridge.

.PARAMETER NoDriver    Skip HidFilter installation
.PARAMETER NoViGEmBus  Skip ViGEmBus installation
.PARAMETER NoTask      Skip Task Scheduler registration
.PARAMETER Uninstall   Remove task, driver and running bridge
#>

param(
    [switch]$NoDriver,
    [switch]$NoViGEmBus,
    [switch]$NoTask,
    [switch]$Uninstall,
    [string]$BridgeRoot = "D:\Tools\_bb-pad-bridge-portable"
)

function Ok   { param($m) Write-Host "  [OK]   $m" -ForegroundColor Green }
function Warn { param($m) Write-Host "  [WARN] $m" -ForegroundColor Yellow }
function Err  { param($m) Write-Host "  [ERR]  $m" -ForegroundColor Red }
function Info { param($m) Write-Host "  $m" -ForegroundColor Cyan }

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Err "Run PowerShell as Administrator."; exit 1 }

$BridgeRoot = [IO.Path]::GetFullPath($BridgeRoot)
if (-not (Test-Path $BridgeRoot)) { Err "Folder not found: $BridgeRoot"; exit 1 }
Set-Location $BridgeRoot

function Stop-Bridge {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like '*feeder_multi*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-Process ff_pad -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

if ($Uninstall) {
    Write-Host "`n=== HapticBridge: uninstall ===" -ForegroundColor Cyan
    Stop-Bridge; Ok "bridge stopped"
    schtasks /Delete /TN "HapticBridge" /F 2>$null | Out-Null; Ok "task removed"
    $svc = Get-Service HidFilter -ErrorAction SilentlyContinue
    if ($svc) {
        Stop-Service HidFilter -Force -ErrorAction SilentlyContinue
        sc.exe delete HidFilter | Out-Null
        Ok "HidFilter service removed"
    }
    Write-Host "`nDone. Reboot recommended." -ForegroundColor Green
    exit 0
}

Write-Host "`n=== HapticBridge: install ===" -ForegroundColor Cyan
Info "folder: $BridgeRoot"

# 1. ViGEmBus
if (-not $NoViGEmBus) {
    Write-Host "`n[1/5] ViGEmBus"
    if (Get-Service ViGEmBus -ErrorAction SilentlyContinue) {
        Ok "already installed"
    } elseif (Test-Path (Join-Path $BridgeRoot "ViGEmBus_setup.exe")) {
        $p = Start-Process -FilePath (Join-Path $BridgeRoot "ViGEmBus_setup.exe") -ArgumentList "/quiet","/norestart" -Wait -PassThru
        if ($p.ExitCode -in 0,3010) { Ok "installed" } else { Warn "exit code $($p.ExitCode)" }
    } else { Warn "ViGEmBus_setup.exe not found - install manually" }
}

# 2. HidFilter driver
if (-not $NoDriver) {
    Write-Host "`n[2/5] HidFilter driver"
    $inf  = Join-Path $BridgeRoot "hidfilter\inf\HidFilter.inf"
    $sys  = Join-Path $BridgeRoot "hidfilter\build\HidFilter.sys"
    if (Get-Service HidFilter -ErrorAction SilentlyContinue) {
        Ok "already installed"
    } elseif ((Test-Path $inf) -and (Test-Path $sys)) {
        pnputil /add-driver $inf /install | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Ok "installed"
            if (-not (bcdedit /enum | Select-String "testsigning\s+On")) {
                Warn "test signing is off; run: bcdedit /set testsigning on  (then reboot)"
            }
        } else { Warn "pnputil failed with code $LASTEXITCODE" }
    } else {
        Warn "driver binary missing - build it (hidfilter\build.cmd or GitHub Actions)"
        Info "expected: $sys"
    }
}

# 3. Autostart task
if (-not $NoTask) {
    Write-Host "`n[3/5] Autostart task"
    $xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>HapticBridge pad bridge</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><Delay>PT30S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>$env:USERNAME</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>$BridgeRoot\runtime\pythonw.exe</Command>
    <Arguments>$BridgeRoot\feeder_multi.py</Arguments>
    <WorkingDirectory>$BridgeRoot</WorkingDirectory>
  </Exec></Actions>
</Task>
"@
    $tmp = Join-Path $env:TEMP "HapticBridge-task.xml"
    $xml | Set-Content -Path $tmp -Encoding Unicode
    schtasks /Create /TN "HapticBridge" /XML $tmp /F | Out-Null
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    if ($LASTEXITCODE -eq 0) { Ok "task registered" } else { Warn "task registration failed" }
}

# 4. Pad inventory
Write-Host "`n[4/5] Physical pads"
& (Join-Path $BridgeRoot "ff_pad.exe") list 2>&1 | ForEach-Object { Info $_ }

# 5. Start bridge
Write-Host "`n[5/5] Bridge"
Stop-Bridge
Start-Process -FilePath (Join-Path $BridgeRoot "runtime\pythonw.exe") `
    -ArgumentList (Join-Path $BridgeRoot "feeder_multi.py") `
    -WorkingDirectory $BridgeRoot -WindowStyle Hidden
Start-Sleep -Seconds 6
$proc = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like '*feeder_multi*' }
if ($proc) { Ok "running (PID $($proc.ProcessId))" } else { Warn "did not start - see feeder.log" }

Write-Host "`n=== done ===" -ForegroundColor Green
Info "log:  $BridgeRoot\feeder.log"
Info "test: 'rumble 255 2000' > pad_cmd.txt"
Info "backup: .\backup_restore.ps1 backup"