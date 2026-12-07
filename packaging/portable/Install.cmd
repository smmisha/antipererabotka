@echo off
rem Double-click: turns autostart on and starts the app. All the work is done by setup\Install.ps1.
rem This file stays ASCII only: cmd.exe garbles Cyrillic. Texts for the user are in README.txt and Install.ps1.
setlocal
if not exist "%~dp0setup\Install.ps1" goto unpacked
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\Install.ps1" %*
set "code=%errorlevel%"
echo.
pause
exit /b %code%

:unpacked
echo Extract the whole archive first: right-click the .zip, "Extract All...", then run Install.cmd from the new folder.
echo Snachala raspakuyte arhiv tselikom: pravyj klik po zip, "Izvlech vse...", zatem zapustite Install.cmd iz novoj papki.
echo.
pause
exit /b 1
