# Builds dist\ClaudeUsageBar\ClaudeUsageBar.exe with PyInstaller.
#
# --onedir, not --onefile: onefile unpacks to a temp folder on every launch,
# which is slower to start and trips far more antivirus heuristics. For an app
# that runs at logon every day, onedir is the better trade.
#
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "== bagimliliklar ==" -ForegroundColor Cyan
python -m pip install --disable-pip-version-check --quiet PySide6 pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install basarisiz" }

Write-Host "== ikon ==" -ForegroundColor Cyan
python tools\make_icon.py

Write-Host "== testler ==" -ForegroundColor Cyan
python -m pytest
if ($LASTEXITCODE -ne 0) { throw "testler basarisiz - build durduruldu" }

Write-Host "== build ==" -ForegroundColor Cyan
if (Test-Path build) { Remove-Item build -Recurse -Force }
if (Test-Path dist)  { Remove-Item dist  -Recurse -Force }

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name ClaudeUsageBar `
    --icon assets\app.ico `
    --paths src `
    --exclude-module tkinter `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtMultimedia `
    --exclude-module PySide6.QtCharts `
    run_bar.pyw

if ($LASTEXITCODE -ne 0) { throw "PyInstaller basarisiz" }

$exe = Join-Path $PSScriptRoot "dist\ClaudeUsageBar\ClaudeUsageBar.exe"
$size = [math]::Round((Get-ChildItem "dist\ClaudeUsageBar" -Recurse |
                       Measure-Object -Property Length -Sum).Sum / 1MB, 1)

Write-Host ""
Write-Host "Hazir: $exe" -ForegroundColor Green
Write-Host "Toplam boyut: $size MB"
Write-Host ""
Write-Host "Kurmak icin:  powershell -ExecutionPolicy Bypass -File install.ps1"
