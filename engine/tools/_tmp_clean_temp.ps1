$ErrorActionPreference = 'Continue'
$t = $env:TEMP
$before = (Get-PSDrive C).Free
"清理前 C 盘剩余: $([math]::Round($before/1GB,2)) GB"

# 1) PyInstaller onefile 残留 _MEI*（进程被杀后不会自动删），只删 1 小时前的
$cut = (Get-Date).AddHours(-1)
$mei = Get-ChildItem $t -Directory -Filter '_MEI*' -Force -ErrorAction SilentlyContinue |
       Where-Object { $_.LastWriteTime -lt $cut }
$sum = 0; $n = 0
foreach ($d in $mei) {
    $sz = (Get-ChildItem $d.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
           Measure-Object Length -Sum).Sum
    try {
        Remove-Item $d.FullName -Recurse -Force -ErrorAction Stop
        $sum += $sz; $n++
    } catch {
        # 正在被占用的跳过
    }
}
"_MEI 残留: 删除 $n 个 / $([math]::Round($sum/1MB)) MB"

# 2) 其它 1 天前的临时文件
$old = Get-ChildItem $t -Force -ErrorAction SilentlyContinue |
       Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddDays(-1) }
$sum2 = 0; $n2 = 0
foreach ($f in $old) {
    try {
        $sz = $f.Length
        Remove-Item $f.FullName -Force -ErrorAction Stop
        $sum2 += $sz; $n2++
    } catch { }
}
"过期临时文件: 删除 $n2 个 / $([math]::Round($sum2/1MB)) MB"

$after = (Get-PSDrive C).Free
""
"清理后 C 盘剩余: $([math]::Round($after/1GB,2)) GB  （本次释放 $([math]::Round(($after-$before)/1GB,2)) GB）"
$left = (Get-ChildItem $t -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
"Temp 现在还剩: $([math]::Round($left/1MB)) MB"