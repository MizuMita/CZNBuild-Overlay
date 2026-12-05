@echo off
rem Installe les dependances Python de l'overlay CZN (a lancer une seule fois).
cd /d "%~dp0"
python --version
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Installation failed. Check that Python 3.10+ is installed.
  pause
  exit /b 1
)
echo.
echo Dependencies installed.
echo Next step: python -m czn_overlay import ^<cznmetadecks.com code or link^>
pause
