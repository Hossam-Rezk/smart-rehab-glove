@echo off
REM Guided test: finds which part of the flex sensor circuit is faulty.
setlocal
cd /d "%~dp0"
title Smart Rehab Glove - flex sensor test
call "%~dp0scripts\setup_env.bat"
if errorlevel 1 goto :end
"%VENV_PY%" scripts\test_flex_hardware.py
REM Start the normal glove program again.
"%VENV_PY%" -m mpremote connect auto reset >nul 2>&1
:end
echo.
pause
