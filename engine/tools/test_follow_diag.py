"""跟随诊断日志 + 死区 + mouse_off 归零 的验证

对应: 对照 UM 轨迹日志（screen_point 已 ≡ 屏幕坐标，如 959,512）后
      我们这侧的偏差来源:
       ① mouse_off_x/y = 33  -> 每个目标被恒定 +33,+33（整条轨迹平移）
       ② 60Hz 目标点逐帧抖动 -> 无死区时不停发微位移，报文被盒子丢
       ③ 缺少可核对日志（只有前 3 条）
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


class FakeClient:
    def __init__(self):
        self.moves = []

    def move(self, dx, dy):
        self.moves.append((dx, dy))
        return True


def make_injector(off=(0, 0)):
    from core.injector import Injector
    inj = Injector.__new__(Injector)
    inj.dry = False
    inj._dry_logged = False
    inj.mouse_off_x, inj.mouse_off_y = off
    inj.screen_w, inj.screen_h = 1920, 1080
    inj.mouse_step = 600
    inj.abs_step_px = 127
    inj.abs_home_settle_ms = 0
    inj.abs_jump_guard_px = 400
    inj.abs_snap_max_reports = 8
    inj.abs_deadband_px = 2
    inj.abs_pace_ms = 0
    inj.abs_step_px = 600
    inj.abs_max_px_per_frame = 600
    inj.abs_calls = inj.abs_reports = inj.abs_skips = inj.abs_fail = 0
    inj.abs_last = (0, 0)
    inj.abs_residual = (0, 0)
    inj._abs_xy = (0, 0)
    inj._abs_ok = True
    inj._lk = threading.RLock()
    inj._guard_log_t = 0.0
    inj.client = FakeClient()
    return inj


def main():
    print("=== ① mouse_off=0 时目标点不再被平移 ===")
    inj = make_injector((0, 0))
    inj.abs_snap(959, 512)
    for _ in range(5):
        if inj._abs_xy == (959, 512):
            break
        inj.abs_snap(959, 512)
    chk(inj.abs_last == (959, 512), f"目标 = (959,512)（实际 {inj.abs_last}）")
    chk(inj._abs_xy == (959, 512), f"跟踪位置准确（{inj._abs_xy}）")

    print("\n=== ② 死区: 1px 抖动不再发报文 ===")
    inj = make_injector()
    inj.abs_snap(500, 300)
    r0 = len(inj.client.moves)
    for dy in (1, -1, 1, 0):
        inj.abs_snap(500, 300 + dy)
    chk(len(inj.client.moves) == r0, f"抖动期间零报文（前 {r0} / 后 {len(inj.client.moves)}）")
    chk(inj.abs_skips >= 3, f"死区跳过计数 {inj.abs_skips}")

    print("\n=== ③ 计数可用（供 1Hz 汇总） ===")
    chk(inj.abs_calls >= 5 and inj.abs_reports >= 1,
        f"abs_calls={inj.abs_calls} abs_reports={inj.abs_reports}")

    print("\n=== ④ 桥接 1Hz 汇总日志 ===")
    from farm.um_bridge import InjectorPointer, UmBridgeServer
    inj = make_injector()
    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25461"}, log=logs.append,
                         pointer=InjectorPointer(inj), panel_box=[0, 0, 0, 0])
    srv._follow_t0 = time.monotonic() - 1.2      # 伪造"已经过 1 秒"
    srv._move({"x": 959, "y": 512, "width": 1920, "height": 1080})
    chk(any("跟随" in x and "目标屏幕" in x for x in logs),
        f"打了 1Hz 汇总: {[x for x in logs if '跟随' in x][:1]}")

    print("\n=== ⑤ 面板=整屏时映射恒等（UM 发 1920x1080） ===")
    ax, ay = srv.to_screen(959, 512, 1920, 1080)
    chk((round(ax), round(ay)) == (959, 512), f"(959,512) -> ({ax:.0f},{ay:.0f})")

    print()
    if FAIL:
        print(f"跟随诊断验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("跟随诊断验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())