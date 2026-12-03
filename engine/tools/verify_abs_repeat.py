"""撞角/首跳可复现性验证（连续 3 次：撞角 -> 屏幕中心 -> 回读内部状态）

用法（在 game PC 桌面上看光标，不用开游戏）:
    .venv\\Scripts\\python.exe tools\\verify_abs_repeat.py
    .venv\\Scripts\\python.exe tools\\verify_abs_repeat.py --times 3 --target 960 540

它会：
  1) 连续 times 次执行「撞角归零 -> 移动到 target」
  2) 每次打印：撞角报文数/耗时、首跳报文数/耗时、内部跟踪位、剩余差量
  3) 每次之间停 --gap 秒，方便你肉眼看 3 次落点是否完全重合
  4) 若带 --watch，会等你在终端输入回车再进入下一次（逐次核对）
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--times", type=int, default=3)
    ap.add_argument("--target", type=int, nargs=2, default=[960, 540])
    ap.add_argument("--gap", type=float, default=1.2)
    ap.add_argument("--watch", action="store_true", help="每次都等回车")
    a = ap.parse_args()

    from core.injector import Injector
    inj = Injector()
    if getattr(inj, "dry", False):
        print("❌ KINGSMAN_DRY=1 演练模式，不会真的动鼠标")
        return 2
    if not inj.connect():
        print("❌ KMBOX 连接失败")
        return 2

    print(f"  配置: step={inj.abs_step_px}px pace={inj.abs_pace_ms}ms "
          f"home_step={inj.abs_home_step_px}px home_total={inj.abs_home_total_px}px "
          f"gain={inj.abs_gain}")
    tx, ty = int(a.target[0]), int(a.target[1])
    rows = []
    for k in range(1, a.times + 1):
        print(f"\n=== 第 {k}/{a.times} 次 ===")
        r0 = getattr(inj, "abs_reports", 0)
        t0 = time.monotonic()
        ok = inj.home_cursor()
        home_ms = (time.monotonic() - t0) * 1000
        home_reports = getattr(inj, "abs_reports", 0) - r0
        print(f"  撞角: {ok}  报文={home_reports}  耗时={home_ms:.0f}ms  "
              f"跟踪位={inj._abs_xy}")

        r1 = getattr(inj, "abs_reports", 0)
        t1 = time.monotonic()
        n = 0
        while time.monotonic() - t1 < 3.0:
            inj.abs_snap(tx, ty)
            n += 1
            if inj._abs_xy == (tx, ty):
                break
            time.sleep(0.005)
        jump_ms = (time.monotonic() - t1) * 1000
        jump_reports = getattr(inj, "abs_reports", 0) - r1
        print(f"  首跳: 报文={jump_reports}  耗时={jump_ms:.0f}ms  "
              f"调用={n}  跟踪位={inj._abs_xy}  剩余={getattr(inj, 'abs_dist', None)}")
        rows.append((home_reports, jump_reports, jump_ms, inj._abs_xy))

        if k < a.times:
            if a.watch:
                input("  👀 看光标位置，记下后按回车继续…")
            else:
                time.sleep(a.gap)

    print("\n=== 汇总 ===")
    for i, (hr, jr, jms, xy) in enumerate(rows, 1):
        print(f"  #{i}: 撞角{h_data(i, hr)} 首跳{j_data(jr)} {jms:.0f}ms 到 {xy}")
    print("\n  若 3 次落点不重合 -> 把上面每次的『撞角报文数/首跳报文数』发我，"
          "按丢包比例调 abs_home_settle_ms / abs_pace_ms")

    try:
        inj.close()
    except Exception:                              # noqa: BLE001
        pass
    return 0


def h_data(_i, hr):
    return f"{hr}条"


def j_data(jr):
    return f"{jr}条"


if __name__ == "__main__":
    sys.exit(main())