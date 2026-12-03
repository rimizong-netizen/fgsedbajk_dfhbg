@echo off
setlocal
cd /d "%~dp0"
title Mob Labeler

if not exist ".venv\Scripts\python.exe" goto nopy
if not exist "tools\mob_label.py" goto nopy

echo Starting mob labeler ...
".venv\Scripts\python.exe" -X utf8 tools\mob_label.py
set RC=%ERRORLEVEL%
if not "%RC%"=="0" (
  echo.
  echo Exit code: %RC%
  echo Send the red text above to the developer.
)
echo.
pause
exit /b 0

:nopy
echo Cannot find .venv\Scripts\python.exe or tools\mob_label.py
echo Please make sure this .bat sits in the engine folder.
echo.
pause
exit /b 1