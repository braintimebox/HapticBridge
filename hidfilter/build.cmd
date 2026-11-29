@echo off
rem Build HidFilter.sys with WDK. Run from "Developer Command Prompt for VS 2022" as admin.
setlocal
set ROOT=%~dp0
if not exist "%ROOT%build" mkdir "%ROOT%build"

rem Locate inf2cat and signtool anywhere under the Windows Kits tree
set INF2CAT=
set SIGNTOOL=
for /f "delims=" %%f in ('dir /b /s "C:\Program Files (x86)\Windows Kits\10\inf2cat.exe" 2^>nul') do if not defined INF2CAT set INF2CAT=%%f
for /f "delims=" %%f in ('dir /b /s "C:\Program Files (x86)\Windows Kits\10\signtool.exe" 2^>nul') do if not defined SIGNTOOL set SIGNTOOL=%%f
echo inf2cat: %INF2CAT%
echo signtool: %SIGNTOOL%

echo [1/4] Generating test certificate...
powershell -NoProfile -Command "$c = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq 'CN=HapticBridge Test' } | Select-Object -First 1; if (-not $c) { $c = New-SelfSignedCertificate -Subject 'CN=HapticBridge Test' -Type CodeSigningCert -CertStoreLocation Cert:\CurrentUser\My -KeyUsage DigitalSignature -NotAfter (Get-Date).AddYears(3) }; Write-Host $c.Thumbprint"

echo [2/4] Building driver...
msbuild "%ROOT%HidFilter.vcxproj" /p:Configuration=Release /p:Platform=x64 /t:Build /v:minimal
if errorlevel 1 goto :fail

rem MSBuild puts the binary under x64\Release\HidFilter; normalise the location
for /f "delims=" %%f in ('dir /b /s "%ROOT%x64\Release\*.sys" 2^>nul') do copy /y "%%f" "%ROOT%build\HidFilter.sys" >nul
if not exist "%ROOT%build\HidFilter.sys" (echo ERROR: HidFilter.sys not produced & goto :fail)

echo [3/4] Inf2Cat...
if defined INF2CAT (
    "%INF2CAT%" /driver:"%ROOT%inf" /os:10_X64 /verbose
    if errorlevel 1 echo WARNING: inf2cat failed, continuing without catalog
) else (
    echo WARNING: inf2cat not found, skipping catalog
)

echo [4/4] Signing...
set THUMB=
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-ChildItem Cert:\CurrentUser\My ^| Where-Object { $_.Subject -eq ''CN=HapticBridge Test'' } ^| Select-Object -First 1).Thumbprint"') do set THUMB=%%i
if "%THUMB%"=="" goto :fail
if not defined SIGNTOOL goto :fail
"%SIGNTOOL%" sign /fd SHA256 /sha1 %THUMB% /tr http://timestamp.digicert.com /td SHA256 "%ROOT%build\HidFilter.sys"
if errorlevel 1 goto :fail
if exist "%ROOT%inf\HidFilter.cat" "%SIGNTOOL%" sign /fd SHA256 /sha1 %THUMB% /tr http://timestamp.digicert.com /td SHA256 "%ROOT%inf\HidFilter.cat"

echo.
echo DONE. Output: %ROOT%build\HidFilter.sys
echo Install: pnputil /add-driver "%ROOT%inf\HidFilter.inf" /install
echo Test signing: bcdedit /set testsigning on  (then reboot)
exit /b 0

:fail
echo BUILD FAILED
exit /b 1
