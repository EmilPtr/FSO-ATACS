@echo off
rem Push-to-talk voice driver. Start it before or during a mission.
cd /d "%~dp0"
".venv\Scripts\python.exe" ptt.py %*
pause
