@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1
if %ERRORLEVEL%==0 (
    py -3 "%~dp0downscale_1_tile.py" %*
) else (
    python "%~dp0downscale_1_tile.py" %*
)
echo.
pause
