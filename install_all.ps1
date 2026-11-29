<#
.SYNOPSIS
    Полная установка Pad Bridge: ViGEmBus + Task Scheduler + проверка падов
    Запускать от АДМИНИСТРАТОРА (PowerShell -> Run as Administrator)
#>

param(
    [string]$BridgeRoot = "D:\Tools\_bb-pad-bridge-portable"
)

Write-Host "=== Pad Bridge: полная установка ===" -ForegroundColor Cyan
Write-Host "Папка: $BridgeRoot" -ForegroundColor Gray

# 1. ViGEmBus — проверяем, стоит ли уже
Write-Host "`n[1/4] Проверка ViGEmBus..." -ForegroundColor Yellow
$vigemService = Get-Service "ViGEmBus" -ErrorAction SilentlyContinue
$vigemDriver = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\ViGEmBus" -ErrorAction SilentlyContinue

if ($vigemService -or $vigemDriver) {
    Write-Host "    ViGEmBus уже установлен (сервис: $($vigemService.Status))" -ForegroundColor Green
} else {
    Write-Host "    ViGEmBus не найден — устанавливаю..." -ForegroundColor Yellow
    $vigemSetup = Join-Path $BridgeRoot "ViGEmBus_setup.exe"
    if (Test-Path $vigemSetup) {
        $proc = Start-Process -FilePath $vigemSetup -ArgumentList "/quiet", "/norestart" -Wait -PassThru
        if ($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 3010) {
            Write-Host "    ViGEmBus установлен (код $($proc.ExitCode))" -ForegroundColor Green
        } else {
            Write-Warning "    ViGEmBus: код $($proc.ExitCode)"
        }
    } else {
        Write-Warning "    $vigemSetup не найден"
    }
}

# 2. Task Scheduler (автозапуск при входе)
Write-Host "`n[2/4] Регистрация автозапуска (Task Scheduler)..." -ForegroundColor Yellow
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Pad Bridge: physical DirectInput pads -> virtual XInput with vibration</Description>
    <Author>$env:USERNAME</Author>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$env:USERNAME</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$BridgeRoot\runtime\pythonw.exe</Command>
      <Arguments>$BridgeRoot\feeder_multi.py</Arguments>
      <WorkingDirectory>$BridgeRoot</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

$xmlPath = Join-Path $env:TEMP "PadBridge.xml"
$xml | Set-Content -Path $xmlPath -Encoding Unicode
schtasks /Create /TN "PadBridge" /XML $xmlPath /F 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "    Задача PadBridge зарегистрирована" -ForegroundColor Green
} else {
    Write-Warning "    Ошибка регистрации задачи"
}
Remove-Item -Force $xmlPath -ErrorAction SilentlyContinue

# 3. Проверка падов
Write-Host "`n[3/4] Проверка физических падов..." -ForegroundColor Yellow
& "$BridgeRoot\ff_pad.exe" list 2>&1 | ForEach-Object { Write-Host "    $_" }

# 4. Запуск моста сейчас
Write-Host "`n[4/4] Запуск моста..." -ForegroundColor Yellow
$bridgeExe = Join-Path $BridgeRoot "runtime\pythonw.exe"
$bridgeScript = Join-Path $BridgeRoot "feeder_multi.py"
if (Test-Path $bridgeExe -and Test-Path $bridgeScript) {
    Start-Process -FilePath $bridgeExe -ArgumentList $bridgeScript -WorkingDirectory $BridgeRoot -WindowStyle Hidden
    Start-Sleep -Seconds 5
    $proc = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*feeder_multi*" }
    if ($proc) {
        Write-Host "    Мост запущен (PID $($proc.ProcessId))" -ForegroundColor Green
    } else {
        Write-Warning "    Мост не запустился"
    }
} else {
    Write-Warning "    Файлы моста не найдены"
}

Write-Host "`n=== Готово ===" -ForegroundColor Cyan
Write-Host "После перезагрузки мост поднимется сам через 30 сек после входа." -ForegroundColor Gray
Write-Host "Папка с бэкапами: $BridgeRoot\backups" -ForegroundColor Gray
