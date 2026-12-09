@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0refresh.ps1"
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Update not confirmed. Check the message above.
pause
exit /b %rc%
