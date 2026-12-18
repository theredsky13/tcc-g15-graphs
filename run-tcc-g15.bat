@echo off
rem Starts Thermal Control Center for Dell G15 as administrator: one UAC prompt, no console window.
rem Keep this file in the tcc-g15-master folder, next to the "src" folder.
cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (set "PY=pythonw") else (set "PY=python")

powershell -NoProfile -Command "Start-Process -FilePath '%PY%' -ArgumentList 'src\tcc-g15.py' -WorkingDirectory '%~dp0' -Verb RunAs"
if errorlevel 1 (
    echo Could not start the app. Is Python installed and on PATH?
    pause
)
