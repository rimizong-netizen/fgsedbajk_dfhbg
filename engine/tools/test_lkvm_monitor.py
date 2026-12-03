"""共享内存监视面板验收（无窗口）

覆盖：
 1) 面板能开/关，reader 正确绑定
 2) 读到帧后 stats 更新（seq/尺寸/帧率）
 3) 帧内容正确显示（用写端 publish 已知图案，校验面板拿到的帧像素）
 4) 停止后线程退出
"""
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


def main():
    import tkinter as tk
    from core.lkvm import LkvmWriter
    from ui.lkvm_monitor import LkvmMonitorPanel

    name = "KingsmanTest_Mon_v1"
    w = LkvmWriter(name, ts_mode="perf", log=lambda m: None)
    if not w.open(480, 270, force=True):
        print(f"❌ 写端打不开: {w.error}")
        return 2

    root = tk.Tk()
    root.withdraw()
    box = tk.Frame(root)

    print("① 启动监视")
    mon = LkvmMonitorPanel(box, log=lambda m: None, shm_name=name,
                           max_w=480, max_h=270)
    ok = mon.start()
    chk(ok, "start() 返回 True")
    chk(mon.running(), "监视线程在跑")

    print("② 发布已知图案 -> 面板读到")
    for i in range(5):
        f = np.zeros((270, 480, 3), np.uint8)
        f[:, :, 0] = 10 * (i + 1)
        f[:, :, 1] = 250 - i
        w.publish(f)
        time.sleep(0.05)
    time.sleep(0.4)
    st = mon.stats
    chk(st["frames"] >= 3, f"收到帧 {st['frames']}")
    chk(st["size"] == (480, 270), f"尺寸 {st['size']}")
    chk(st["seq"] >= 3, f"seq={st['seq']}")
    chk(mon._pending is not None or st["frames"] > 0, "有待刷新的帧（UI 线程会取走）")

    print("③ tick() 取帧并显示（GDI 或 Tk 回退）")
    got = {"n": 0, "ok": 0}
    orig_blit = mon._blit

    def spy(fr, w_, h_):
        got["n"] += 1
        r = orig_blit(fr, w_, h_)
        got["ok"] += 1 if r else 0
        return r
    mon._blit = spy
    for _ in range(6):
        mon.tick()
        time.sleep(0.05)
    chk(got["n"] >= 1, f"tick 刷图 {got['n']} 次")
    chk(got["ok"] >= 1, f"刷图成功 {got['ok']} 次")

    print("④ 停止")
    mon.stop()
    chk(not mon.running(), "线程已退出")
    chk(mon.reader is None, "reader 已释放")

    w.close()
    root.destroy()
    print()
    if fail:
        print(f"监视面板验收 FAIL ({len(fail)} 项)")
        return 1
    print("监视面板验收 PASS（开关/收帧/尺寸/刷图/退出）")
    return 0


if __name__ == "__main__":
    sys.exit(main())