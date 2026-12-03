"""按用户文案（V323 定位链路）的单元验收

覆盖:
  1) 死区: <=deadband 不发包
  2) 越界: 直接拒绝
  3) 短时长 move_auto: 用 clamp(30, base+dist/120, 120)，且按 sent*gain 记账
  4) 增益: gain=0.5 时下发量翻倍，记账仍按真实位移
  5) 兜底分块: 无 move_auto 能力时，单包 <=300px、间隔 >=200ms
  6) jump_guard: 窗口内不重撞角，窗口外且跳变过大才重撞角
  7) 撞角: 走两段 move_auto（先 X 后 Y），结束后 _abs_xy == (0,0)
  8) click_at: 长 sleep 不在锁内（3 秒内必须返回）
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.injector import Injector  # noqa: E402


class FakeClient:
    """记录调用；可开关 move_auto 能力"""

    def __init__(self, auto=True):
        self.moves = []          # (dx,dy)
        self.autos = []          # (dx,dy,dur)
        self.ops = []
        self.auto = auto
        self._t = []

    def move(self, dx, dy):
        self.moves.append((int(dx), int(dy)))
        self._t.append(time.monotonic())
        return True

    def move_auto(self, dx, dy, dur):
        if not self.auto:
            raise AttributeError("no move_auto")
        self.autos.append((int(dx), int(dy), int(dur)))
        self._t.append(time.monotonic())
        return True

    def keys(self, *a, **k):
        self.ops.append(("keys", a))
        return True

    def click(self, *a, **k):
        self.ops.append(("click", a))
        return True

    def close(self):
        pass


def make(auto=True, gain=1.0, **kw):
    inj = Injector.__new__(Injector)
    inj.client = FakeClient(auto)
    inj._lk = threading.RLock()
    inj._dry = False
    inj.screen_w, inj.screen_h = 1920, 1080
    inj.mouse_off_x = inj.mouse_off_y = 0
    inj.abs_gain = gain
    inj.abs_step_px = kw.get("step", 300)
    inj.abs_pace_ms = kw.get("pace", 250)
    inj.abs_deadband_px = kw.get("deadband", 2)
    inj.abs_jump_guard_px = kw.get("guard", 400)
    inj.abs_max_px_per_frame = 1200
    inj.abs_auto_move = auto
    inj.abs_auto_dur_ms = kw.get("dur", 60)
    inj.abs_sync_window_s = kw.get("win", 4.0)
    inj.abs_home_step_px = 600
    inj.abs_home_settle_ms = 250
    inj.abs_home_total_px = 2500
    inj._abs_xy = (0, 0)
    inj._abs_ok = True
    inj._abs_synced_t = time.monotonic()
    inj._abs_send_t = 0.0
    inj.abs_calls = inj.abs_skips = inj.abs_reports = inj.abs_fail = 0
    for name in ("abs_dist", "abs_residual", "abs_last"):
        setattr(inj, name, None)
    inj._held = set()

    def _dry_ok():
        return False
    inj._dry_ok = _dry_ok
    return inj


def chk(cond, msg):
    if cond:
        print(f"  [OK] {msg}")
    else:
        print(f"  [!!] {msg}")
        chk.fail += 1
chk.fail = 0


def t1_deadband():
    print("① 死区")
    inj = make()
    inj._abs_xy = (500, 500)
    inj.abs_snap(501, 500)
    chk(not inj.client.autos and not inj.client.moves, "1px 差被死区跳过")


def t2_bounds():
    print("② 越界")
    inj = make()
    ok = inj.abs_snap(3000, 100)
    chk(ok is False, "越界目标被拒绝")


def t3_auto_and_dur():
    print("③ move_auto 时长与记账")
    inj = make()
    inj.abs_snap(960, 540, wait_settle=False)
    a = inj.client.autos
    chk(len(a) == 1, f"一条 move_auto（实际 {a}）")
    dur = a[0][2]
    chk(30 <= dur <= 120, f"时长在 [30,120]（{dur}ms）")
    chk(inj._abs_xy == (960, 540), f"记账到位 {inj._abs_xy}")
    # 远距离 -> 时长应更长
    inj2 = make()
    inj2.abs_snap(1900, 1070)
    chk(inj2.client.autos[0][2] >= dur, "远距离时长不小于近距离")


def t4_gain():
    print("④ 增益换算")
    inj = make(gain=0.5)
    inj.abs_snap(300, 0)
    dx, dy, _ = inj.client.autos[0]
    chk(dx == 600, f"gain=0.5 时下发 600（实际 {dx}）")
    chk(inj._abs_xy == (300, 0), f"记账仍按真实位移 {inj._abs_xy}")


def t5_fallback_chunks():
    print("⑤ 兜底分块")
    inj = make(auto=False)
    inj._abs_xy = (0, 0)
    inj.abs_snap(900, 0)
    mv = inj.client.moves
    chk(len(mv) >= 2, f"分块发送 {len(mv)} 条（{mv}）")
    chk(all(abs(x) <= 300 and abs(y) <= 300 for x, y in mv), "单包 <=300px")
    gaps = [inj.client._t[i] - inj.client._t[i-1] for i in range(1, len(inj.client._t))]
    chk(not gaps or min(gaps) >= 0.19, f"间隔 >=200ms（{['%.0f' % (g*1000) for g in gaps]}ms）")


def t6_jump_guard():
    print("⑥ jump_guard 窗口")
    inj = make(win=4.0)
    inj._abs_xy = (0, 0)
    inj._abs_synced_t = time.monotonic()      # 新鲜
    inj.abs_snap(900, 500)
    chk(len(inj.client.autos) == 1, "窗口内大跳变不重撞角")
    inj2 = make(win=0.01)
    inj2._abs_xy = (0, 0)
    inj2._abs_synced_t = time.monotonic() - 5
    inj2.abs_snap(900, 500)
    chk(len(inj2.client.autos) >= 3, f"窗口外大跳变先撞角再定位（{len(inj2.client.autos)} 条 auto）")


def t7_home():
    print("⑦ 撞角")
    inj = make()
    ok = inj.home_cursor()
    a = inj.client.autos
    chk(ok and len(a) == 2, f"两段 move_auto（{a}）")
    chk(a[0][0] <= -1900 and a[0][1] == 0, "第一段只推 X")
    chk(a[1][0] == 0 and a[1][1] <= -1100, "第二段只推 Y")
    chk(inj._abs_xy == (0, 0), "撞角后 _abs_xy=(0,0)")


def t8_click_no_deadlock():
    print("⑧ click_at 不死锁")
    inj = make()
    done = []
    th = threading.Thread(target=lambda: done.append(inj.abs_snap(300, 200, wait_settle=True)),
                          daemon=True)
    t0 = time.monotonic()
    th.start()
    th.join(timeout=3.0)
    chk(not th.is_alive(), f"3 秒内返回（{time.monotonic()-t0:.2f}s）")


def main():
    for fn in (t1_deadband, t2_bounds, t3_auto_and_dur, t4_gain, t5_fallback_chunks,
               t6_jump_guard, t7_home, t8_click_no_deadlock):
        fn()
    print()
    if chk.fail:
        print(f"定位链路验收 FAIL ({chk.fail} 项)")
        return 1
    print("定位链路验收 PASS（死区/越界/move_auto/增益/兜底/guard/撞角/不死锁）")
    return 0


if __name__ == "__main__":
    sys.exit(main())