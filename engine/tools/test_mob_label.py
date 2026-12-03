# -*- coding: utf-8 -*-
"""标注工具自测 (不弹窗, 只验证数据链路): 加载帧 -> 加框 -> 保存 -> 回读 -> 评测能读到"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import tkinter as tk  # noqa: E402

import mob_label  # noqa: E402

ok = []


def chk(cond, msg):
    ok.append(bool(cond))
    print(("  [OK] " if cond else "  [!!] ") + msg)


root = tk.Tk()
root.withdraw()          # 不显示窗口, 只跑逻辑
app = mob_label.App(root)
root.update()

chk(bool(app.frames), f"扫到 {len(app.frames)} 张可标定帧")
if not app.frames:
    print("FAIL 1  ['没有帧']")
    raise SystemExit(0)

# 挑一张真帧 (test_last.png 优先)
idx = app.frames.index("test_last.png") if "test_last.png" in app.frames else 0
app.load(idx)
chk(app.img is not None, f"加载 {app.name} {app.img.shape if app.img is not None else '-'}")
chk(app.scale > 0 and app._photo is not None, f"视图就绪 scale={app.scale:.3f}")

# 自测用临时文件名, 绝不覆盖真实标定
_FAKE = "_selftest.png"
app.name = _FAKE
app.boxes = []
app._undo = []
for bx in ([256, 412, 74, 66], [1414, 934, 34, 28], [540, 948, 40, 20]):
    app._undo.append(list(app.boxes))
    app.boxes.append({"cls": app.cls_var.get(), "box": list(bx)})
app.dirty = True
chk(len(app.boxes) == 3, "程序加 3 个框")

# 删一个 + 撤销
app.sel = 2
app.del_sel()
chk(len(app.boxes) == 2, "删选中 -> 2 个")
app.undo()
chk(len(app.boxes) == 3, "撤销 -> 回到 3 个")

# 保存
app.save(quiet=False)
p = app.label_path()
chk(os.path.isfile(p), f"写出 {os.path.relpath(p, ROOT)}")
j = json.load(open(p, encoding="utf-8"))
chk(j.get("frame") in ("frames/" + app.name, "frames_label/" + app.name),
    f"frame 字段 = {j.get('frame')}")
chk(len(j.get("mobs") or []) == 3, f"mobs = {len(j.get('mobs') or [])} 个")
chk(all(isinstance(m["box"], list) and len(m["box"]) == 4 for m in j["mobs"]),
    "每个 box 都是 [x,y,w,h]")
chk(not os.path.isfile(p + ".tmp"), "临时文件已 rename (原子写)")

prog = os.path.join(ROOT, "eval", "progress.json")
chk(os.path.isfile(prog), "写出 eval/progress.json")
pj = json.load(open(prog, encoding="utf-8"))
chk(pj.get("total_mobs", 0) >= 3, f"进度统计 total_mobs={pj.get('total_mobs')} 帧数={pj.get('n_frames')}")
chk(not os.path.isfile(os.path.join(ROOT, "eval", "labels", "progress.json")),
    "progress 没放进 labels/ (否则评测会把它当标定文件读崩)")

# 回读 + 撤销标记空帧
app.boxes, had = app.load_labels(app.name)
chk(had and len(app.boxes) == 3, "回读得到 3 个框")

# 坐标映射自检: 画面中心 <-> 图像坐标
# 窗口 withdrawn 时 canvas 尺寸不成立, 用合成参数直接验换算公式
app.scale = 0.5
app.ox, app.oy = 100.0, 50.0
ix, iy = app.to_img(100 + 200 * 0.5, 50 + 120 * 0.5)
chk(abs(ix - 200) < 1e-6 and abs(iy - 120) < 1e-6,
    f"坐标映射正确 (画布(200,170)->图像({ix:.1f},{iy:.1f}), 期望 (200,120))")

# 清掉自测产物 (不污染 eval/)
try:
    for _p in (app.label_path(_FAKE),):
        if os.path.isfile(_p):
            os.remove(_p)
    if os.path.isfile(prog):
        import json as _j
        _d = _j.load(open(prog, encoding="utf-8"))
        _d.get("frames", {}).pop(_FAKE, None)
        _d["n_frames"] = len(_d.get("frames") or {})
        _d["total_mobs"] = sum((_d.get("frames") or {}).values())
        _j.dump(_d, open(prog, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
except Exception:  # noqa: BLE001
    pass

root.destroy()
print(f"\nLABEL TOOL SMOKE {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
raise SystemExit(0 if all(ok) else 1)