r"""测 move_to 的实际落点误差（在游戏机上运行，读 Windows 光标坐标）

不需要肉眼：用 GetCursorPos 直接读注入后的真实坐标，和期望坐标对比，
算出系统偏移，直接给出 device.yaml 里要填的 mouse_off_x / mouse_off_y。

用法（先关挂机与 UM 桥接，别让别的东西动鼠标）：
    .venv\Scripts\python.exe tools\measure_cursor.py
可选：想多测几轮
    .venv\Scripts\python.exe tools\measure_cursor.py --rounds 2
"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 物理像素，避免 125% 缩放误差
except Exception:                                     # noqa: BLE001
    pass

POINTS = [(100, 100), (1820, 100), (1820, 980), (100, 980), (960, 540),
          (400, 300), (1500, 800)]


def cursor_pos():
    import ctypes.wintypes as w
    pt = w.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def main():
    from core.injector import Injector

    rounds = 1
    if "--rounds" in sys.argv:
        try:
            rounds = max(1, int(sys.argv[sys.argv.index("--rounds") + 1]))
        except Exception:                             # noqa: BLE001
            rounds = 1
    inj = Injector()
    if not inj.connect():
        print("连接 KMBOX 失败")
        return 1
    print(f"abs_move={inj.abs_move}  屏幕 {inj.screen_w}x{inj.screen_h}  "
          f"mouse_off=({inj.mouse_off_x},{inj.mouse_off_y})")
    print(f"当前光标: {cursor_pos()}")
    inj.hard_release_all()

    rows = []
    for rd in range(rounds):
        print(f"\n=== 第 {rd + 1} 轮 ===")
        for x, y in POINTS:
            before = cursor_pos()
            ok = inj.abs_move_to(x, y)
            time.sleep(0.45)
            ax, ay = cursor_pos()
            dx, dy = ax - x, ay - y
            rows.append((x, y, ax, ay, dx, dy))
            print(f"  目标({x:4d},{y:4d}) 实际({ax:4d},{ay:4d}) 误差({dx:+4d},{dy:+4d}) "
                  f"ACK={ok}  移动前({before[0]},{before[1]})")

    if not rows:
        return 1
    ex = sum(r[4] for r in rows) / len(rows)
    ey = sum(r[5] for r in rows) / len(rows)
    mx = max(abs(r[4]) for r in rows)
    my = max(abs(r[5]) for r in rows)
    print("\n=== 汇总 ===")
    print(f"  平均误差 ({ex:+.1f}, {ey:+.1f})   最大误差 ({mx}, {my})")
    if mx <= 3 and my <= 3:
        print("  ✅ 固件 move_to 精确（误差 <=3px）-> 直接跑桥接，不需要补偿")
    else:
        print("  ⚠ 需要补偿：把下面两行填进 engine/config/device.yaml 的 kmbox 段")
        print(f"    mouse_off_x: {int(round(-ex))}")
        print(f"    mouse_off_y: {int(round(-ey))}")
        print("  （move_to 内部会做 +mouse_off 的预补偿，所以取负号）")
    return 0


if __name__ == "__main__":
    sys.exit(main())