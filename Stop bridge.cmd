@echo off
rem Stop the bridge: only the pythonw process that runs feeder_multi.py, plus its ff_pad helpers.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*feeder_multi.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
powershell -NoProfile -Command "Get-Process ff_pad -ErrorAction SilentlyContinue | Stop-Process -Force"
echo Bridge stopped.
