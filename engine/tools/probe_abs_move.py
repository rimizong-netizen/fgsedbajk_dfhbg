r"""肉眼确认盒子固件 move_to 是否准确：依次去 5 个已知点。

用法（先关挂机/桥接）：
    .venv\Scripts\python.exe tools\probe_abs_move.py
观察鼠标是否精确停在这些位置（屏幕 1920x1080）：
    (100,100)  (1820,100)  (1820,980)  (100,980)  (960,540)
每点间隔 1.5s，最后回到 (960,540)。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.injector import Injector  # noqa: E402

POINTS = [(100, 100), (1820, 100), (1820, 980), (100, 980), (960, 540)]


def main():
    inj = Injector()
    if not inj.connect():
        print("连接 KMBOX 失败")
        return 1
    print(f"abs_move={inj.abs_move}  屏幕 {inj.screen_w}x{inj.screen_h}")
    inj.hard_release_all()
    for i, (x, y) in enumerate(POINTS, 1):
        ok = inj.abs_move_to(x, y)
        print(f"  {i}. move_to({x},{y}) -> {ok}")
        time.sleep(1.5)
    print("如果 5 个点都精确落位 -> abs_move=auto 可用；否则把 abs_move 改回 relative")
    return 0


if __name__ == "__main__":
    sys.exit(main())
