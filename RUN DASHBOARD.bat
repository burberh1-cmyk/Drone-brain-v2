@echo off
title Drone dashboard
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python code\agent_dash.py) else (py -3 code\agent_dash.py)
pause
