"""逐步核对：home -> 读 -> 发送 -> 读（每次只在游戏机读，中间不做别的）"""
import os
import subprocess
import sys
import time

sys.path.insert(0, r"C:\Users\Administrator\Desktop\kingsman\engine")
os.chdir(r"C:\Users\Administrator\Desktop\kingsman\engine")
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
KEY = os.path.expanduser(r"~\.ssh\id_ed25519_kingsman")
HOST = "Administrator@192.168.31.182"


def sh(cmd, timeout=25):
    p = subprocess.run([SSH, "-i", KEY, "-o", "StrictHostKeyChecking=no", HOST, cmd],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="ignore", timeout=timeout)
    return (p.stdout or "").strip()


def read_cursor(tag=""):
    first = sh("type C:\\Users\\Public\\cur.txt")
    sh("schtasks /run /tn kprobeOnce")
    for _ in range(14):
        time.sleep(0.3)
        txt = sh("type C:\\Users\\Public\\cur.txt")
        if txt and txt != first:
            try:
                x, y, _ms = (txt.split(",") + ["", ""])[:3]
                print(f"    [{tag}] 读到 {x},{y} (触发前 {first})")
                return int(x), int(y)
            except Exception:                     # noqa: BLE001
                pass
    print(f"    [{tag}] 未刷新，沿用 {first}")
    try:
        x, y = first.split(",")[:2]
        return int(x), int(y)
    except Exception:                             # noqa: BLE001
        return None


def main():
    from core.injector import Injector
    inj = Injector()
    if not inj.connect():
        return 1
    inj.hard_release_all(quiet=True)
    for rnd in range(3):
        print(f"\n=== 第 {rnd + 1} 轮 ===")
        inj._abs_ok = False
        ok = inj.home_cursor()
        print(f"  home_cursor -> {ok}, _abs_xy={inj._abs_xy}")
        time.sleep(0.25)
        c0 = read_cursor("撞角后")
        inj.abs_snap(1600, 200, wait_settle=True)
        print(f"  abs_snap(1600,200): _abs_xy={inj._abs_xy}")
        time.sleep(0.25)
        c1 = read_cursor("发送后")
        print(f"  结果: 撞角后{c0} -> 发送后{c1}")
    return 0


if __name__ == "__main__":
    sys.exit(main())