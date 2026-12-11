@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv-windows\Scripts\python.exe" goto missing
".venv-windows\Scripts\python.exe" -X utf8 start_all.py %*
if errorlevel 1 goto failed
exit /b 0
:missing
echo First, double-click setup-windows.cmd in this project folder.
pause
exit /b 1
:failed
echo Flowguide stopped with an error. See the message above.
pause
exit /b 1
