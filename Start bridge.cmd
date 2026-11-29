@echo off
rem Start the pad bridge without any window.
cd /d "%~dp0"
start "" "%~dp0runtime\pythonw.exe" "%~dp0feeder_multi.py"
