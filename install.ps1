# Copies the built bar to %LOCALAPPDATA%\Programs\ClaudeUsageBar, points the
# logon entry at it and starts it.
#
# Installing into LOCALAPPDATA rather than running from the repo is deliberate:
# the logon entry stores an absolute path, so a bar started from the project
# folder silently stops appearing the day that folder is moved or renamed.
# Per-user, so nothing here needs elevation.
#
# Usage: powershell -ExecutionPolicy Bypass -File install.ps1 [-NoAutostart] [-NoLaunch]

param([switch]$NoAutostart, [switch]$NoLaunch)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$source = Join-Path $PSScriptRoot "dist\ClaudeUsageBar"
if (-not (Test-Path (Join-Path $source "ClaudeUsageBar.exe"))) {
    throw "dist\ClaudeUsageBar\ClaudeUsageBar.exe yok - once build.ps1 calistir."
}

$installDir = Join-Path $env:LOCALAPPDATA "Programs\ClaudeUsageBar"
$installedExe = Join-Path $installDir "ClaudeUsageBar.exe"

# Stop whatever is running first: the exe keeps its own file locked, and a live
# instance would also write its settings back over the copy we are about to make.
Write-Host "== calisan surum durduruluyor ==" -ForegroundColor Cyan
Get-Process ClaudeUsageBar -ErrorAction SilentlyContinue | Stop-Process -Force

Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*run_bar.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# The process holds its DLLs open for a moment after exiting; copying straight
# away fails with "in use" often enough to be worth waiting out.
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Process ClaudeUsageBar -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 200
}
Start-Sleep -Milliseconds 400

Write-Host "== kopyalaniyor ==" -ForegroundColor Cyan
if (Test-Path $installDir) { Remove-Item $installDir -Recurse -Force }
New-Item -ItemType Directory -Path $installDir -Force | Out-Null
Copy-Item (Join-Path $source "*") $installDir -Recurse -Force
Write-Host "Kuruldu: $installDir" -ForegroundColor Green

# A Start Menu shortcut is what puts the bar in Windows' app list and search;
# the desktop one is for launching it by hand. GetFolderPath follows a desktop
# that OneDrive has moved, which a hard-coded %USERPROFILE%\Desktop would not.
$shell = New-Object -ComObject WScript.Shell
$shortcutDirs = @(
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"),
    [Environment]::GetFolderPath("Desktop")
)
foreach ($dir in $shortcutDirs) {
    $shortcutPath = Join-Path $dir "Claude Usage Bar.lnk"
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $installedExe
    $shortcut.WorkingDirectory = $installDir
    $shortcut.IconLocation = "$installedExe,0"
    $shortcut.Description = "Claude usage on the taskbar"
    $shortcut.Save()
    Write-Host "Kisayol eklendi: $shortcutPath" -ForegroundColor Green
}

if (-not $NoAutostart) {
    $runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
    New-Item -Path $runKey -Force | Out-Null
    Set-ItemProperty -Path $runKey -Name "ClaudeUsageBar" -Value "`"$installedExe`""
    Write-Host "Otomatik baslatma acildi (HKCU\...\Run)." -ForegroundColor Green
}

if (-not $NoLaunch) {
    Start-Process $installedExe
    Write-Host "Bar baslatildi." -ForegroundColor Green
}

Write-Host ""
Write-Host "Kaldirmak icin: powershell -ExecutionPolicy Bypass -File uninstall.ps1"
