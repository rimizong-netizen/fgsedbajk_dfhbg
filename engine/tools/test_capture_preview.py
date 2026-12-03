"""共享采集 + 预览叠加层的回归测试 (不碰真采集卡)

覆盖 (2026-11-24 修的那批 bug):
  [1] 共享采集: shared() 单例 / 消费方引用计数 / 没人才停设备
  [2] 多消费方限速: 挂机要满速时预览的降频不能把它压低
  [3] 健康状态: 无设备时必须报 open_failed, 而不是装作正常
  [4] 叠加层样式: 粗细/字号来自配置, 与预览缩放无关
  [5] _draw_box 统一坐标: 原图坐标 + k/ox/oy
  [6] _draw_name: 人物十字是**短十字**, 不再横贯整屏
"""
import io
import os
import sys

os.environ["KINGSMAN_NO_CAPTURE"] = "1"     # 绝不碰真设备
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2                                       # noqa: E402
import numpy as np                               # noqa: E402
import yaml                                      # noqa: E402

import core.capture as C                         # noqa: E402
from ui.preview import PreviewMixin as PreviewPage               # noqa: E402

PASS = []


def chk(cond, msg):
    if cond:
        PASS.append(msg)
        print(f"  [OK] {msg}")
    else:
        print(f"  [!!] {msg}")
        raise SystemExit(1)


print("=== 1) 共享采集: 单例 + 引用计数 ===")
a = C.shared()
b = C.shared()
chk(a is b, "shared() 返回同一实例 (预览/挂机不会各开一个设备)")
chk(C.shared_status()["state"] in ("idle",), f"未启动时状态={C.shared_status()['state']}")
a.acquire("farm")
a.acquire("preview")
chk(sorted(a.status()["consumers"]) == ["farm", "preview"],
    f"两个消费方都登记了 {a.status()['consumers']}")
a.release("preview")
chk(a.status()["consumers"] == ["farm"], "预览注销后挂机仍在")

print("\n=== 2) 限速: 最宽松者优先 ===")
a._shm_cfg = {}; a._shm_min_fps = 0   # 关掉共享内存帧率下限
a.set_fps(10, "preview")
chk(a._effective_fps() == 10.0, f"只有预览 10fps -> {a._effective_fps()}")
a.set_fps(None, "farm")
chk(a._effective_fps() is None, "挂机要满速 -> 不限速")
a.set_fps(5, "farm")
a.set_fps(10, "preview")
chk(a._effective_fps() == 10.0, f"都限速取较大值 -> {a._effective_fps()}")
a.release("farm")
chk(a.status()["consumers"] == [] and a.state == "idle",
    f"没人了才停设备 (state={a.state})")

print("\n=== 3) 没设备时状态要说实话 ===")
c = C.shared()
ok = c.acquire("probe")
chk(ok is False, "KINGSMAN_NO_CAPTURE=1 时 acquire 返回 False")
chk(c.status()["state"] == "open_failed",
    f"状态={c.status()['state']} detail={c.status()['detail']}")
chk("无信号" in c.status()["detail"] or "打不开" in c.status()["detail"],
    f"detail 是给人看的: {c.status()['detail']}")
c.release("probe")

print("\n=== 4) 叠加层样式: 来自配置, 与缩放无关 ===")


class _Stub:
    def __init__(self, cfg):
        self.cfg = cfg


cfg = yaml.safe_load(io.open(os.path.join(ROOT, "config", "farm.yaml"),
                            encoding="utf-8"))
st = PreviewPage._ov_style(_Stub(cfg))
chk(st["box_th"] == int(cfg["ui"]["overlay"]["box_th"]),
    f"box_th 来自配置 = {st['box_th']}")
chk(abs(st["font"] - float(cfg["ui"]["overlay"]["font"])) < 1e-6,
    f"font 来自配置 = {st['font']}")
st2 = PreviewPage._ov_style(_Stub({}))
chk(st2["box_th"] == 2 and abs(st2["font"] - 0.55) < 1e-6,
    f"配置缺失时用默认值 (box_th={st2['box_th']} font={st2['font']})")

print("\n=== 5) _draw_box: 原图坐标 + k/ox/oy, 粗细/字号可控 ===")
img = np.zeros((200, 300, 3), np.uint8)
PreviewPage._draw_box(img, (50, 40, 100, 60), (0, 0, 255), "mob 0.99",
                      k=1.0, ox=0, oy=0, th=2, font=0.55)
# 量"左边界"的横向线宽: 取框内部一行, 数左侧连续红像素
row = np.nonzero(img[70, :, 2] > 100)[0]
run = 0
for _x in row:
    if _x < 60 and (_x == row[0] or _x == row[row.tolist().index(_x)]):
        run += 1
left_run = len([x for x in row.tolist() if x < 60])
chk(0 < left_run <= 4, f"左边界线宽 ≤4 像素 (实测 {left_run})")
# 缩放 0.5 + 裁剪偏移: 框应该落在 (25-10, 20-5) 附近
img2 = np.zeros((200, 300, 3), np.uint8)
PreviewPage._draw_box(img2, (50, 40, 100, 60), (0, 0, 255), "m",
                      k=0.5, ox=10, oy=5, th=2, font=0.5)
# 只看"边框列/行"(该列/行累计点亮像素多), 忽略细笔画文字
_cols = np.nonzero((img2[:, :, 2] > 100).sum(axis=0) >= 8)[0]
_rows = np.nonzero((img2[:, :, 2] > 100).sum(axis=1) >= 8)[0]
# 用**右边/下边**边框定位 (左边/上边会被标签文字污染)
chk(abs(int(_cols.max()) - 65) <= 3 and abs(int(_rows.max()) - 45) <= 3,
    f"缩放+裁剪后框右边/下边 ≈(65,45) 实测 ({int(_cols.max())},{int(_rows.max())})")
chk(abs(int(_cols.min()) - 15) <= 3, f"左边框 ≈15 实测 {int(_cols.min())}")

print("\n=== 6) _draw_name: 短十字 + 统一样式 ===")
img3 = np.zeros((200, 300, 3), np.uint8)
PreviewPage._draw_name(img3, {"x": 60, "y": 50, "w": 40, "h": 20, "conf": 0.91},
                       (150, 120), k=1.0, ox=0, oy=0, style=st)
row = img3[120, :, 0]
lit_row = int((row > 100).sum())
chk(0 < lit_row <= 50, f"人物横线是短十字 (点亮像素 {lit_row} ≤ 50, 以前是横贯全屏)")
colr = img3[:, 150, 0]
chk(0 < int((colr > 100).sum()) <= 50, "竖线也是短的")
chk(int((img3[:, :, 0] > 100).sum()) > 0, "名牌框已画")

print(f"\nCAPTURE+PREVIEW TEST PASS ({len(PASS)} 项)")
for p in ("farm", "preview", "probe"):
    try:
        C.shared().release(p)
    except Exception:                                # noqa: BLE001
        pass