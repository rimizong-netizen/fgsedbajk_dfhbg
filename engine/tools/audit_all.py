# -*- coding: utf-8 -*-
"""全程序审计: 把 UI 与各页面动作在无头环境跑一遍, 抓所有异常

跑法: python tools/audit_all.py
退出码 0 = 没有异常
"""
import os
import sys
import traceback

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")

# 审计必须用自己的临时库: 否则"框选加模板/自动扩展"会把裁片写进**用户的库**
_AUDIT_LIB = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "eval", "_auditlib")
os.environ["KINGSMAN_MOB_DIR"] = _AUDIT_LIB

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import tkinter as tk                              # noqa: E402
import time                                       # noqa: E402

fails = []


def step(name, fn, *a, **kw):
    try:
        r = fn(*a, **kw)
        print(f"  [OK]   {name}")
        return r
    except Exception as e:  # noqa: BLE001
        tb = traceback.format_exc().strip().splitlines()
        fails.append((name, f"{e!r} @ {tb[-3].strip() if len(tb) > 2 else ''}"))
        print(f"  [FAIL] {name}: {e!r}")
        return None


import shutil                                     # noqa: E402

shutil.rmtree(_AUDIT_LIB, ignore_errors=True)
os.makedirs(os.path.join(_AUDIT_LIB, "木妖"), exist_ok=True)

import cv2                                        # noqa: E402
from core.imgio import imread_u, imwrite_u        # noqa: E402
from ui.app import KingsmanUI                     # noqa: E402

try:
    _fr = imread_u(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "frames", "test_last.png"))
    if _fr is not None:
        imwrite_u(os.path.join(_AUDIT_LIB, "木妖", "crop01.bmp"),
                  _fr[560:620, 1140:1206])
except Exception:  # noqa: BLE001
    pass

root = tk.Tk()
root.geometry("1600x950")
app = step("建主窗", KingsmanUI, root)
if app is None:
    print("\n建窗就失败, 不继续")
    sys.exit(1)

for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.15)

app._append = lambda s, tag=None: None      # 静音日志

# ---------------- 1) 十页全开 ----------------
print("\n[1] 十页切换")
pages = app.nb._items if hasattr(app, "nb") else []
for title, _w in pages:
    step(f"切页 {title}", app._goto_page, str(title))
    for _ in range(2):
        root.update_idletasks()
        root.update()

# ---------------- 2) 怪物模板页动作 ----------------
print("\n[2] 怪物模板页动作")
app._goto_page("怪物模板")
for _ in range(3):
    root.update_idletasks()
    root.update()

step("刷新清单", app._mob2_refresh)
step("地图下拉候选", app._mobtpl_maps)
step("切图(野猪的领土)", lambda: (app.v_mobtpl_map.set("野猪的领土"),
                              app._mobtpl_pick_map()))
step("按攻略库建清单", app._mob2_seed_from_guide)
step("建目录 木妖", lambda: (app.v_mob2_q.set("木妖"), app._mob2_new_dir()))
step("加入本图(木妖)", app._mob2_add, "木妖")
step("选中(木妖)", app._mob2_select, "木妖")
step("自动定阈值", app._mob2_autothr)
step("检查缩放", app._mob2_check_scale)
step("热更新检测器", app._mob2_apply_live, "审计")

# 框选(打桩 ROI, 不弹窗)
_cv_roi = cv2.selectROI
cv2.selectROI = lambda win, img, *a, **kw: (760, 373, 44, 40)
cv2.destroyWindow = lambda *a, **k: None
step("框选加模板", app._mob2_crop_tpl)
cv2.selectROI = _cv_roi

step("移除本图(木妖)", app._mob2_del, "木妖")
step("刷新清单2", app._mob2_refresh)

# ---------------- 3) 其他页面的关键动作 ----------------
print("\n[3] 其他页面动作")
step("切页 运行预览", app._goto_page, "运行预览")
step("预览打开", app._pv_open)
for _ in range(4):
    root.update_idletasks()
    root.update()
    time.sleep(0.1)
step("预览关闭", app._pv_close)

step("切页 路线", app._goto_page, "路线")
step("切页 地图诊断", app._goto_page, "地图诊断")
step("切页 战斗参数", app._goto_page, "战斗参数")
step("切页 高级参数", app._goto_page, "高级参数")
step("切页 设置", app._goto_page, "设置")
step("保存参数", app._save)

# ---------------- 4) 检测器工厂在各种库状态下 ----------------
print("\n[4] 检测器工厂")
from farm.runner import load_config               # noqa: E402
from vision import moblib                          # noqa: E402

cfg = load_config("config/farm.yaml")
step("lib_dir 解析", moblib.lib_dir, cfg)
step("读清单", moblib.get_selection, moblib.lib_dir(cfg))
step("读阈值", moblib.load_thresholds, moblib.lib_dir(cfg))
step("读尺度", moblib.load_scales_map, moblib.lib_dir(cfg))
step("按图选怪(野猪)", moblib.ensure_selection, cfg, "野猪的领土", verbose=False)
d = step("建检测器(完整 cfg)", moblib.make_detector, cfg, verbose=False)
if d is not None:
    step("检测一次", lambda: d.detect(
        __import__("numpy").zeros((1080, 1920, 3), "uint8")))
    d.close()
step("空库建检测器", moblib.make_detector,
     {"mob": {"lib_dir": os.path.join(ROOT, "eval", "_empty_lib"),
              "library": True, "enabled": True}}, verbose=False)

# ---------------- 5) 会话启动(无采集卡 -> 必须优雅失败, 不许真跑) ----------------
print("\n[5] 会话启动(应优雅失败)")
import threading                                   # noqa: E402
from farm.runner import Session                    # noqa: E402

s = Session(load_config("config/farm.yaml"), minutes=0,
            stop=threading.Event())
th = threading.Thread(target=s.run, daemon=True)
err = step("启动会话线程", th.start)
if err is None:
    th.join(timeout=30)
    print(f"     rc={s.rc} error={s.error!r}")
    if s.rc == 0 and not s.error:
        fails.append(("会话在无采集卡时竟然跑起来了",
                      "NO_CAPTURE 守卫失效 (会抢用户的卡)"))
    else:
        print("     [OK]   无采集卡时按预期失败退出")

# ---------------- 收尾 ----------------
try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass

print("\n" + "=" * 60)
if fails:
    print(f"AUDIT FAIL: {len(fails)} 处")
    for name, why in fails:
        print(f"  - {name}: {why}")
    sys.exit(1)
print("AUDIT PASS: 全程序动作无异常")
sys.exit(0)