"""高频采样游戏机光标（单条 SSH 流式读取，目标 25~30Hz）

比 sample_cursor_live.ps1 快 4 倍：远端用 [IO.File]::ReadAllText + 显式 flush，
本地用 Python 逐行读管道并打时间戳。

用法：
    .venv\\Scripts\\python.exe tools\\cursor_stream.py --seconds 30
输出：
    logs/km_stream.csv   recv_ms,x,y
"""
import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

KEY = os.path.expanduser(r"~\.ssh\id_ed25519_kingsman")
HOST = os.environ.get("GAME_PC", "192.168.31.182")
USER = os.environ.get("GAME_USER", "Administrator")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--out", default=os.path.join("logs", "km_stream.csv"))
    ap.add_argument("--hz", type=int, default=25)
    a = ap.parse_args()

    period = max(5, int(1000 / a.hz))
    ps = (
        "powershell -NoProfile -Command \""
        "$p='C:\\\\Users\\\\Public\\\\km_cursor.txt'; "
        f"$e=(Get-Date).AddSeconds({a.seconds}); "
        "while((Get-Date) -lt $e){ "
        "try{ $t=[IO.File]::ReadAllText($p); "
        "[Console]::Out.WriteLine($t); [Console]::Out.Flush() }catch{} "
        f"Start-Sleep -Milliseconds {period} }}\""
    )
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    fh = open(a.out, "w", encoding="utf-8")
    fh.write("recv_ms,x,y\n")
    proc = subprocess.Popen(["ssh", "-i", KEY, "-o", "BatchMode=yes",
                             "-o", "ConnectTimeout=8", f"{USER}@{HOST}", ps],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, bufsize=1)
    t0 = time.monotonic()
    n = 0
    try:
        for line in proc.stdout:
            line = line.strip()
            if "," in line:
                parts = line.split(",")
                if len(parts) >= 2 and parts[0].strip().isdigit():
                    fh.write(f"{(time.monotonic()-t0)*1000:.0f},{parts[0].strip()},{parts[1].strip()}\n")
                    n += 1
    finally:
        try:
            proc.kill()
        except Exception:                          # noqa: BLE001
            pass
        fh.close()
    dur = time.monotonic() - t0
    print(f"  采样 {n} 点 / {dur:.1f}s = {n/max(1e-9,dur):.1f} Hz -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())