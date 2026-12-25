@echo off
cd /d "%~dp0"
if not exist "setup\windows\setup.ps1" goto alone
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\windows\setup.ps1"
pause
exit /b

:alone
echo Setup.cmd works only in Freefall's top folder, with the other files around it.
echo If you opened it inside the zip: right-click the zip, choose Extract All, and
echo open Setup.cmd in the folder that makes.
pause
exit /b 1
