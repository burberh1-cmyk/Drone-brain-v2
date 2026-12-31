@echo off
title Drone port scan
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python code\drone_port_scan.py) else (py -3 code\drone_port_scan.py)
pause
