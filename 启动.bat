@echo off
setlocal
title Kingsman
rem 统一入口: 只用 engine\kingsman.exe 这一份, 避免根目录旧包被误点
cd /d "%~dp0"
if not exist "engine\kingsman.exe" (
  echo Cannot find engine\kingsman.exe
  echo Put this .bat next to the engine folder.
  pause
  exit /b 1
)
echo Starting engine\kingsman.exe ...
start "" "engine\kingsman.exe"
exit /b 0