@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "QiZuo.exe" (
  echo [!] 找不到 QiZuo.exe
  pause
  exit /b 1
)
echo 正在安装每日自动任务（启动时间由程序统一配置）...
"QiZuo.exe" --install-task
echo.
pause
