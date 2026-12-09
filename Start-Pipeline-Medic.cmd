@echo off
cd /d "%~dp0"
echo Open http://localhost:8000 in your browser. Press Ctrl+C here to stop.
py -3 -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
start "" http://localhost:8000
py -3 server.py
if errorlevel 1 pause
