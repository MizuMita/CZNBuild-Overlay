@echo off
rem Start the CZN overlay on top of the game window (the game must run windowed).
rem Screen reading only: no game memory access, no clicks sent to the game.
cd /d "%~dp0"
if not exist "builds\*.json" (
  echo No deck imported. Open "CZN Decks Interface.bat"
  echo   or run:  python -m czn_overlay import ^<deck code^>
  pause
  exit /b 1
)
echo CZN overlay: F12 quit - F8 show/hide - F9 force rescan - F11 reload deck - F10 cycle zone profile
python -m czn_overlay run
pause
