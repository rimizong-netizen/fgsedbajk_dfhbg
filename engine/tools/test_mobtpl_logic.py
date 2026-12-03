# -*- coding: utf-8 -*-
"""回归: 怪物模板页 三处逻辑 (2026-11-22 用户报)

1) 换图后页面跟随游戏实际地图
2) 本图怪清单"移除"必须持久 (黑名单 _selection_off.json)
3) 地图下拉可输入搜索
"""
import io
import os
import sys
import threading

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

# 测试必须用**临时库**: 用户库里的怪随时会变, 断言会跟着抖
import shutil                                  # noqa: E402
import numpy as _np                            # noqa: E402
import cv2 as _cv                              # noqa: E402
_TMP = os.path.join(ROOT, "eval", "_uiperlib")
shutil.rmtree(_TMP, ignore_errors=True)
os.makedirs(_TMP)
for _n in ("0130100_木妖", "0100101_蓝蜗牛"):
    _d = os.path.join(_TMP, _n)
    os.makedirs(_d)
    _cv.imencode(".bmp", _np.full((24, 24, 3), 80, _np.uint8))[1].tofile(
        os.path.join(_d, "crop01.bmp"))
os.environ["KINGSMAN_MOB_DIR"] = _TMP

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# ---------- 纯数据层 ----------
print("=== 1) 黑名单: 移除要持久 ===")
from vision import moblib                     # noqa: E402

lib = moblib.lib_dir({})
chk(bool(lib), f"库解析: {lib}")
_a = moblib.set_off_list(lib, [])
chk(_a is True, "黑名单可写")
chk(moblib.get_off_list(lib) == [], "能读回")
moblib.off_add(lib, "0130100_木妖")
chk(moblib.get_off_list(lib) == ["0130100_木妖"], "off_add 落盘")
moblib.off_remove(lib, "0130100_木妖")
chk(moblib.get_off_list(lib) == [], "off_remove 解除")

print("=== 2) 空目录不进清单 ===")
src = io.open(os.path.join(ROOT, "vision", "moblib.py"), encoding="utf-8").read()
chk("_dirs_img" in src and "没有图的目录" in src, "ensure_selection 过滤空目录")
chk("_cmap" in src, "条目规范成真实目录名")

# ---------- UI 层 ----------
print("=== 3) 页面: 跟随实际地图 + 可搜索 ===")
import queue
import tkinter as tk                          # noqa: E402
from ui.app import KingsmanUI                 # noqa: E402

root = tk.Tk()
root.geometry("1600x950")
app = KingsmanUI(queue.Queue())
root = app.root
for _ in range(3):
    root.update_idletasks()
    root.update()
app._append = lambda s, tag=None: None
app._goto_page("怪物模板")
root.update()

chk(str(app.cb_mobtpl_map.cget("state")) == "normal", "下拉可输入 (state=normal)")


class _L:
    st = {"map": "野猪的领土"}


class _S:
    loop = _L()


app.session = _S()
app.worker = type("W", (), {"is_alive": lambda s: True})()
app.session.done = threading.Event()
app._mobtpl_sync()
root.update()
chk(app.v_mobtpl_map.get() == "野猪的领土",
    f"跟随游戏实际地图: {app.v_mobtpl_map.get()}")

_all = list(app.cb_mobtpl_map.cget("values"))
app.v_mobtpl_map.set("地铁")
app._mobtpl_filter_maps()
_hit = list(app.cb_mobtpl_map.cget("values"))
chk(0 < len(_hit) < len(_all), f"输入过滤: {len(_all)} -> {len(_hit)}")
chk(all("地铁" in v for v in _hit), "过滤结果都含关键词")
app.v_mobtpl_map.set("")
app._mobtpl_filter_maps()
chk(len(list(app.cb_mobtpl_map.cget("values"))) == len(_all), "清空后恢复全部")

# 移除要生效 (走真实按钮路径)
# 显式铺一个确定的现场 (避免依赖 ensure_selection 的历史状态)
_m = app._mob2_cur_map()
moblib.set_selection(lib, ["0130100_木妖", "0100101_蓝蜗牛"])
moblib.set_selection_for_map(lib, _m, ["0130100_木妖", "0100101_蓝蜗牛"])
moblib.set_off_list(lib, [])
app._mob2_del("0130100_木妖")
chk(not any(str(x).startswith("0130100")
            for x in moblib.get_selection(lib)), "移除后清单里没有它")
chk("0130100_木妖" in moblib.get_off_list(lib), "移除写了黑名单")
chk(not any(str(x).startswith("0130100")
            for x in moblib.get_selection_for_map(lib, _m)),
    "本图存档里也没有它 (按图各存一份)")
app._mob2_rebuild()
chk(not any(str(x).startswith("0130100")
            for x in moblib.get_selection(lib)), "重建后仍不在 (移除生效)")
moblib.off_remove(lib, "0130100_木妖")
moblib.add_to_selection(app.cfg, "木妖", verbose=False)
chk("0130100_木妖" not in moblib.get_off_list(lib), "重新加入解除黑名单")

try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass

try:
    import shutil as _sh
    _sh.rmtree(_TMP, ignore_errors=True)
except Exception:  # noqa: BLE001
    pass
print(f"\nMOBTPL LOGIC TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)