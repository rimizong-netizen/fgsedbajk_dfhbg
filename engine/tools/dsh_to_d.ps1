# 把 DSH 的数据目录与安装目录迁到 D 盘（用目录联接 junction，路径不变、零配置改动）
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\dsh_to_d.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\dsh_to_d.ps1            # 关掉 DSH 后执行
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\dsh_to_d.ps1 -DeleteBackup
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\dsh_to_d.ps1 -Watch     # 守护：等 DSH 退出后自动切换并重启
#
# 原理：
#   ~\.dsh                              -> D:\DSH\.dsh                          (junction)
#   %LOCALAPPDATA%\Programs\DeepSeek Harness -> D:\DSH\Programs\DeepSeek Harness (junction)
#   两个原路径保持同名，只是变成"指向 D 盘的联接"，所以：
#     · DSH_HOME / DSH_PROFILE_DIR 等环境变量不用改
#     · 开始菜单/桌面快捷方式、注册表里的安装路径都不用改
#     · 以后 C 盘不再增长
param(
    [switch]$DryRun,
    [switch]$DeleteBackup,
    [switch]$Watch,
    [int]$WaitMinutes = 30
)

$ErrorActionPreference = 'Stop'
$home0 = Join-Path $env:USERPROFILE '.dsh'
$homeD = 'D:\DSH\.dsh'
$app0  = Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness'
$appD  = 'D:\DSH\Programs\DeepSeek Harness'
$exe   = Join-Path $app0 'DeepSeek Harness.exe'

function Get-SizeGB([string]$p) {
    if (-not (Test-Path -LiteralPath $p)) { return 0 }
    return [math]::Round(((Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue |
             Measure-Object Length -Sum).Sum) / 1GB, 2)
}
function Is-Junction([string]$p) {
    if (-not (Test-Path -LiteralPath $p)) { return $false }
    $i = Get-Item -LiteralPath $p -Force
    return [bool]($i.Attributes -band [IO.FileAttributes]::ReparsePoint)
}
function DshRunning {
    return [bool](Get-Process -Name 'DeepSeek Harness' -ErrorAction SilentlyContinue)
}

function Show-Plan {
    Write-Host "== 计划 =="
    Write-Host ("  {0,-52} {1,6:N2} GB  ->  {2}" -f $home0, (Get-SizeGB $home0), $homeD)
    Write-Host ("  {0,-52} {1,6:N2} GB  ->  {2}" -f $app0, (Get-SizeGB $app0), $appD)
    Write-Host ("  D 盘已就绪: .dsh={0}  app={1}" -f (Test-Path $homeD), (Test-Path $appD))
    Write-Host ("  C 盘当前可用: {0:N1} GB" -f ((Get-PSDrive C).Free / 1GB))
}

function Ensure-Copy([string]$src, [string]$dst) {
    if (-not (Test-Path -LiteralPath $dst)) {
        Write-Host ("  复制 {0} -> {1}" -f $src, $dst)
        robocopy $src $dst /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy 失败: $src" }
    }
    $a = Get-SizeGB $src; $b = Get-SizeGB $dst
    if ([math]::Abs($a - $b) -gt 0.05) { throw ("大小不一致 src={0}GB dst={1}GB ({2})" -f $a, $b, $dst) }
    Write-Host ("  校验通过: {0} ({1:N2} GB)" -f (Split-Path $dst -Leaf), $b)
}

function Swap-Path([string]$src, [string]$dst, [string]$tag) {
    if (Is-Junction $src) { Write-Host "  $tag 已经是联接，跳过"; return }
    if (-not (Test-Path $dst)) { throw "D 盘目标不存在: $dst" }
    $bak = "$src.old-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Write-Host ("  改名 {0} -> {1}" -f $src, (Split-Path $bak -Leaf))
    Rename-Item -LiteralPath $src -NewName (Split-Path $bak -Leaf) -ErrorAction Stop
    cmd /c mklink /J "$src" "$dst" | Out-Null
    if (-not (Is-Junction $src)) { throw "创建 junction 失败: $src" }
    Write-Host ("  junction 就绪: {0} -> {1}" -f $src, $dst)
    if ($DeleteBackup) {
        Remove-Item -LiteralPath $bak -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host ("  已删除备份: {0}" -f (Split-Path $bak -Leaf))
    } else {
        Write-Host ("  备份保留: {0}（确认无误后可删）" -f $bak)
    }
}

Show-Plan
if ($DryRun) { Write-Host "== DRY RUN：不实际改动 =="; return }

if (DshRunning) {
    if (-not $Watch) {
        Write-Host ""
        Write-Host "DSH 正在运行，无法切换（文件被占用）。请二选一：" -ForegroundColor Yellow
        Write-Host "  A) 关掉 DSH，再执行本脚本"
        Write-Host "  B) 执行 -Watch：它会等 DSH 退出，自动切换并重新启动 DSH"
        return
    }
    Write-Host ("等待 DSH 退出（最多 {0} 分钟）…" -f $WaitMinutes)
    $deadline = (Get-Date).AddMinutes($WaitMinutes)
    while (DshRunning -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 3 }
    if (DshRunning) { Write-Host "超时：DSH 仍在运行，放弃切换"; return }
    Start-Sleep -Seconds 2
}

Write-Host "== 开始切换 =="
Ensure-Copy $home0 $homeD
Ensure-Copy $app0  $appD
Swap-Path $home0 $homeD '数据目录'
Swap-Path $app0  $appD  '安装目录'

Write-Host ""
Write-Host ("完成。C 盘可用: {0:N1} GB" -f ((Get-PSDrive C).Free / 1GB))
if ($Watch -and (Test-Path -LiteralPath $exe)) {
    Write-Host "重新启动 DSH …"
    Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe -Parent) | Out-Null
}