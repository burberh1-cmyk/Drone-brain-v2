@echo off
title Drone setup (needs your NORMAL Wi-Fi)
cd /d "%~dp0code"
where py >nul 2>nul
if errorlevel 1 (set P=python) else (set P=py -3)
%P% -m pip install --upgrade opencv-python numpy uv
%P% -c "import drone_eyes, drone_skills; print(); print('FLYING PARTS OK')"
if errorlevel 1 goto bad
cd /d "%~dp0"
echo.
echo Setting up the 3D map maker. This downloads about 150 MB the first time.
if not exist "mapper\Scripts\python.exe" %P% -m uv venv --python 3.13 mapper
%P% -m uv pip install --python "mapper\Scripts\python.exe" pycolmap scipy opencv-python-headless numpy
"mapper\Scripts\python.exe" -c "import pycolmap, cv2, scipy; print(); print('SETUP WORKED. You can close this.')"
if errorlevel 1 goto bad
pause
exit /b
:bad
echo.
echo SOMETHING DID NOT INSTALL. Read the red text above, then try again.
pause
