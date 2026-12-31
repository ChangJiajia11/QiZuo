@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "QiZuo.exe" (
  echo [!] 找不到 QiZuo.exe
  pause
  exit /b 1
)
echo 正在移除每日任务...
"QiZuo.exe" --remove-task
echo.
pause
