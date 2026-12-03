"""远端闭环标定：用游戏机上的光标探针（game_cursor_probe.ps1）读真实坐标

前提：游戏机交互桌面里已运行 tools\\game_cursor_probe.ps1（每 40ms 写 C:\\Users\\Public\\km_cursor.txt）

用法（在分析机、engine 目录）：
    .venv\\Scripts\\python.exe tools\\remote_abs_calibrate.py            # 只测不写配置
    .venv\\Scripts\\python.exe tools\\remote_abs_calibrate.py --write    # 测完把 abs_gain 写进 device.local.yaml
    .venv\\Scripts\\python.exe tools\\remote_abs_calibrate.py --repeat 3 # 3 次撞角->中心，检查重合

做三件事：
 1) 撞角后读真实坐标（应≈0,0）—— 验证 home_cursor 真的顶到角
 2) 发一条已知位移（默认 +600,0）读真实坐标 —— 算真实增益 gain = 实测/指令
 3) 连续 N 次「撞角 -> 中心(960,540)」读真实坐标 —— 看落点是否重合（像素级）
"""
import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

HOST = os.environ.get("GAME_PC", "192.168.31.182")
USER = os.environ.get("GAME_USER", "Administrator")
KEY = os.path.expanduser(r"~\.ssh\id_ed25519_kingsman")
PROBE = r"C:\Users\Public\km_cursor.txt"


def ssh(cmd: str, timeout=15) -> str:
    r = subprocess.run(["ssh", "-i", KEY, "-o", "BatchMode=yes",
                        "-o", f"ConnectTimeout=8", f"{USER}@{HOST}", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def cursor() -> tuple:
    """读远端光标坐标；读不到返回 (-1,-1)"""
    out = ssh(f'cmd /c type {PROBE}')
    for line in out.splitlines():
        line = line.strip()
        if "," in line and line.replace(",", "").isdigit():
            a, b = line.split(",")[:2]
            return int(a), int(b)
    return (-1, -1)


def sample(seconds: float = 1.0) -> list:
    """一次 SSH 在远端连续采样（每 ~40ms），返回 [(x,y), ...]"""
    sh = ('powershell -NoProfile -Command "'
          f'$e=[DateTime]::UtcNow.AddSeconds({seconds}); '
          'while([DateTime]::UtcNow -lt $e){ '
          r'if(Test-Path C:\Users\Public\km_cursor.txt){ (Get-Content C:\Users\Public\km_cursor.txt -Raw) }; '
          'Start-Sleep -Milliseconds 40 }"')
    out = ssh(sh, timeout=max(15, int(seconds) + 10))
    pts = []
    for line in out.splitlines():
        line = line.strip()
        if "," in line:
            a, b = line.split(",")[:2]
            try:
                pts.append((int(a), int(b)))
            except ValueError:
                pass
    return pts


def settle(seconds: float = 1.0, quiet: int = 3):
    """等光标停稳：连续 quiet 次采样相同 -> 返回该坐标；否则返回最后一次"""
    pts = sample(seconds)
    if not pts:
        return (-1, -1)
    last = pts[-1]
    n = 0
    for p in reversed(pts):
        if p == last:
            n += 1
            if n >= quiet:
                return last
        else:
            break
    return last


def wait_pos(target, tol=3, timeout=1.5):
    """等到光标≈target（或超时），返回最终坐标"""
    t0 = time.monotonic()
    last = (-1, -1)
    while time.monotonic() - t0 < timeout:
        last = cursor()
        if last[0] >= 0 and abs(last[0] - target[0]) <= tol and abs(last[1] - target[1]) <= tol:
            return last
        time.sleep(0.05)
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, nargs=2, default=[960, 540])
    ap.add_argument("--probe-move", type=int, nargs=2, default=[600, 0])
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    p = cursor()
    if p[0] < 0:
        print(f"❌ 读不到远端光标坐标（{PROBE}）")
        print("   请在游戏机交互桌面里运行：")
        print(r"   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\Administrator\Desktop\game_cursor_probe.ps1")
        return 2
    print(f"  探针正常，当前光标 {p}")

    from core.injector import Injector
    inj = Injector()
    if not inj.connect():
        print("❌ KMBOX 连接失败")
        return 2
    print(f"  配置: step={inj.abs_step_px} pace={inj.abs_pace_ms} "
          f"home_step={inj.abs_home_step_px} gain={inj.abs_gain}")

    # ---- 1) 撞角是否真到角 ----
    print("\n=== ① 撞角 ===")
    inj.home_cursor()
    time.sleep(0.15)
    pos = settle(0.8)
    print(f"  撞角后真实坐标 = {pos}   （期望 ≈ (0,0)）")

    # ---- 2) 单发已知位移 -> 真实增益 ----
    print("\n=== ② 增益 ===")
    dx, dy = a.probe_move
    base = settle(0.8)
    inj._drain_sock()
    if hasattr(inj, "_fire_move"):
        inj._fire_move(dx, dy)
    else:
        inj.client.move(dx, dy)
    after = settle(0.8)
    mx, my = after[0] - base[0], after[1] - base[1]
    gain_x = mx / dx if dx else float("nan")
    print(f"  指令 ({dx},{dy}) -> 实际 ({mx},{my})   增益 x={gain_x:.3f}")
    gain = gain_x

    # ---- 3) N 次「撞角 -> 目标」落点重合度 ----
    print(f"\n=== ③ {a.repeat} 次撞角 -> {tuple(a.target)} ===")
    lands = []
    for i in range(1, a.repeat + 1):
        inj.home_cursor()
        time.sleep(0.1)
        home_pos = settle(0.6)
        inj.abs_snap(a.target[0], a.target[1])
        land = settle(1.2)
        lands.append(land)
        print(f"  #{i}: 撞角后 {home_pos}  落点 {land}")

    if lands:
        xs = [p[0] for p in lands]
        ys = [p[1] for p in lands]
        print(f"\n  落点范围: x {min(xs)}~{max(xs)}  y {min(ys)}~{max(ys)}  "
              f"(极差 {max(xs)-min(xs)}, {max(ys)-min(ys)} px)")
        if max(xs) - min(xs) <= 2 and max(ys) - min(ys) <= 2:
            print("  ✅ 落点重合（≤2px）")
        else:
            print("  ❌ 落点不重合 -> 把上面的数字发我")

    if a.write and gain == gain and 0.05 < gain < 5:
        p2 = os.path.join("config", "device.local.yaml")
        import io
        cur = io.open(p2, encoding="utf-8").read() if os.path.exists(p2) else "kmbox:\n"
        if "abs_gain:" in cur:
            import re
            cur = re.sub(r"^\s+abs_gain:.*$", f"  abs_gain: {gain:.3f}", cur, flags=re.M)
        else:
            cur = cur.rstrip("\n") + f"\n  abs_gain: {gain:.3f}\n"
        io.open(p2, "w", encoding="utf-8", newline="\n").write(cur)
        print(f"\n  已写入 config/device.local.yaml: abs_gain = {gain:.3f}")

    try:
        inj.close()
    except Exception:                              # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())