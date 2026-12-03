# 清理 C 盘 / KINGSMAN 的垃圾产物（可重复执行，默认安全策略）
#
#   用法:
#     pwsh -File tools\clean_space.ps1              # 按默认策略清理
#     pwsh -File tools\clean_space.ps1 -DryRun      # 只报告，不删
#     pwsh -File tools\clean_space.ps1 -KeepSnapshots 3
#
#   会清:
#     1) engine\kingsman.exe.V###  快照：只留最近 N 个（默认 1）
#     2) engine\build、engine\dist  PyInstaller 产物（可重建）
#     3) %TEMP%\_MEI*  PyInstaller onefile 残留（进程被杀不会自动删！本机曾堆到 21 GB）
#     4) %TEMP% 里 1 天前的普通临时文件
#
#   绝不动（测试/数据依赖）:
#     frames\*（被 tools/test_*.py 引用）  eval\*（OCR 基准图）  mob\*  权重  routes\  config\
param(
    [switch]$DryRun,
    [switch]$AllTemp,
    [int]$KeepSnapshots = 1,
    [double]$TempHours = 1
)

$ErrorActionPreference = 'Continue'
$mb   = Split-Path -Parent $PSScriptRoot          # ...\kingsman\engine（代码根）
$root = Split-Path -Parent $mb                     # ...\kingsman（仓库根）
if (-not (Test-Path $mb)) { throw "找不到 engine: $mb" }

function Get-SizeMB([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return 0 }
    $s = (Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue |
          Measure-Object Length -Sum).Sum
    return [math]::Round($s / 1MB)
}

$before = (Get-PSDrive C).Free
Write-Host ("清理前 C 盘剩余: {0:N2} GB" -f ($before / 1GB))
if ($DryRun) { Write-Host "== DRY RUN：只报告，不删除 ==" }

# ---------- 1) exe 快照 ----------
$snaps = @(Get-ChildItem -LiteralPath $mb -File -Filter 'kingsman.exe.V*' -ErrorAction SilentlyContinue |
           Sort-Object Name)
if ($snaps.Count -gt $KeepSnapshots) {
    $drop = $snaps[0..($snaps.Count - $KeepSnapshots - 1)]
    $sz = [math]::Round(($drop | Measure-Object Length -Sum).Sum / 1MB)
    Write-Host ("快照: 共 {0} 个，保留最近 {1} 个，删除 {2} 个 / {3} MB" -f `
                $snaps.Count, $KeepSnapshots, $drop.Count, $sz)
    if (-not $DryRun) { $drop | Remove-Item -Force -ErrorAction SilentlyContinue }
} else {
    Write-Host ("快照: 共 {0} 个，无需清理" -f $snaps.Count)
}

# ---------- 2) 构建产物 ----------
foreach ($d in @((Join-Path $mb 'build'), (Join-Path $mb 'dist'))) {
    if (Test-Path -LiteralPath $d) {
        $sz = Get-SizeMB $d
        Write-Host ("构建产物: {0}  {1} MB" -f $d, $sz)
        if (-not $DryRun) { Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# ---------- 2b) 仓库根的旧 exe / 已弃留档 ----------
foreach ($f in @(Get-ChildItem -LiteralPath $root -Filter "kingsman.exe.OLD-*" -File -ErrorAction SilentlyContinue)) {
    Write-Host ("旧 exe: {0}  {1} MB" -f $f.Name, [math]::Round($f.Length/1MB))
    if (-not $DryRun) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
}
$oldlib = Join-Path $root "_removed_oldlib"
if (Test-Path -LiteralPath $oldlib) {
    Write-Host ("已弃留档: _removed_oldlib  {0} MB" -f (Get-SizeMB $oldlib))
    if (-not $DryRun) { Remove-Item -LiteralPath $oldlib -Recurse -Force -ErrorAction SilentlyContinue }
}

# ---------- 3) %TEMP%\_MEI* ----------
$cut = (Get-Date).AddHours(-$TempHours)
$mei = @(Get-ChildItem $env:TEMP -Directory -Filter '_MEI*' -Force -ErrorAction SilentlyContinue |
         Where-Object { $_.LastWriteTime -lt $cut })
if ($mei.Count) {
    $sz = 0; $n = 0
    foreach ($d in $mei) {
        $s = (Get-ChildItem $d.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
              Measure-Object Length -Sum).Sum
        if (-not $DryRun) {
            try { Remove-Item $d.FullName -Recurse -Force -ErrorAction Stop; $sz += $s; $n++ }
            catch { }
        } else { $sz += $s; $n++ }
    }
    Write-Host ("_MEI 残留: {0} 个 / {1} MB{2}" -f $n, [math]::Round($sz/1MB), $(if($DryRun){'（未删）'}else{''}))
} else {
    Write-Host "_MEI 残留: 无"
}

# ---------- 4) 过期临时文件 ----------
$old = @(Get-ChildItem $env:TEMP -Force -ErrorAction SilentlyContinue |
         Where-Object { -not $_.PSIsContainer -and $_.LastWriteTime -lt (Get-Date).AddDays(-1) })
if ($old.Count) {
    $sz = [math]::Round(($old | Measure-Object Length -Sum).Sum / 1MB)
    Write-Host ("过期临时文件: {0} 个 / {1} MB" -f $old.Count, $sz)
    if (-not $DryRun) { $old | Remove-Item -Force -ErrorAction SilentlyContinue }
}

# ---------- 2c) __pycache__ / *.bak_* ----------
$pyc = @(Get-ChildItem -LiteralPath $mb -Recurse -Directory -Filter '__pycache__' -Force -ErrorAction SilentlyContinue)
if ($pyc.Count) {
    $sz = 0
    foreach ($d in $pyc) {
        $sz += (Get-ChildItem $d.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
                Measure-Object Length -Sum).Sum
        if (-not $DryRun) { Remove-Item $d.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Write-Host ("__pycache__: {0} 个 / {1} MB" -f $pyc.Count, [math]::Round($sz/1MB))
}
$baks = @(Get-ChildItem -LiteralPath $mb -Recurse -File -Filter '*.bak_*' -Force -ErrorAction SilentlyContinue)
if ($baks.Count) {
    Write-Host ("旧 .bak 备份: {0} 个 / {1} KB" -f $baks.Count, [math]::Round(($baks | Measure-Object Length -Sum).Sum/1KB))
    if (-not $DryRun) { $baks | Remove-Item -Force -ErrorAction SilentlyContinue }
}

# ---------- 2d) docs 下的临时截图/探针产物 ----------
foreach ($n in @('shots_v297', 'shots', 'diag', 'mg_model_probe')) {
    $p = Join-Path $mb (Join-Path 'docs' $n)
    if (Test-Path -LiteralPath $p) {
        Write-Host ("docs\{0}: {1} MB" -f $n, (Get-SizeMB $p))
        if (-not $DryRun) { Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# ---------- 3b) 开发工具缓存（pip / npm / pnpm / Edge） ----------
foreach ($p in @("$env:LOCALAPPDATA\pip",
                 "$env:LOCALAPPDATA\npm-cache",
                 "$env:LOCALAPPDATA\Microsoft\Edge\User Data\Default\Cache",
                 "$env:LOCALAPPDATA\Microsoft\Edge\User Data\Default\Code Cache",
                 "$env:LOCALAPPDATA\Microsoft\Edge\User Data\Default\GPUCache")) {
    if (Test-Path -LiteralPath $p) {
        Write-Host ("缓存: {0}  {1} MB" -f $p.Replace($env:LOCALAPPDATA, '%L%'), (Get-SizeMB $p))
        if (-not $DryRun) { Remove-Item "$p\*" -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# ---------- 3c) 整个 %TEMP%（-AllTemp 时，锁定文件自动跳过） ----------
if ($AllTemp) {
    $n = 0; $sz = 0
    foreach ($it in @(Get-ChildItem $env:TEMP -Force -ErrorAction SilentlyContinue)) {
        $s = if ($it.PSIsContainer) {
                 (Get-ChildItem $it.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
                  Measure-Object Length -Sum).Sum } else { $it.Length }
        if (-not $DryRun) {
            try { Remove-Item $it.FullName -Recurse -Force -ErrorAction Stop; $n++; $sz += [int64]$s } catch { }
        } else { $n++; $sz += [int64]$s }
    }
    Write-Host ("%TEMP% 全清: {0} 项 / {1} MB" -f $n, [math]::Round($sz/1MB))
}

# ---------- 提示：这些永远不要脚本化删除 ----------
Write-Host ""
Write-Host "保护清单（脚本不会动）：frames\*  eval\*  mob\*  weights\*  routes\  config\  docs\"
$after = (Get-PSDrive C).Free
Write-Host ("清理后 C 盘剩余: {0:N2} GB  （释放 {1:N2} GB）" -f ($after / 1GB), (($after - $before) / 1GB))