# Cursor probe WITH trace log (ASCII only, UTF-8 BOM safe for PowerShell 5.1)
# Run on the GAME PC in an interactive PowerShell window:
#   powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\Administrator\Desktop\game_cursor_probe.ps1"
# Stop with Ctrl+C.
#
# Outputs:
#   C:\Users\Public\km_cursor.txt   "x,y,uptime_ms"   (latest value, read by analysis PC)
#   C:\Users\Public\km_trace.log    "ISO_time,uptime_ms,x,y"  (appended, for comparing with UM logs)

$out = 'C:\Users\Public\km_cursor.txt'
$log = 'C:\Users\Public\km_trace.log'
Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p); public struct POINT { public int X; public int Y; }'

if (-not (Test-Path $log)) { Set-Content -Path $log -Value 'iso_time,uptime_ms,x,y' -Encoding ASCII }

Write-Host "cursor probe running"
Write-Host "  latest -> $out"
Write-Host "  trace  -> $log   (Ctrl+C to stop)"
$sw = [Diagnostics.Stopwatch]::StartNew()
while ($true) {
    $pt = New-Object W.U+POINT
    [void][W.U]::GetCursorPos([ref]$pt)
    $ms = $sw.ElapsedMilliseconds
    try { Set-Content -Path $out -Value ('{0},{1},{2}' -f $pt.X, $pt.Y, $ms) -Encoding ASCII -NoNewline } catch { }
    try {
        $line = '{0},{1},{2},{3}' -f (Get-Date -Format 'yyyy-MM-ddTHH:mm:ss.fff'), $ms, $pt.X, $pt.Y
        Add-Content -Path $log -Value $line -Encoding ASCII
    } catch { }
    Start-Sleep -Milliseconds 40
}