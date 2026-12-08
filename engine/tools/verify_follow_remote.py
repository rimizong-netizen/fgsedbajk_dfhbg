"""端到端验证桥接跟随路径：用 InjectorPointer.absolute_frame 按 30Hz 喂一条轨迹，
中途读几次游戏机光标，看落点是否跟着轨迹走（这正是 UM 桥接的做法）。"""
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, r"C:\Users\Administrator\Desktop\kingsman\engine")
os.chdir(r"C:\Users\Administrator\Desktop\kingsman\engine")
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
KEY = os.path.expanduser(r"~\.ssh\id_ed25519_kingsman")
HOST = "Administrator@192.168.31.182"

PATH = [(700, 500), (900, 520), (1100, 600), (1200, 750), (1100, 850),
        (900, 880), (700, 830), (600, 700), (700, 550)]


def sh(cmd, timeout=25):
    p = subprocess.run([SSH, "-i", KEY, "-o", "StrictHostKeyChecking=no", HOST, cmd],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="ignore", timeout=timeout)
    return (p.stdout or "").strip()


def read_cursor():
    first = sh("type C:\\Users\\Public\\cur.txt")
    sh("schtasks /run /tn kprobeOnce")
    for _ in range(10):
        time.sleep(0.3)
        txt = sh("type C:\\Users\\Public\\cur.txt")
        if txt and txt != first:
            try:
                x, y = txt.split(",")[:2]
                return int(x), int(y)
            except Exception:                     # noqa: BLE001
                pass
    return None


def main():
    from core.injector import Injector
    from farm.um_bridge import InjectorPointer

    inj = Injector()
    if not inj.connect():
        return 1
    inj.hard_release_all(quiet=True)
    ptr = InjectorPointer(inj)

    stop = {"v": False}

    def feeder():
        while not stop["v"]:
            for (x, y) in PATH:
                if stop["v"]:
                    break
                try:
                    ptr.absolute_frame(x, y)
                except Exception as e:             # noqa: BLE001
                    print("  move 异常:", e)
                time.sleep(1 / 30)

    th = threading.Thread(target=feeder, daemon=True)
    th.start()
    print("30Hz 喂轨迹中，2 秒后开始采样…")
    time.sleep(2)
    for i in range(4):
        c = read_cursor()
        print(f"  采样{i + 1}: 游戏机光标={c}  (轨迹范围 x 600~1200, y 500~880)")
        time.sleep(1.2)
    stop["v"] = True
    time.sleep(0.3)
    print(f"  结束: abs_calls={getattr(inj, 'abs_calls', 0)} "
          f"skips={getattr(inj, 'abs_skips', 0)} fail={getattr(inj, 'abs_fail', 0)} "
          f"residual={getattr(inj, 'abs_residual', None)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())