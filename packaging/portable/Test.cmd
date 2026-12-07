@echo off
rem Test mode: short intervals, its own data, nothing is installed. Closing this window stops it.
rem This file stays ASCII only: cmd.exe garbles Cyrillic. Texts for the user are in README.txt.
setlocal
if not exist "%~dp0python\python.exe" goto unpacked
echo Test mode is running (a tray icon appears).
echo First break lock in about 2 minutes, the report at 3, the night lock from minute 4 to 6.
echo Leave any lock: Ctrl+Shift+F12 (on a laptop maybe with Fn). Stop the test: close this window.
echo.
pushd "%~dp0"
"python\python.exe" -m app --test
popd
exit /b 0

:unpacked
echo Extract the whole archive first: right-click the .zip, "Extract All...", then run Test.cmd from the new folder.
echo Snachala raspakuyte arhiv tselikom: pravyj klik po zip, "Izvlech vse...", zatem zapustite Test.cmd iz novoj papki.
echo.
pause
exit /b 1
