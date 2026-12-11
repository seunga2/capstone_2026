@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
py -3.13 -c "import sys" >nul 2>&1
if errorlevel 1 goto fallback
py -3.13 -X utf8 windows_setup.py
goto done
:fallback
python -X utf8 windows_setup.py
:done
if errorlevel 1 goto failed
echo Setup completed. Next: double-click start-windows.cmd
pause
exit /b 0
:failed
echo Setup failed. Install 64-bit Python 3.13 and check the error above.
pause
exit /b 1
