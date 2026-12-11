@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B setup_team.py %*
  goto finished
)
where py >nul 2>nul
if not errorlevel 1 (
  for %%V in (3.13 3.12 3.14) do (
    py -%%V -c "import sys;sys.exit(sys.version_info[:3]==(3,14,1))" >nul 2>nul
    if not errorlevel 1 (
      py -%%V -B setup_team.py %*
      goto finished
    )
  )
)
where python >nul 2>nul
if not errorlevel 1 (
  python -B setup_team.py %*
  goto finished
)
echo Python 3.12 or newer is required. Python 3.13 is recommended.
echo https://www.python.org/downloads/windows/
pause
exit /b 1
:finished
set "QUEUE_EXIT=%errorlevel%"
if not "%QUEUE_EXIT%"=="0" pause
exit /b %QUEUE_EXIT%
