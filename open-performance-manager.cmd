@echo off
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\open-manager.ps1"
if errorlevel 1 pause
