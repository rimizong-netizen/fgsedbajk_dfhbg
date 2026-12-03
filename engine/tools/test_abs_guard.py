"""abs_snap 防乱飞守护 + UM 桥接坐标保护 单元验证

覆盖:
  ① 正常小位移: 一条报文到位、_abs_xy 精确更新
  ② 目标越界(>screen): 拒绝、零报文、日志提示
  ③ 跳变大(|Δ|>guard): 先 home_cursor 重定原点再走；连续超限 -> 丢弃本帧(不发送)
  ④ 每帧报文上限: 报文数 <= abs_snap_max_reports，剩余差量留到下次
  ⑤ InjectorPointer.absolute_frame 越界 -> raise（不会交给 KMBOX）
  ⑥ UmBridgeServer: panel_box 全 0 启动即告警；move 失败计数 drops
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

    def move_to(self, x, y):
        self.moves.append(("abs", x, y))
        return True

    def home_corner(self, c):
        return True


def make_injector():
    from core.injector import Injector
    inj = Injector.__new__(Injector)
    inj.dry = False
    inj._dry_logged = False
    inj.mouse_off_x = 0
    inj.mouse_off_y = 0
    inj.screen_w, inj.screen_h = 1920, 1080
    inj.mouse_step = 600
    inj.mouse_step_gap = 0.4
    inj.abs_jump_guard_px = 400
    inj.abs_step_px = 2000        # 测试里允许一次到位（生产用 600）
    inj.abs_pace_ms = 0
    inj.abs_max_px_per_frame = 0
    inj.abs_snap_max_reports = 6
    inj._abs_xy = (0, 0)
    inj._abs_ok = True
    inj._lk = threading.RLock()
    inj._guard_log_t = 0.0
    inj.client = FakeClient()
    inj.home_cursor = lambda: (setattr(inj, "_abs_xy", (0, 0)),
                               setattr(inj, "_abs_ok", True), True)[-1]
    return inj, inj.client


def main():
    print("=== ① 正常小位移 ===")
    inj, c = make_injector()
    ok = inj.abs_snap(120, 80)
    chk(ok and c.moves == [(120, 80)], f"一条报文到位（{c.moves}）")
    chk(inj._abs_xy == (120, 80), f"_abs_xy 精确更新（{inj._abs_xy}）")

    print("\n=== ② 越界拒绝 ===")
    inj, c = make_injector()
    ok = inj.abs_snap(5000, 80)
    chk(ok is False and c.moves == [], "越界目标被拒绝，零报文")

    print("\n=== ③ 跳变守卫 ===")
    inj, c = make_injector()
    homes = {"n": 0}
    def home():
        homes["n"] += 1
        inj._abs_xy = (0, 0)
        return True
    inj.home_cursor = home
    inj._abs_xy = (100, 100)
    inj.abs_snap_max_reports = 6
    ok = inj.abs_snap(900, 800)          # Δ=(800,700) > 400 -> home 后重算
    chk(homes["n"] == 1, f"跳变触发一次 home_cursor（{homes['n']}）")
    # 每帧报文有上限，所以跨度大的目标要分几帧走到（不会一次发几百条打爆盒子）
    for _ in range(60):
        if inj._abs_xy == (900, 800):
            break
        inj.abs_snap(900, 800)
    chk(ok and inj._abs_xy == (900, 800),
        f"重定原点后分帧走到目标（{inj._abs_xy}）")
    chk(homes["n"] == 1, f"过程中不再反复撞角（{homes['n']} 次）")

    print("\n=== ④ 每帧报文上限 ===")
    inj, c = make_injector()
    inj.abs_snap_max_reports = 3
    inj.mouse_step = 100
    inj._abs_xy = (0, 0)
    inj.abs_snap(300, 0)                 # 需要 3 条 100px
    chk(len(c.moves) <= 3, f"单次报文数 {len(c.moves)} <= 3")
    chk(inj._abs_xy == (300, 0), f"差量记在 _abs_xy（{inj._abs_xy}）")

    print("\n=== ⑤ Pointer 越界 raise ===")
    from farm.um_bridge import InjectorPointer
    inj, c = make_injector()
    p = InjectorPointer(inj)
    try:
        p.absolute_frame(3000, 10)
        raised = False
    except RuntimeError as e:
        raised = "越界" in str(e)
    chk(raised and c.moves == [], "越界在 Pointer 层就被挡住，零报文")

    print("\n=== ⑥ 桥接 panel_box 告警 / drops ===")
    from farm.um_bridge import UmBridgeServer
    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25431"}, log=logs.append,
                         pointer=InjectorPointer(inj), panel_box=[0, 0, 0, 0])
    srv.start()
    chk(any("panel_box 未标定" in x for x in logs),
        "panel_box 全 0 时启动即告警")
    srv._move({"x": 3000, "y": 10, "width": 750, "height": 500})
    chk((srv.status().get("drops") or 0) >= 1,
        f"越界 move 计入 drops（{srv.status().get('drops')}）")
    srv.stop()

    print()
    if FAIL:
        print(f"abs_snap 守护验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("abs_snap 守护验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())