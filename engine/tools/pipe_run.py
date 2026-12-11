# -*- coding: utf-8 -*-
"""tools/pipe_run.py —— 一次受控实测：启动挂机 N 分钟 -> 自动停 -> 交给 pipe_check 判定

用法（在你指定的“安全地图”下）:
    python tools/pipe_run.py --minutes 4 --tag step3
    python tools/pipe_run.py --minutes 4 --tag step3 --expect-atk-min 300

安全设计:
  · 总时长硬上限（--minutes，默认 4）
  · SIGTERM/terminate 收尾: 先结束 python 子进程，调用栈会走 Session.close()（硬释放+收尾）
  · 日志固定在 logs/pipe_<tag>_<时间>.log
  · 结束时立刻跑 pipe_check，返回它的退出码（0=PASS / 1=FAIL）
"""
from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.dirname(HERE)
PY = os.path.join(ENGINE, ".venv", "Scripts", "python.exe")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=4.0)
    ap.add_argument("--tag", default="pipe")
    ap.add_argument("--expect-atk-min", type=int, default=200)
    ap.add_argument("--keep-going", action="store_true",
                    help="PASS 后不退出（默认退出）")
    a = ap.parse_args()

    os.makedirs(os.path.join(ENGINE, "logs"), exist_ok=True)
    stamp = _dt.datetime.now().strftime("%m%d_%H%M%S")
    log = os.path.join(ENGINE, "logs", f"pipe_{a.tag}_{stamp}.log")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    # ---- 前置检查: 采集必须是"有画面"的, 否则这次实测毫无意义(会得到 INVALID) ----
    import subprocess as _sp
    probe = _sp.run([PY, "-X", "utf8", os.path.join("tools", "cap_probe.py"),
                     "--backend", "dshow", "--frames", "12"],
                    cwd=ENGINE, env=env, capture_output=True, text=True)
    pout = (probe.stdout or "") + (probe.stderr or "")
    print("[pipe] 采集预检:")
    for l in pout.splitlines():
        if ("READ" in l) or ("结论" in l):
            print("      ", l.strip())
    _lum = re.search(r"亮度 ([\d.]+)", pout)
    _black = ("一帧都没读到" in pout) or (_lum is not None and float(_lum.group(1)) < 30.0)
    if _black:
        print("[pipe] INVALID: 采集无画面(纯黑/读不到帧) -> 先修 HDMI/拔插采集卡, 本次不启动实测")
        return 2

    cmd = [PY, "-X", "utf8", os.path.join("tools", "run_farm.py"),
           "--minutes", str(a.minutes)]
    print(f"[pipe] 启动: {' '.join(cmd)}")
    print(f"[pipe] 日志: {log}")
    t0 = time.monotonic()
    with open(log, "w", encoding="utf-8", errors="ignore") as fh:
        proc = subprocess.Popen(cmd, cwd=ENGINE, env=env,
                                stdout=fh, stderr=subprocess.STDOUT)
        try:
            rc = proc.wait(timeout=a.minutes * 60 + 30)      # 多给 30s 收尾
            print(f"[pipe] 子进程自行结束 rc={rc}")
        except subprocess.TimeoutExpired:
            print("[pipe] 到时间 -> 结束会话")
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
    dur = time.monotonic() - t0
    print(f"[pipe] 实测时长 {dur:.0f}s ({dur / 60:.1f} min)")

    chk = [PY, "-X", "utf8", os.path.join("tools", "pipe_check.py"), log,
           "--expect-atk-min", str(a.expect_atk_min),
           "--min-minutes", str(a.minutes * 0.6),
           "--minutes", str(a.minutes)]
    r = subprocess.run(chk, cwd=ENGINE, env=env, capture_output=True, text=True)
    print(r.stdout.rstrip())
    if r.stderr.strip():
        print(r.stderr.rstrip(), file=sys.stderr)
    print(f"[pipe] 判定退出码={r.returncode} (0=PASS / 1=FAIL)")
    print(f"[pipe] 日志留档: {log}")
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())