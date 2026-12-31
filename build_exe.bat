@echo off
chcp 65001 >nul
cd /d %~dp0
echo Installing dependencies...
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (echo Install failed. Check Python/pip. & pause & exit /b 1)

echo Building QiZuo (onedir, fast startup)...
python -m PyInstaller --onedir --windowed --noconfirm --icon "%~dp0app.ico" --add-data "%~dp0app.ico;." --exclude-module numpy --exclude-module PIL._avif --distpath dist --workpath build\work --specpath build QiZuo.pyw
if errorlevel 1 (echo Build failed. & pause & exit /b 1)

copy /y dist\QiZuo\QiZuo.exe QiZuo.exe >nul
if exist _internal rmdir /s /q _internal
xcopy /E /I /Y dist\QiZuo\_internal _internal >nul

echo Done: QiZuo.exe (+ _internal\) is ready in this folder.
echo For a single-file release exe: replace --onedir with --onefile (slower startup).
pause
