# Removes the logon entry and stops the bar. Settings and logs are left in
# %APPDATA%\ClaudeUsageBar; pass -Purge to delete those too.
#
# Usage: powershell -ExecutionPolicy Bypass -File uninstall.ps1 [-Purge]

param([switch]$Purge)

$ErrorActionPreference = "Stop"

$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Remove-ItemProperty -Path $runKey -Name "ClaudeUsageBar" -ErrorAction SilentlyContinue
Write-Host "Otomatik baslatma kaldirildi." -ForegroundColor Green

schtasks /Delete /TN ClaudeUsageBar /F 2>$null | Out-Null

$shortcutDirs = @(
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"),
    [Environment]::GetFolderPath("Desktop")
)
foreach ($dir in $shortcutDirs) {
    $shortcutPath = Join-Path $dir "Claude Usage Bar.lnk"
    if (Test-Path $shortcutPath) {
        Remove-Item $shortcutPath -Force
        Write-Host "Kisayol kaldirildi: $shortcutPath" -ForegroundColor Green
    }
}

# Two shapes to stop: the built exe, and - when running from source - a pythonw
# process that is only identifiable by run_bar.pyw on its command line.
Get-Process ClaudeUsageBar -ErrorAction SilentlyContinue | Stop-Process -Force

Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*run_bar.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Write-Host "Calisan surum durduruldu."

$installDir = Join-Path $env:LOCALAPPDATA "Programs\ClaudeUsageBar"
if (Test-Path $installDir) {
    Start-Sleep -Milliseconds 500
    Remove-Item $installDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Program dosyalari silindi: $installDir" -ForegroundColor Green
}

if ($Purge) {
    $stateDir = Join-Path $env:APPDATA "ClaudeUsageBar"
    if (Test-Path $stateDir) {
        Remove-Item $stateDir -Recurse -Force
        Write-Host "Ayarlar ve gunlukler silindi: $stateDir" -ForegroundColor Yellow
    }
} else {
    Write-Host "Ayarlar korundu: $env:APPDATA\ClaudeUsageBar  (-Purge ile silinir)"
}
