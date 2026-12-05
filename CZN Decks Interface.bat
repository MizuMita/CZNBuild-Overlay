@echo off
rem Opens the main window: import decks, settings, start the overlay.
cd /d "%~dp0"
python -m czn_overlay gui
if errorlevel 1 (
  echo.
  echo The interface could not start. Run "1 - Install.bat" or check that Python is installed.
  pause
)
