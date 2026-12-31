@echo off
title Drone motor test - PROPELLERS OFF
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python code\drone_motor_test.py) else (py -3 code\drone_motor_test.py)
pause
