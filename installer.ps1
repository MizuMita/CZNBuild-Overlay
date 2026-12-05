# Installs the CZN overlay dependencies (Python 3.10+ required).
# Nothing is installed inside the game: the overlay only reads the screen.

$ErrorActionPreference = "Stop"
Write-Host "CZN overlay - installing dependencies" -ForegroundColor Cyan

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host "python not found. Install Python 3.10+ (python.org) and run this script again." -ForegroundColor Red
    exit 1
}
& python --version

& python -m pip install --upgrade pip
& python -m pip install -r requirements.txt

if ($LASTEXITCODE -ne 0) {
    Write-Host "Installation failed." -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "Done. Next steps:" -ForegroundColor Green
Write-Host "  1) python -m czn_overlay import <cznmetadecks.com code or link>"
Write-Host "  2) python -m czn_overlay validate builds\<your deck>.json"
Write-Host "  3) start the game in windowed mode, then: python -m czn_overlay run"
Write-Host "  F12 quits the overlay, F8 hides it, F10 cycles the zone profile." -ForegroundColor Gray
