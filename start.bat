@echo off
cd /d "%~dp0"
set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PYEXE%" (
  "%PYEXE%" bot.py
) else (
  py bot.py
)
pause
