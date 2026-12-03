"""证据工具：小游戏里"鼠标到底是谁在动"

背景（07:09 那局的实测）：
  我们向盒子发了 1145 条 move（dry=0），但游戏机上的 **系统光标在整个 22s 里一动不动**
  （采样 4400 点，静止段 (1593,565) 持续 96.8s，完全覆盖那局）
  -> 说明游戏把系统光标"锁定/停放"了，它自己吃的是**相对增量**（raw input）。
  -> 所以"把系统光标搬到目标点"这种绝对定位对游戏无效。

本工具用来量出这三点：
  1) 发一条已知增量（默认 +300,0）后，**画面里那个指针**是否移动、移动了多少（用捕获卡差分测）
  2) 系统光标（SSH 探针）是否保持冻结
  3) 由此得出"游戏指针增益" gain_game = 实测画面位移 / 下发增量

用法（小游戏接管中运行；UM 侧正常在打）：
    .venv\\Scripts\\python.exe tools\\probe_game_pointer.py --dx 300 --dy 0
    .venv\\Scripts\\python.exe tools\\probe_game_pointer.py --repeat 3      # 连测 3 次看重复性

输出：
    logs/gp_probe_<时间>.txt   每条的：下发增量、画面位移、系统光标前后位置
    logs/gp_<时间>_a.png/_b.png  差分用的两帧
"""
import argparse
import os
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

KEY = os.path.expanduser(r"~\.ssh\id_ed25519_kingsman")
HOST = os.environ.get("GAME_PC", "192.168.31.182")
USER = os.environ.get("GAME_USER", "Administrator")


def cursor_pos():
    r = subprocess.run(["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
                        f"{USER}@{HOST}", "cmd /c type C:\\Users\\Public\\km_cursor.txt"],
                       capture_output=True, text=True, timeout=20)
    for line in (r.stdout or "").splitlines():
        p = line.strip().split(",")
        if len(p) >= 2 and p[0].isdigit():
            return int(p[0]), int(p[1])
    return (-1, -1)


def grab(cap, warm=0.15):
    time.sleep(warm)
    f, seq, _ = cap.latest()
    if f is None:
        return None
    return f.copy()


def moved_blobs(a, b, thresh=18, min_area=12):
    """返回 (旧位置, 新位置) 的质心；差分里最大的两块"""
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.int16)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.int16)
    d = np.abs(gb - ga).astype(np.uint8)
    d = cv2.threshold(d, thresh, 255, cv2.THRESH_BINARY)[1]
    d = cv2.dilate(d, np.ones((3, 3), np.uint8), iterations=1)
    n, lab, stats, cents = cv2.connectedComponentsWithStats(d, connectivity=8)
    blobs = []
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area >= min_area:
            blobs.append((area, cents[i][0], cents[i][1]))
    blobs.sort(reverse=True)
    return blobs[:4]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dx", type=int, default=300)
    ap.add_argument("--dy", type=int, default=0)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--gap", type=float, default=0.6)
    a = ap.parse_args()

    from core.capture import CaptureThread
    from core.injector import Injector

    cap = CaptureThread("config/device.yaml")
    if not cap.acquire("gp_probe"):
        print("❌ 采集卡打不开")
        return 2
    inj = Injector()
    if not inj.connect():
        print("❌ KMBOX 连接失败")
        return 2

    stamp = time.strftime("%Y%m%d_%H%M%S")
    outp = os.path.join("logs", f"gp_probe_{stamp}.txt")
    os.makedirs("logs", exist_ok=True)
    fh = open(outp, "w", encoding="utf-8")
    fh.write("idx,dx,dy,sys_x0,sys_y0,sys_x1,sys_y1,blob_n,blob0_x,blob0_y,blob1_x,blob1_y\n")

    print(f"  下发增量 ({a.dx},{a.dy}) × {a.repeat}；系统光标前后位置也会记录")
    for i in range(1, a.repeat + 1):
        p0 = cursor_pos()
        fa = grab(cap, 0.2)
        inj.client.move(a.dx, a.dy)
        fb = grab(cap, a.gap)
        p1 = cursor_pos()
        blobs = moved_blobs(fa, fb) if (fa is not None and fb is not None) else []
        b0 = blobs[0] if len(blobs) > 0 else (0, -1, -1)
        b1 = blobs[1] if len(blobs) > 1 else (0, -1, -1)
        fh.write(f"{i},{a.dx},{a.dy},{p0[0]},{p0[1]},{p1[0]},{p1[1]},"
                 f"{len(blobs)},{b0[1]:.0f},{b0[2]:.0f},{b1[1]:.0f},{b1[2]:.0f}\n")
        fh.flush()
        if fa is not None and fb is not None:
            cv2.imwrite(os.path.join("logs", f"gp_{stamp}_{i}_a.png"), fa)
            cv2.imwrite(os.path.join("logs", f"gp_{stamp}_{i}_b.png"), fb)
        dx_sys = p1[0] - p0[0] if (p0[0] >= 0 and p1[0] >= 0) else None
        dy_sys = p1[1] - p0[1] if (p0[1] >= 0 and p1[1] >= 0) else None
        print(f"  #{i}: 系统光标 {p0} -> {p1}  (Δ={dx_sys},{dy_sys})  画面移动块 {len(blobs)} 个")
        if len(blobs) >= 2:
            mx = b1[1] - b0[1]
            my = b1[2] - b0[2]
            print(f"       画面两块的位移 ≈ ({mx:+.0f},{my:+.0f}) "
                  f"→ 游戏指针增益 gain=(%.2f,%.2f)" % (mx / a.dx if a.dx else 0,
                                                     my / a.dy if a.dy else 0))
        elif len(blobs) == 1:
            print(f"       只检测到 1 个块（{blobs[0][1]:.0f},{blobs[0][2]:.0f}）——指针可能被游戏隐藏")
        else:
            print("       画面无变化（指针可能被隐藏/黑屏）")
        time.sleep(0.25)

    fh.close()
    try:
        inj.close()
    except Exception:                              # noqa: BLE001
        pass
    cap.stop()
    print(f"\n  记录写入 {outp}")
    print("  判读：")
    print("   · 系统光标 Δ≈0 且画面块位移≈下发增量 → 游戏吃相对增量，增益≈1 → 应改『相对控制』")
    print("   · 系统光标 Δ≈下发增量 → 游戏跟系统光标走（绝对可用）")
    print("   · 两者都≈0 → 该阶段游戏完全不吃鼠标输入")
    return 0


if __name__ == "__main__":
    sys.exit(main())