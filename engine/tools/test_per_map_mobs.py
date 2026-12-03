# -*- coding: utf-8 -*-
"""回归: 换地图 -> 自动换该图的怪物模型

链路要验证的三段:
  1) 小地图认图能给出地图名 (MapIdentifier，这里只验"数据可用 + 接口就位")
  2) 换图后配置的 route.file / mob.map 一致 -> resolve_map_key 得到新图
  3) make_detector 按新图选怪 -> 只加载该图的怪 (以前挂机链路不调 ensure_selection)

为了不碰真实怪物库 (Desktop\\images 是用户数据)，这里用 KINGSMAN_MOB_DIR 指向
eval/_maplib 里现造的假库 (每个怪一个目录 + 一张小图)。
"""
import os

import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

import json
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                                     # noqa: E402
import numpy as np                             # noqa: E402

ok = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    ok.append(bool(cond))


# ---------------- 造一个假怪物库 ----------------
LIB = os.path.join(ROOT, "eval", "_maplib")
shutil.rmtree(LIB, ignore_errors=True)
MOBS = ("野猪", "黑斧木妖", "幼魔精灵", "红蜗牛", "花蘑菇", "蘑菇仔", "猴子", "无魂猴")
os.makedirs(LIB, exist_ok=True)
_patch = np.zeros((24, 24, 3), np.uint8)
_patch[6:18, 6:18] = (255, 255, 255)
_patch[10:14, 10:14] = (0, 0, 0)
for m in MOBS:
    d = os.path.join(LIB, m)
    os.makedirs(d, exist_ok=True)
    # 中文路径必须走 imencode + tofile (cv2.imwrite 对非 ASCII 路径会失败/写出乱码名)
    cv2.imencode(".bmp", _patch)[1].tofile(os.path.join(d, "1.bmp"))
try:
    from vision.mimi_mob import MOB_LIB_ENV as _ENV_NAME
except Exception:  # noqa: BLE001
    _ENV_NAME = "KINGSMAN_MOB_DIR"
_os.environ[_ENV_NAME] = LIB
# 本测试就是要验证按图选怪, 必须关掉 _guard 的默认隔离 (而且库是临时造的)
_os.environ.pop("KINGSMAN_NO_MAPSELECT", None)
print(f"  假库 {LIB} 怪 {len(MOBS)} 种 | 库环境变量 = {_ENV_NAME}")

from vision import moblib                          # noqa: E402

cfg = {"mob": {"enabled": True, "library": True, "lib_dir": LIB,
               "engine": "mimi", "detect_conf": 0.75, "selected_only": True},
       "route": {"file": "野猪的领土"}}
print("  lib_dir ->", moblib.lib_dir(cfg))

# ---------------- 1) 按图选怪 ----------------
print("=== 1) ensure_selection 按图给清单 ===")
expect = {
    "野猪的领土": {"野猪", "黑斧木妖", "幼魔精灵"},
    "蘑菇山": {"红蜗牛", "花蘑菇", "蘑菇仔"},
    "猴子森林1": {"猴子", "无魂猴"},
}
for mp, want in expect.items():
    got = set(moblib.ensure_selection(cfg, mp, verbose=False) or [])
    chk(got == want, f"{mp}: {sorted(got)} (期望 {sorted(want)})")

# ---------------- 2) 换图后 resolve_map_key 跟着走 ----------------
print("=== 2) 换图后 key 一致 ===")
cfg["route"]["file"] = "蘑菇山"
cfg["mob"]["map"] = "蘑菇山"
chk(moblib.resolve_map_key(cfg) == "蘑菇山", f"resolve_map_key -> {moblib.resolve_map_key(cfg)}")

# ---------------- 3) make_detector 真的只加载该图的怪 ----------------
print("=== 3) make_detector 按新图加载模型 ===")
for mp, want in (("野猪的领土", "野猪"), ("蘑菇山", "蘑菇仔"), ("猴子森林1", "猴子")):
    cfg["route"]["file"] = mp
    cfg["mob"]["map"] = mp
    det = moblib.make_detector(cfg, selected_only=True, verbose=False)
    names = {str(n) for n, *_ in (getattr(det, "loaded_files", []) or [])}
    chk(bool(names) and want in names,
        f"{mp}: 加载 {len(names)} 种 {sorted(names)[:4]} (应包含 {want})")
    if det is not None:
        det.close()

# ---------------- 4) 攻略库没有的图: 不能悄悄沿用 ----------------
print("=== 4) 无数据的图 -> 不静默沿用, 不污染 _selected_map.txt ===")
cfg["route"]["file"] = "野猪的领土"
cfg["mob"]["map"] = "野猪的领土"
moblib.ensure_selection(cfg, "野猪的领土", verbose=False)
before = list(moblib.get_selection(LIB) or [])
cfg["route"]["file"] = "某张攻略库没有的图"
cfg["mob"]["map"] = "某张攻略库没有的图"
after = list(moblib.ensure_selection(cfg, "某张攻略库没有的图", verbose=False) or [])
# 2026-11-22 起: 每张图的清单**各存一份**。
# · 没模板/没数据的新图 -> 本图清单为空 (不再把上一张图的清单当成它的)
# · 上一张图的清单仍在 _selected_by_map.json 里, 切回去原样恢复
chk(after == [], f"新图没有模板 -> 本图清单为空 (实际 {sorted(after)})")
_bk = moblib.get_selection_for_map(LIB, "野猪的领土")
chk(bool(_bk), f"上一张图的清单仍存着 ({len(_bk)} 种)")
cfg["route"]["file"] = "野猪的领土"
cfg["mob"]["map"] = "野猪的领土"
_back = list(moblib.ensure_selection(cfg, "野猪的领土", verbose=False) or [])
chk(sorted(_back) == sorted(before), f"切回去恢复: {sorted(_back)}")
mp_file = os.path.join(LIB, "_selected_map.txt")
try:
    tag = open(mp_file, encoding="utf-8").read().strip()
except Exception:  # noqa: BLE001
    tag = ""
chk(tag == "野猪的领土", f"切回后 _selected_map.txt = {tag!r}")

# ---------------- 5) 认图器数据就位 ----------------
print("=== 5) 小地图认图数据 ===")
db = os.path.join(ROOT, "vision", "templates", "map_mobs.json")
chk(os.path.isfile(db) and os.path.getsize(db) > 10000,
    f"map_mobs.json {os.path.getsize(db) // 1024 if os.path.isfile(db) else 0}KB")
try:
    from vision.mapmobs import MapMobs
    mm = MapMobs()
    n = len(mm.select_for_map(LIB, "蘑菇山") or [])
    chk(n >= 2, f"MapMobs 可用: 蘑菇山 -> {n} 种")
except Exception as e:  # noqa: BLE001
    chk(False, f"MapMobs 不可用: {e!r}")

# ---------------- 6) 认图接口签名 ----------------
print("=== 6) MapIdentifier 接口 ===")
try:
    from vision.mapid import MapIdentifier
    import inspect
    sig = inspect.signature(MapIdentifier.identify_frame)
    chk(list(sig.parameters)[:3] == ["self", "frame", "decision"],
        f"identify_frame{sig}")
except Exception as e:  # noqa: BLE001
    chk(False, f"不可用: {e!r}")

shutil.rmtree(LIB, ignore_errors=True)
print(f"\nPER-MAP MOBS TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)