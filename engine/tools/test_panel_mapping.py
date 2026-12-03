"""面板坐标 -> 屏幕坐标 缩放验证（修"撞角后仍在左上角移动"）

根因: um_bridge 没有 panel_box -> to_screen 1:1 直传 -> UM 的面板坐标
      (0..750, 0..500) 被当屏幕坐标 -> 光标只在左上角小块里跑。

覆盖:
  ① 面板 = 整屏时 stretch 映射: (417,258)/750x500 -> (1067,557)
  ② 已标定 panel_box 时按 box 偏移缩放
  ③ contain（等比 + 黑边）映射: 中心点仍映射到屏幕中心
  ④ 未标定会打一行映射摘要日志；前 3 次 move 打明细
  ⑤ 端到端: 一条 move_px 真的把绝对目标送到 Injector.abs_snap（且不是面板坐标）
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


class FakeInj:
    def __init__(self):
        self.calls = []
        self.screen_w, self.screen_h = 1920, 1080
        self.dry = False

    def abs_snap(self, x, y):
        self.calls.append((x, y))
        return True

    def home_cursor(self):
        return True


def main():
    from farm.um_bridge import InjectorPointer, UmBridgeServer

    print("=== ① 未标定 -> 按整屏 stretch ===")
    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25451"}, log=logs.append,
                         pointer=InjectorPointer(FakeInj()),
                         panel_box=[0, 0, 0, 0])
    ax, ay = srv.to_screen(417, 258, 750, 500)
    chk(abs(ax - 1067) <= 2 and abs(ay - 557) <= 2,
        f"面板(417,258) -> 屏幕({ax:.0f},{ay:.0f})（应≈1067,557）")
    chk(any("坐标映射" in x for x in logs), f"打了映射摘要: {logs[-1][:70] if logs else '-'}")

    print("\n=== ② 已标定 panel_box ===")
    srv2 = UmBridgeServer({"listen": "127.0.0.1:25452"},
                          log=lambda m: None,
                          pointer=InjectorPointer(FakeInj()),
                          panel_box=[100, 60, 960, 540])
    ax2, ay2 = srv2.to_screen(375, 250, 750, 500)
    chk(abs(ax2 - (100 + 375 * 960 / 750)) < 1 and abs(ay2 - (60 + 250 * 540 / 500)) < 1,
        f"按 panel_box 偏移缩放 -> ({ax2:.0f},{ay2:.0f})")

    print("\n=== ③ contain（等比+黑边）中心点 ===")
    srv3 = UmBridgeServer({"listen": "127.0.0.1:25453", "panel_fit": "letterbox"},
                          log=lambda m: None,
                          pointer=InjectorPointer(FakeInj()),
                          panel_box=[0, 0, 1920, 1080])
    cxm, cym = srv3.to_screen(375, 250, 750, 500)
    chk(abs(cxm - 960) <= 2 and abs(cym - 540) <= 2,
        f"面板中心 -> 屏幕中心 ({cxm:.0f},{cym:.0f})")

    print("\n=== ④ 前 3 次 move 打明细 ===")
    inj = FakeInj()
    logs4 = []
    srv4 = UmBridgeServer({"listen": "127.0.0.1:25454"}, log=logs4.append,
                          pointer=InjectorPointer(inj), panel_box=[0, 0, 0, 0])
    for i in range(4):
        srv4._move({"x": 100 + i, "y": 200, "width": 750, "height": 500})
    chk(sum("move 面板" in x for x in logs4) == 3, "只打前 3 次明细")
    chk(inj.calls and abs(inj.calls[0][0] - round(100 * 1920 / 750)) <= 1,
        f"实际下发的是屏幕坐标（第一枪 x={inj.calls[0][0] if inj.calls else '-'}）")

    print("\n=== ⑤ 端到端：move_px -> abs_snap 收屏幕坐标 ===")
    inj5 = FakeInj()
    srv5 = UmBridgeServer({"listen": "127.0.0.1:25455"}, log=lambda m: None,
                          pointer=InjectorPointer(inj5), panel_box=[0, 0, 0, 0])
    srv5._move({"x": 417, "y": 258, "width": 750, "height": 500})
    chk(inj5.calls and abs(inj5.calls[0][0] - 1068) <= 2 and abs(inj5.calls[0][1] - 557) <= 2,
        f"abs_snap 收到 ({inj5.calls[0] if inj5.calls else None})（不再是面板坐标 (417,258)）")

    print()
    if FAIL:
        print(f"面板坐标缩放验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("面板坐标缩放验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())