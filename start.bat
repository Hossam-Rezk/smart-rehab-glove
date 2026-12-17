@echo off
REM ============================================================
REM  Smart Rehabilitation Glove - open the website
REM  Double-click this file. The website opens in Chrome or Edge
REM  (the USB cable needs one of them). Nothing has to stay open:
REM  the website runs online, the glove connects to it directly.
REM ============================================================
setlocal
set "SITE=https://smart-rehab-glove-sigma.vercel.app"
title Smart Rehab Glove

echo Opening %SITE% ...
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%SITE%" & goto :done)
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" (start "" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%SITE%" & goto :done)
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (start "" "%LocalAppData%\Google\Chrome\Application\chrome.exe" "%SITE%" & goto :done)
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" "%SITE%" & goto :done)
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" "%SITE%" & goto :done)
REM No Chrome or Edge found: use the default browser.
start "" "%SITE%"

:done
echo.
echo If the USB cable does not work, make sure the page is open in Chrome or Edge.
echo You can close this window.
timeout /t 5 >nul
exit /b 0
