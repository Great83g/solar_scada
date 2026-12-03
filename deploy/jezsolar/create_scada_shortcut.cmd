@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0open_scada.ps1" -CreateShortcut
