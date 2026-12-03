# -*- coding: utf-8 -*-
"""P1 逐条验证 (要有可复现的数字, 不许"应该")"""
import io
import json
import os
import sys
import tempfile

os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# ---------- P1-5 清单重复 -> 按编号去重 ----------
print("=== P1-5 清单去重 ===")
from vision import moblib

lib = moblib.lib_dir({})                      # 解析到真实库
print(f"  库: {lib}")
moblib.set_selection(lib, ["0130100", "0130100_木妖", "0100101", "0100101_蓝蜗牛"])
sel = moblib.get_selection(lib)
chk(len(sel) == 2, f"4 条重复 -> {len(sel)} 条 ({sel})")
chk(len({s.split('_')[0] for s in sel}) == len(sel), "没有重复编号")

# ---------- P1-6 素材补充模板默认关 ----------
print("=== P1-6 补充模板默认关 ===")
from vision.mimi_mob import MimiMobDetector

BIG = os.path.join(os.path.expanduser("~"), "Desktop", "kingsman", "mob",
                   "_preset_backup_20261122", "_frames")
if os.path.isdir(BIG):
    d1 = MimiMobDetector(BIG, verbose=False, only="2230102")
    chk(not any("MIMI补充" in x[1] for x in d1.loaded_files),
        f"默认不带补充模板 (载入 {d1.count} 张)")
    d1.close()
    d2 = MimiMobDetector(BIG, verbose=False, only="2230102",
                         supplemental_assets=True)
    n_sup = sum(1 for x in d2.loaded_files if "MIMI补充" in x[1])
    chk(n_sup == 3, f"显式打开时会带 {n_sup} 张补充模板 (且不崩)")
    d2.close()
else:
    print("  (素材库备份不在, 跳过)")

# ---------- P1-7 审计不污染用户库 ----------
print("=== P1-7 审计用临时库 ===")
src = io.open(os.path.join(ROOT, "tools", "audit_all.py"), encoding="utf-8").read()
chk("KINGSMAN_MOB_DIR" in src and "_auditlib" in src,
    "audit_all.py 设置了 KINGSMAN_MOB_DIR -> eval/_auditlib")

# ---------- P1-8 热更新失败要说失败 ----------
print("=== P1-8 热更新返回值 ===")
prev = io.open(os.path.join(ROOT, "ui", "preview.py"), encoding="utf-8").read()
i = prev.find("def _reload_mob")
j = prev.find("\n    def ", i + 10)
body = prev[i:j]
chk("return False" in body and "return True" in body,
    "_reload_mob 有 False/True 两条返回")
pages = io.open(os.path.join(ROOT, "ui", "pages.py"), encoding="utf-8").read()
chk("if not ok:" in pages and "仍是旧检测器" in pages,
    "_mob2_apply_live 按返回值说话")

# ---------- P1-9 strip_die_frames 不再写死 ----------
print("=== P1-9 工具脚本不再写死旧库 ===")
tool = io.open(os.path.join(ROOT, "tools", "strip_die_frames.py"),
               encoding="utf-8").read()
chk("mob\\\\_frames\"" not in tool and "_preset_backup" not in tool,
    "strip_die_frames.py 里没有写死的旧库绝对路径")

# ---------- P1-10 「移除」要持久 ----------
print("=== P1-10 移除本图怪要清 _map_extra ===")
from vision import mapmobs

_tmp = tempfile.mkdtemp()
# 造一个像库的临时目录: find_lib 要求 basename=_frames 或含图片子目录
_llib = os.path.join(_tmp, "_frames")
os.makedirs(os.path.join(_llib, "dummy"), exist_ok=True)
import numpy as _np
import cv2 as _cv
_cv.imencode(".bmp", _np.zeros((16, 16), "uint8") + 128)[1].tofile(
    os.path.join(_llib, "dummy", "1.bmp"))
_p = os.path.join(_llib, "_map_extra.json")
with io.open(_p, "w", encoding="utf-8") as f:
    json.dump({"测试图": ["0130100", "木妖"]}, f, ensure_ascii=False)
_old = mapmobs.DEFAULT_EXTRA
mapmobs.DEFAULT_EXTRA = _p
try:
    _cfg = {"mob": {"lib_dir": _llib}}        # 让 extra_path 走到临时目录
    got = mapmobs.get_extras("测试图", _cfg)
    chk("0130100" in got, f"移除前表里有: {got}")
    mapmobs.remove_extra("测试图", "0130100", _cfg)
    after = mapmobs.get_extras("测试图", _cfg)
    chk("0130100" not in after, f"移除后表里没有 0130100: {after}")
finally:
    mapmobs.DEFAULT_EXTRA = _old
    try:
        import shutil
        shutil.rmtree(_tmp, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass

# ---------- P1-11 预检: 设备被占用时跳过探测 ----------
print("=== P1-11 预检绝不打开采集卡 ===")
app_src = io.open(os.path.join(ROOT, "ui", "app.py"), encoding="utf-8").read()
_i = app_src.find("# 2) 采集卡")
_seg = app_src[_i:_i + 1200] if _i > 0 else app_src
chk("probe_capture" not in _seg and "cv2.VideoCapture" not in _seg,
    "预检段里没有 probe_capture / VideoCapture（不抢设备、不卡界面）")
chk("预检不探测" in _seg or "由预览/会话持有" in _seg,
    "预检只提示不探测")

# ---------- P1-12 兜底库路径已更新 ----------
print("=== P1-12 LIB_DIR 兜底 ===")
mn = io.open(os.path.join(ROOT, "vision", "moblib.py"), encoding="utf-8").read()
chk('LIB_DIR = "mob/shots/_frames"' in mn,
    "兜底库路径 = mob/shots/_frames (不再是已删除的 mob/_frames)")

print(f"\nP1 验证 {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)