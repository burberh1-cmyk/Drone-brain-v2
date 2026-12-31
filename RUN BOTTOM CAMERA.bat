@echo off
title Bottom camera test
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python code\drone_camera_switch.py) else (py -3 code\drone_camera_switch.py)
pause
