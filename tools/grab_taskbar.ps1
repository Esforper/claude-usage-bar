# Captures the taskbar strip so the bar's rendering can be checked pixel by
# pixel instead of by eyeballing the live desktop.
#
# The region defaults to the real taskbar rectangle, read from the shell rather
# than hardcoded: this project is entirely about where pixels land, so a helper
# that silently grabbed the wrong strip on someone else's screen resolution
# would be worse than no helper at all.
#
# Usage:
#   powershell -File tools\grab_taskbar.ps1                    # whole taskbar
#   powershell -File tools\grab_taskbar.ps1 out.png -Above 2   # plus 2px above it
#   powershell -File tools\grab_taskbar.ps1 out.png -Left 1380 -Width 540

param(
    [string]$OutPath = "taskbar.png",
    [int]$Left   = -1,
    [int]$Top    = -1,
    [int]$Width  = -1,
    [int]$Height = -1,
    # Rows to include above the taskbar's top edge. 1 or 2 is enough to show the
    # shell's own separator line, which the bar must never paint over.
    [int]$Above  = 0
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;
public struct RECT { public int Left, Top, Right, Bottom; }
public static class Shell {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindowW(string cls, string name);
    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
}
"@

$taskbar = [Shell]::FindWindowW("Shell_TrayWnd", $null)
if ($taskbar -eq [IntPtr]::Zero) { throw "Shell_TrayWnd not found" }

$rect = New-Object RECT
if (-not [Shell]::GetWindowRect($taskbar, [ref]$rect)) { throw "GetWindowRect failed" }

# Explicit arguments win; anything left at -1 comes from the taskbar itself.
if ($Left   -lt 0) { $Left   = $rect.Left }
if ($Width  -lt 0) { $Width  = $rect.Right - $rect.Left }
if ($Top    -lt 0) { $Top    = $rect.Top - $Above }
if ($Height -lt 0) { $Height = ($rect.Bottom - $rect.Top) + $Above }

$bitmap = New-Object System.Drawing.Bitmap($Width, $Height)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
try {
    $graphics.CopyFromScreen($Left, $Top, 0, 0, $bitmap.Size)
    $bitmap.Save($OutPath, [System.Drawing.Imaging.ImageFormat]::Png)
} finally {
    $graphics.Dispose()
    $bitmap.Dispose()
}

Write-Output "saved $OutPath ($Width x $Height at $Left,$Top)"
Write-Output "taskbar: ($($rect.Left),$($rect.Top))-($($rect.Right),$($rect.Bottom))"
