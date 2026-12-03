# 在【游戏机】上以管理员运行：关掉鼠标加速、指针速度设为 1:1
# 用法: powershell -ExecutionPolicy Bypass -File fix_mouse_accel.ps1
#      加 -WhatIf 只看不改
param([switch]$WhatIf)

$key = 'HKCU:\Control Panel\Mouse'
$want = @{
    MouseSpeed      = '0'   # 0 = 关闭"提高指针精确度"
    MouseThreshold1 = '0'
    MouseThreshold2 = '0'
    MouseSensitivity= '10'  # 10 = 指针速度 1:1（控制面板第 6 格）
}
$cur = Get-ItemProperty $key
Write-Host "=== 当前 ==="
foreach($k in $want.Keys){ Write-Host ("  {0,-16} = {1}" -f $k, $cur.$k) }

if ($WhatIf) {
    Write-Host "`n=== 将要改成（-WhatIf，未写入）==="
    foreach($k in $want.Keys){ Write-Host ("  {0,-16} -> {1}" -f $k, $want[$k]) }
    exit 0
}

foreach($k in $want.Keys){ Set-ItemProperty -Path $key -Name $k -Value $want[$k] }
Write-Host "`n=== 已写入 ==="
$new = Get-ItemProperty $key
foreach($k in $want.Keys){ Write-Host ("  {0,-16} = {1}" -f $k, $new.$k) }

Write-Host @"

⚠ 必须【注销并重新登录】（或重启）才生效：
  · 关闭"提高指针精确度"后，鼠标位移才会 1:1 可复现
  · 否则 KMBOX 的撞角/首跳每次落点都会略有不同（这是系统加速曲线的特性）

生效后回到分析机重跑：
  .venv\Scripts\python.exe tools\verify_abs_repeat.py --times 3 --watch
"@
