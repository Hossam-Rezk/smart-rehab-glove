@echo off
REM ============================================================
REM  Smart Rehabilitation Glove - one-click Pico setup
REM  Double-click this file with the Pico plugged in by USB.
REM  It installs the tools, asks for Wi-Fi (optional) and copies
REM  the glove program to the Pico.
REM ============================================================
setlocal
cd /d "%~dp0"
title Smart Rehab Glove - Pico setup

echo.
echo === Smart Rehabilitation Glove : Pico setup ===
echo.

echo [1/4] Preparing Python...
call "%~dp0scripts\setup_env.bat"
if errorlevel 1 goto :fail

echo [2/4] Looking for the Pico... (close Thonny and any browser tab connected to the glove)
"%VENV_PY%" -m mpremote connect auto exec "import sys; print('Found:', sys.implementation._machine)"
if errorlevel 1 (
  echo.
  echo [X] No Pico with MicroPython was found.
  echo     1. Close Thonny, and disconnect the glove on the website ^(or close that tab^).
  echo     2. Check the USB cable ^(it must be a DATA cable^).
  echo     3. If the Pico is new or erased, install MicroPython first:
  echo        hold the BOOTSEL button, plug in the USB cable, release the button,
  echo        then copy the Pico 2 W .uf2 file from
  echo        https://micropython.org/download/RPI_PICO2_W/  onto the RP2350 drive.
  echo     Then run this file again.
  goto :fail
)

echo [3/4] Wi-Fi settings...
"%VENV_PY%" scripts\wifi_setup.py
if errorlevel 2 (
  echo     Using USB only.
  "%VENV_PY%" -m mpremote connect auto rm :wifi_config.py >nul 2>&1
) else (
  "%VENV_PY%" -m mpremote connect auto cp pico\wifi_config.py :wifi_config.py + cp pico\config.py :config.py + cp pico\relay.py :relay.py
  echo     Testing the Wi-Fi and the cloud relay ^(up to 25 seconds^)...
  "%VENV_PY%" -m mpremote connect auto run scripts\wifi_check.py
)

echo [4/4] Copying the glove program to the Pico...
"%VENV_PY%" -m mpremote connect auto cp pico\config.py :config.py + cp pico\relay.py :relay.py + cp pico\main.py :main.py + reset
if errorlevel 1 (
  echo [X] Copying failed. Unplug the Pico, plug it back in, and try again.
  goto :fail
)

echo.
echo === Done! The Pico is ready. ===
echo You should hear one short beep from the glove.
echo Now double-click start.bat to open the website, then press Connect
echo under "USB cable" ^(or under "Wi-Fi" with the pairing code shown above^).
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
