# -*- coding: utf-8 -*-
"""回归: 每张图的怪清单必须各存一份 (重启/换图不串味)

用户实测 (2026-11-22): 在「遗迹之墓2」截了图、改好清单, 重启后清单变成别图的
(木妖/蓝蜗牛), 而界面显示的是遗迹之墓2。
根因: 清单只有全局一份 + 新图没模板时"沿用上次有效清单" -> 把别图的清单当成本图的。
"""
import io
import json
import os
import shutil
import sys

os.environ.pop("KINGSMAN_NO_MAPSELECT", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np                    # noqa: E402
import cv2                            # noqa: E402
from vision import moblib             # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# 造一个临时库: A 有图, B/C 是空目录
tmp = os.path.join(ROOT, "eval", "_maplib")
shutil.rmtree(tmp, ignore_errors=True)
os.makedirs(tmp)
for name, with_img in (("0100100_A", True), ("2230102_B", False),
                       ("4230125_C", False)):
    d = os.path.join(tmp, name)
    os.makedirs(d)
    if with_img:
        cv2.imencode(".bmp", np.full((24, 24, 3), 90, np.uint8))[1].tofile(
            os.path.join(d, "crop01.bmp"))


def cfg_for(m):
    return {"mob": {"lib_dir": tmp, "map": m}, "route": {"file": m}}


print("=== 1) 每图各存一份 ===")
moblib.set_selection_for_map(tmp, "图甲", ["0100100_A"])
moblib.set_selection_for_map(tmp, "图乙", [])
by = moblib.load_by_map(tmp)
print("  by_map:", json.dumps(by, ensure_ascii=False))
chk(by.get("图甲") == ["0100100_A"], "图甲 存住了")
chk(by.get("图乙") == [], "图乙 是空清单(独立)")

print("=== 2) 换图不串味 (图乙没有可用模板 -> 不许继承图甲的) ===")
sel = moblib.ensure_selection(cfg_for("图乙"), "图乙", verbose=True)
print("  图乙 解析结果:", sel)
chk(sel == [], f"图乙 不继承图甲的清单 (实际 {sel})")

print("=== 3) 换回图甲: 立刻恢复它自己的清单 ===")
sel2 = moblib.ensure_selection(cfg_for("图甲"), "图甲", verbose=True)
print("  图甲 解析结果:", sel2)
chk(sel2 == ["0100100_A"], f"图甲 恢复 (实际 {sel2})")

print("=== 4) 模拟重启 (新进程语义: 清掉内存态, 只靠落盘) ===")
moblib.set_selection(tmp, [])            # 全清, 模拟"重启后还没加载"
sel3 = moblib.ensure_selection(cfg_for("图甲"), "图甲", verbose=False)
chk(sel3 == ["0100100_A"], f"重启后仍恢复 (实际 {sel3})")

print("=== 5) 新图首次算清单 -> 落盘(figure=攻略库有的怪) ===")
os.makedirs(os.path.join(tmp, "4230125_C2"), exist_ok=True)
cv2.imencode(".bmp", np.full((20, 20, 3), 60, np.uint8))[1].tofile(
    os.path.join(tmp, "4230125_C2", "crop01.bmp"))
sel4 = moblib.ensure_selection(cfg_for("图丙"), "图丙", verbose=False)
print("  图丙 首次解析:", sel4)
chk("图丙" in moblib.load_by_map(tmp), "图丙 的清单已落盘 (下次重启直接读)")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\nPER-MAP SELECTION TEST {'PASS' if all(ok) else 'FAIL'} "
      f"({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)