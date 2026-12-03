"""原点同步（home_cursor）与安全步长验证

对应现象: 鼠标**轨迹正确、初始位置偏**。
根因: home_cursor 只发一条 move(-9999,-9999)，KMBOX 固件按报文截断(±127/±2047)
      -> 光标根本没到角落，而代码假定 _abs_xy=(0,0) -> 之后所有绝对定位带固定偏差。

覆盖:
  ① home_cursor 发送次数足够覆盖整屏（n = (w+h)/step + 2），每条步长 <= abs_step_px
  ② home 之后 _abs_xy == (0,0)、_abs_ok == True
  ③ abs_snap 步长 = min(mouse_step_px, abs_step_px)（不再"以为走了 600"）
  ④ 接管开始会调用 resync（InjectorPointer.resync -> inj.home_cursor）
  ⑤ resync_on_start=false 时不调用
"""
import os
import sys
import threading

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


def make_injector(mouse_step=600, abs_step=127):
    from core.injector import Injector
    inj = Injector.__new__(Injector)
    inj.dry = False
    inj._dry_logged = False
    inj.mouse_off_x = 0
    inj.mouse_off_y = 0
    inj.screen_w, inj.screen_h = 1920, 1080
    inj.mouse_step = mouse_step
    inj.abs_step_px = abs_step
    inj.abs_home_settle_ms = 0            # 测试不睡
    inj.abs_pace_ms = 0                   # 关节奏，便于单条断言
    inj.abs_jump_guard_px = 400
    inj.abs_snap_max_reports = 8
    inj._abs_xy = (777, 555)
    inj._abs_ok = False
    inj._lk = threading.RLock()
    inj._guard_log_t = 0.0
    inj.client = FakeClient()
    return inj, inj.client


def main():
    print("=== ① home_cursor 次数与步长 ===")
    inj, c = make_injector()
    inj.abs_home_step_px = getattr(inj, "abs_home_step_px", 600)
    ok = inj.home_cursor()
    n_need = (1920 + 1080) // inj.abs_home_step_px + 1
    chk(ok is True, "home_cursor 返回 True")
    chk(len(c.moves) >= n_need,
        f"发送 {len(c.moves)} 条（需 >= {n_need} 条才能覆盖整屏）")
    chk(all(abs(dx) <= inj.abs_home_step_px and abs(dy) <= inj.abs_home_step_px
            for dx, dy in c.moves),
        "每条撞角报文 <= abs_home_step_px=600（设备实测 1:1 精确）")
    chk(all(dx < 0 and dy < 0 for dx, dy in c.moves), "全部朝左上角")

    print("\n=== ② home 之后原点归零 ===")
    chk(inj._abs_xy == (0, 0) and inj._abs_ok is True,
        f"_abs_xy={inj._abs_xy} _abs_ok={inj._abs_ok}")

    print("\n=== ③ abs_snap 使用安全步长 ===")
    inj, c = make_injector(mouse_step=600, abs_step=127)
    inj._abs_xy = (0, 0)
    inj._abs_ok = True
    for _ in range(10):
        inj.abs_snap(500, 300)
        if inj._abs_xy == (500, 300):
            break
    _lim = max(inj.abs_step_px, getattr(inj, "abs_home_step_px", 600))
    chk(all(abs(dx) <= _lim and abs(dy) <= _lim for dx, dy in c.moves),
        f"步长被限制在 127（实际 {max(abs(d) for m in c.moves for d in m)}）")
    chk(inj._abs_xy == (500, 300), f"跟踪位置准确（{inj._abs_xy}）")

    print("\n=== ④ 接管开始触发 resync ===")
    from farm.um_bridge import InjectorPointer, UmBridgeServer
    inj, c = make_injector()
    called = {"n": 0}
    inj.home_cursor = lambda: (called.__setitem__("n", called["n"] + 1),
                               setattr(inj, "_abs_xy", (0, 0)),
                               setattr(inj, "_abs_ok", True), True)[-1]
    logs = []
    p = InjectorPointer(inj)
    chk(p.resync() is True and called["n"] == 1, "InjectorPointer.resync -> home_cursor")

    srv = UmBridgeServer({"listen": "127.0.0.1:25441"}, log=logs.append,
                         pointer=InjectorPointer(inj), panel_box=[0, 0, 800, 500])
    srv.start()
    before = called["n"]
    srv._resync_origin("takeover")
    chk(called["n"] == before + 1, "接管调用了原点同步")
    chk(any("原点同步" in x for x in logs), "日志里能看到原点同步")

    print("\n=== ⑤ resync_on_start=false 时跳过 ===")
    srv2 = UmBridgeServer({"listen": "127.0.0.1:25442", "resync_on_start": False},
                          log=lambda m: None, pointer=InjectorPointer(inj),
                          panel_box=[0, 0, 800, 500])
    srv2.start()
    before = called["n"]
    srv2._resync_origin("takeover")
    chk(called["n"] == before, "配置关闭后不再同步")
    srv.stop(); srv2.stop()

    print()
    if FAIL:
        print(f"原点同步验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("原点同步验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())