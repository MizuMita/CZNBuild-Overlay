# Start the CZN overlay on top of the game window.
# Reads the game on screen only: no game memory access, no clicks sent to the game.

$ErrorActionPreference = "Stop"
Set-Location -Path (Split-Path -Parent $PSCommandPath)

$decks = @(Get-ChildItem -Path "builds" -Filter "*.json" -ErrorAction SilentlyContinue)
if ($decks.Count -eq 0) {
    Write-Host "No deck imported in builds\." -ForegroundColor Yellow
    Write-Host "Open 'CZN Decks Interface.bat' or run: python -m czn_overlay import <deck code>"
    exit 1
}

Write-Host "Decks available: $(($decks | ForEach-Object { $_.BaseName }) -join ', ')" -ForegroundColor Gray
Write-Host "CZN overlay: F12 quit | F8 show/hide | F9 force rescan | F11 reload deck | F10 cycle zone profile" -ForegroundColor Cyan
& python -m czn_overlay run
