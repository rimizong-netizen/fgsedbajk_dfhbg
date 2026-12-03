# 采样游戏机光标（经 SSH），输出 logs/km_trace_live.csv：recv_ms,x,y
param([int]$Seconds = 180)
$key = "$env:USERPROFILE\.ssh\id_ed25519_kingsman"
$out = Join-Path $PSScriptRoot '..\logs\km_trace_live.csv'
$out = (Resolve-Path -LiteralPath (Split-Path $out -Parent)).Path + '\km_trace_live.csv'
'recv_ms,x,y' | Set-Content -Path $out -Encoding UTF8
$sw = [Diagnostics.Stopwatch]::StartNew()
$remote = 'powershell -NoProfile -Command "$e=[DateTime]::UtcNow.AddSeconds(' + $Seconds + '); while([DateTime]::UtcNow -lt $e){ if(Test-Path C:\Users\Public\km_cursor.txt){ (Get-Content C:\Users\Public\km_cursor.txt -Raw) }; Start-Sleep -Milliseconds 40 }"'
& ssh -i $key -o BatchMode=yes Administrator@192.168.31.182 $remote 2>$null | ForEach-Object {
    $line = $_.Trim()
    if ($line -match '^(\d+),(\d+),') {
        '{0},{1},{2}' -f $sw.ElapsedMilliseconds, $Matches[1], $Matches[2] | Add-Content -Path $out -Encoding UTF8
    }
}
Write-Host "sampling done: $out"