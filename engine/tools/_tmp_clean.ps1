$ErrorActionPreference = 'Stop'
$root = 'C:\Users\Administrator\Desktop\kingsman'
$mb   = Join-Path $root 'engine'
if (-not (Test-Path $root)) { throw "根目录不存在: $root" }

function Size-MB($paths) {
    $sum = 0
    foreach ($p in $paths) {
        if (Test-Path -LiteralPath $p) {
            $sum += (Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue |
                     Measure-Object Length -Sum).Sum
        }
    }
    return [math]::Round($sum / 1MB, 1)
}

$before = (Get-PSDrive C).Free
"清理前 C 盘剩余: $([math]::Round($before/1GB,2)) GB"

# ---------- 1) exe 快照：保留最新 V212，其余全删 ----------
$snaps = Get-ChildItem -LiteralPath $mb -File -Filter 'kingsman.exe.V*' |
         Sort-Object Name
$keep  = ($snaps | Select-Object -Last 1)
$drop  = $snaps | Where-Object { $_.Name -ne $keep.Name }
"快照: 共 $($snaps.Count) 个，保留 [$($keep.Name)]，删除 $($drop.Count) 个 / $([math]::Round(($drop | Measure-Object Length -Sum).Sum/1MB)) MB"
foreach ($f in $drop) { Remove-Item -LiteralPath $f.FullName -Force }
"  -> 剩余快照: " + ((Get-ChildItem -LiteralPath $mb -File -Filter 'kingsman.exe.V*' | ForEach-Object Name) -join ', ')

# ---------- 2) 构建产物 ----------
foreach ($d in @((Join-Path $mb 'dist'), (Join-Path $mb 'build'))) {
    if (Test-Path -LiteralPath $d) {
        $sz = [math]::Round((Get-ChildItem -LiteralPath $d -Recurse -File | Measure-Object Length -Sum).Sum/1MB)
        Remove-Item -LiteralPath $d -Recurse -Force
        "已删 $d ($sz MB)  [构建可重建]"
    }
}

# ---------- 3) 旧 exe / 已弃留档 ----------
foreach ($p in @((Join-Path $root 'kingsman.exe.OLD-1116-171637'),
                 (Join-Path $root '_removed_oldlib'))) {
    if (Test-Path -LiteralPath $p) {
        $sz = [math]::Round((Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue |
                             Measure-Object Length -Sum).Sum/1MB)
        Remove-Item -LiteralPath $p -Recurse -Force
        "已删 $($p.Replace($root,'')) ($sz MB)"
    }
}

# ---------- 4) eval 评估实验图（保留 progress.json 目录结构之外的全删）----------
$evalDir = Join-Path $mb 'eval'
if (Test-Path -LiteralPath $evalDir) {
    $sz = [math]::Round((Get-ChildItem -LiteralPath $evalDir -Recurse -File | Measure-Object Length -Sum).Sum/1MB)
    Remove-Item -LiteralPath $evalDir -Recurse -Force
    "已删 eval\ ($sz MB)  [评估实验产物，可重跑]"
}

# ---------- 5) frames：保留被测试引用的，删其余 ----------
$framesDir = Join-Path $mb 'frames'
$keepNames = @('calib_0.png','now.png','test_last.png','overlay.png','x.png','xx.png',
               'extractor_sample.png','click_probe.png','rt_test_0.png','_yolo_fpcheck.png')
if (Test-Path -LiteralPath $framesDir) {
    $all = Get-ChildItem -LiteralPath $framesDir -File -Filter *.png
    $del = $all | Where-Object { $keepNames -notcontains $_.Name }
    $sz  = [math]::Round(($del | Measure-Object Length -Sum).Sum/1MB)
    foreach ($f in $del) { Remove-Item -LiteralPath $f.FullName -Force }
    "frames\: 保留 $($all.Count - $del.Count) 个(测试引用)，删 $($del.Count) 个 / $sz MB"
}

# ---------- 6) 大图压缩提示（先不动）----------
$docsPng = Get-ChildItem -LiteralPath (Join-Path $mb 'docs') -File -Filter *.png |
           Sort-Object Length -Descending | Select-Object -First 6
"docs 里还占空间的图（保留作为证据，可手工压 jpg）："
foreach ($f in $docsPng) { "   {0,6:N0} KB  {1}" -f ($f.Length/1KB), $f.Name }

$after = (Get-PSDrive C).Free
""
"清理后 C 盘剩余: $([math]::Round($after/1GB,2)) GB  （释放 $([math]::Round(($after-$before)/1GB,2)) GB）"