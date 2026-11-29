@echo off
rem Build HidFilter.sys with WDK. Run from "Developer Command Prompt for VS 2022" as admin.
setlocal
set ROOT=%~dp0
if not exist "%ROOT%build" mkdir "%ROOT%build"

rem Locate WDK tools (inf2cat, signtool) - newest 10.x SDK/WDK bin folder
set WDK_BIN=
for /f "delims=" %%d in ('dir /b /ad /o-n "C:\Program Files (x86)\Windows Kits\10\bin\10.*" 2^>nul') do if not defined WDK_BIN set WDK_BIN=C:\Program Files (x86)\Windows Kits\10\bin\%%d\x64
if defined WDK_BIN set PATH=%WDK_BIN%;%PATH%
echo Using WDK tools from: %WDK_BIN%
where inf2cat >nul 2>&1 || echo WARNING: inf2cat still not found

echo [1/4] Generating test certificate...
powershell -NoProfile -Command "$c = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq 'CN=HapticBridge Test' } | Select-Object -First 1; if (-not $c) { $c = New-SelfSignedCertificate -Subject 'CN=HapticBridge Test' -Type CodeSigningCert -CertStoreLocation Cert:\CurrentUser\My -KeyUsage DigitalSignature -NotAfter (Get-Date).AddYears(3) }; Write-Host $c.Thumbprint"

echo [2/4] Building driver...
msbuild "%ROOT%HidFilter.vcxproj" /p:Configuration=Release /p:Platform=x64 /t:Build /v:minimal
if errorlevel 1 goto :fail

echo [3/4] Inf2Cat...
inf2cat /driver:"%ROOT%inf" /os:10_X64 /verbose
if errorlevel 1 goto :fail

echo [4/4] Signing...
set THUMB=
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq 'CN=HapticBridge Test' } | Select-Object -First 1).Thumbprint"') do set THUMB=%%i
if "%THUMB%"=="" goto :fail
signtool sign /fd SHA256 /sha1 %THUMB% /tr http://timestamp.digicert.com /td SHA256 "%ROOT%build\HidFilter.sys"
if errorlevel 1 goto :fail
signtool sign /fd SHA256 /sha1 %THUMB% /tr http://timestamp.digicert.com /td SHA256 "%ROOT%inf\HidFilter.cat"

echo.
echo DONE. Output: %ROOT%build\HidFilter.sys
echo Install: pnputil /add-driver "%ROOT%inf\HidFilter.inf" /install
echo Test signing: bcdedit /set testsigning on  (then reboot)
exit /b 0

:fail
echo BUILD FAILED
exit /b 1
