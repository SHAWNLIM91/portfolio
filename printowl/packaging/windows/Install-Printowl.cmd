@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0Install-Printowl.ps1"
if errorlevel 1 pause
