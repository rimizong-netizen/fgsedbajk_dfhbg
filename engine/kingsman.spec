# -*- mode: python ; coding: utf-8 -*-


import os

from PyInstaller.utils.hooks import (collect_submodules,
                                     collect_data_files)

# 相对定位 .venv（换机器/上传后仍可构建；缺文件时自动跳过）
_SP = os.path.join(SPECPATH, '.venv', 'Lib', 'site-packages')

def _sp(*parts):
    p = os.path.join(_SP, *parts)
    return p if os.path.exists(p) else None

def _opt(seq):
    return [x for x in seq if x and x[0]]


_ocr_mods = collect_submodules('rapidocr_onnxruntime')
_ocr_data = collect_data_files('rapidocr_onnxruntime')

a = Analysis(
    ['kingsman_main.py'],
    pathex=[],
    binaries=_opt([
        # DirectML 版 onnxruntime 需要 DirectML.dll（纯显卡模式）
        (_sp('onnxruntime', 'capi', 'DirectML.dll'), 'onnxruntime/capi'),
    ]),
    datas=_opt([
        # PP-OCR 模型 + 配置（仅用于 HUD 读数二次判读）
        (_sp('rapidocr_onnxruntime', 'models', 'ch_PP-OCRv3_rec_infer.onnx'),
         'rapidocr_onnxruntime/models'),
        (_sp('rapidocr_onnxruntime', 'models', 'ch_PP-OCRv3_det_infer.onnx'),
         'rapidocr_onnxruntime/models'),
        (_sp('rapidocr_onnxruntime', 'config.yaml'), 'rapidocr_onnxruntime'),
        ('vision/templates/monster_names.json', 'vision/templates'),
        # 地图名库（地图检索下拉的候选来源：1050 张图 名称/区域/代号）
        ('vision/templates/map_mobs.json', 'vision/templates'),
        ('assets/monster_boar_left.png', 'assets'),
        ('assets/monster_boar_right.png', 'assets'),
        ('assets/monster_boar_hit.png', 'assets'),
        # 官方地图数据（geom + 小地图 PNG）：onefile 解包到 _MEI/data/world，
        # 供 newmap/world 的 resolve_data_dir 直接命中（用户选方案 B）
        ('data/world', 'data/world'),
    # 过测谎：YOLO11s 模型 + 阶段模板（逆向自 UnifiedMonitor 的明文内存）
    ('assets/minigame/shapes_yolo11s.onnx', 'assets/minigame'),
    ('assets/minigame/shapes_opening_fp16.onnx', 'assets/minigame'),
    ('assets/minigame/shapes_target_fake_11s.onnx', 'assets/minigame'),
    ('assets/minigame/shapes_target_fake_11n_final.onnx', 'assets/minigame'),
    ('assets/lie/lieDetector__gameEffect__start__0.png', 'assets/lie'),
    ('assets/lie/lieDetector__gameEffect__ready__2.png', 'assets/lie'),
    ('assets/lie/lieDetectorStandBy__back.png', 'assets/lie'),
    ('assets/lie/warning.png', 'assets/lie'),
    # 触发监控模板（用户截的弹窗/数字图，已 alpha 裁紧）
    ("assets/trigger", "assets/trigger"),
    ("assets/confirm", "assets/confirm"),
    ]) + _ocr_data,
    hiddenimports=(['rapidocr_onnxruntime', 'pyclipper', 'shapely',
                    'tools.routecheck'] + _ocr_mods),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 瘦身: onnxruntime 只在 YOLO 模式用 (mob.yolo=false -> 用模板识别), scipy/matplotlib/
    # pandas 完全没用 -> 排除后 exe 78MB -> ~42MB
    # 2026-11-01: 接入 YOLO 后必须**打包 onnxruntime** (之前为瘦身排除)
    excludes=['scipy', 'matplotlib', 'pandas', 'IPython',
              'notebook', 'pytest', 'setuptools', 'pip'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='kingsman',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
