@echo off
rem Bit2gether (Windows) - opens the dashboard without leaving a console window open
chcp 65001 >nul
cd /d "%~dp0"
set "PYW="
for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%i"
if not defined PYW (
  where python >nul 2>nul || goto nopython
  for /f "delims=" %%i in ('python -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))"') do set "PYW=%%i"
)
if not exist "%PYW%" goto nopython
start "" "%PYW%" -m rig %*
exit /b 0

:nopython
echo ไม่พบ Python - ติดตั้งจาก https://www.python.org/downloads/ แล้วติ๊ก "Add python.exe to PATH"
pause
exit /b 1
