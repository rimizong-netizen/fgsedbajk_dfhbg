# -*- coding: utf-8 -*-
"""鼠标绝对定位/点击 真机自检: 把 kmbox 光标挪到 (x,y) 并(可选)点一下, 然后**抓帧存图**。

用法 (挂机必须停, 采集卡要空出来):
  python tools/test_click.py 1138 558            # 挪到 (1138,558) + 点一下 + 抓帧
  python tools/test_click.py 1138 558 --move     # 只挪不点
  python tools/test_click.py 1138 558 --no-save  # 不抓帧 (预览开着时用)

产物: frames/click_probe.png —— **光标位置直接看得见**, 用来判定"有没有点歪"。
判读: 图里光标应正好在给定坐标 (会画一个红圈标出目标)。若在别处 ->
  - 完全没动 -> 盒子不认移动命令 (device.yaml kmbox.abs_move 试 auto/relative 互换)
  - 落在按比例缩放过的位置 -> screen_w/h 与 A 端桌面分辨率不符
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import cv2  # noqa: E402

from core.injector import Injector  # noqa: E402


def _grab(path):
    """从采集卡抓一帧 (画个红圈标出目标) -> True/False"""
    try:
        import yaml
        cfg = yaml.safe_load(open(os.path.join("config", "device.yaml"),
                                  encoding="utf-8"))["capture"]
        w, h = cfg["size"]
        cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
        if not cap.isOpened():
            print("  (抓帧失败: 采集卡打不开 — 挂机/预览还占着?)")
            return False
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
        cap.set(cv2.CAP_PROP_FPS, cfg.get("fps", 30))
        time.sleep(0.4)
        for _ in range(8):
            cap.read()
        ok, frame = cap.read()
        cap.release()
        if not ok:
            print("  (抓帧失败: 读不到帧)")
            return False
        cv2.imwrite(path, frame)
        print(f"  已存 {path} {frame.shape[1]}x{frame.shape[0]}")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"  (抓帧异常: {e})")
        return False


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only_move = "--move" in sys.argv
    no_save = "--no-save" in sys.argv
    if len(args) < 2:
        print(__doc__)
        return 2
    x, y = int(args[0]), int(args[1])

    inj = Injector()
    print(f"绝对鼠标: {inj.screen_w}x{inj.screen_h}  方式={inj.abs_move}  "
          f"settle={inj.mouse_settle * 1000:.0f}ms")
    print(f"目标 ({x},{y})  只挪不点={only_move}")
    if not inj.connect():
        print("FAIL: kmbox 连接失败")
        return 1
    try:
        t0 = time.perf_counter()
        inj.abs_move_to(x, y)
        if not only_move:
            inj.client.click("left", 60)
        dt = (time.perf_counter() - t0) * 1000
        print(f"OK: 已{'点击' if not only_move else '移动到'} ({x},{y})  用时 {dt:.0f}ms")
    finally:
        inj.close()

    if not no_save:
        os.makedirs("frames", exist_ok=True)
        _grab(os.path.join("frames", "click_probe.png"))
        print(f"请打开 frames/click_probe.png 看光标是否在 ({x},{y})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
