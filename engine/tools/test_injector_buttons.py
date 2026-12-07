"""鼠标按键真实抬放 / 解掩码 验收（V353：修"确认点不动、手动点不动"）

要点：
  · mouse_down / mouse_up 必须真的走 client.button(btn, True/False)
  · unmask_all 必须把所有 mask_* 清成 False（mask_left=True 会让左键彻底失效）
  · release_all 除了抬键盘，还要抬鼠标键 + 解掩码
  · click_here / click_at 点击前先清状态（否则左键卡按下时点击无效）
"""
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.injector import Injector  # noqa: E402

fail = []
calls = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class FakeClient:
    def button(self, btn, down):
        calls.append(("button", str(btn), bool(down)))
        return True

    def click(self, btn, ms):
        calls.append(("click", str(btn), int(ms)))
        return True

    def isdown_left(self):
        return False


for nm in ("mask_left", "mask_right", "mask_middle", "mask_side1",
           "mask_side2", "mask_wheel", "mask_x", "mask_y"):
    setattr(FakeClient, nm, (lambda n: (lambda self, flag: (calls.append((n, flag)), True)[1]))(nm))


def mk_inj():
    inj = Injector.__new__(Injector)
    inj._lk = threading.RLock()
    inj._held = set()
    inj._mouse_held = set()
    inj.client = FakeClient()
    inj.dry = False
    inj.last = None
    return inj


def main():
    print("① mouse_down / mouse_up 真发报文")
    inj = mk_inj()
    calls.clear()
    inj.mouse_down("left")
    inj.mouse_up("left")
    chk(("button", "left", True) in calls, "按下发了 button(left, True)")
    chk(("button", "left", False) in calls, "抬起发了 button(left, False)")
    chk(not inj._mouse_held, "抬起后 _mouse_held 已清空")

    print("② unmask_all 把 8 个掩码全清成 False")
    inj = mk_inj()
    calls.clear()
    inj.unmask_all()
    masks = [c for c in calls if c[0].startswith("mask_")]
    chk(len(masks) == 8, f"调用 8 个 mask_*（实际 {len(masks)}）")
    chk(all(m[1] is False for m in masks), "全部为 False")

    print("③ release_all 会抬鼠标键 + 解掩码")
    inj = mk_inj()
    calls.clear()
    inj._mouse_held = {"left"}
    inj.release_all()
    chk(("button", "left", False) in calls, "抬了 left")
    chk(any(c[0].startswith("mask_") for c in calls), "解了掩码")
    chk(not inj._mouse_held, "_mouse_held 已清空")

    print("④ click_here 点击前先清状态")
    inj = mk_inj()
    calls.clear()
    inj.click_here("left")
    idx_click = next((i for i, c in enumerate(calls) if c[0] == "click"), -1)
    pre = calls[:idx_click]
    chk(idx_click > 0, f"click 不是第一个调用（第 {idx_click} 个）")
    chk(any(c[0] == "mask_left" and c[1] is False for c in pre), "点击前解了 mask_left")
    chk(any(c[0] == "button" and c[2] is False for c in pre), "点击前先抬了一次键")

    print("⑤ click_at 同样清状态")
    inj = mk_inj()
    inj.abs_move_to = lambda x, y: True
    calls.clear()
    inj.click_at(100, 200)
    idx_click = next((i for i, c in enumerate(calls) if c[0] == "click"), -1)
    chk(idx_click > 0 and any(c[0] == "mask_left" for c in calls[:idx_click]),
        "click_at 点击前也解了掩码")

    print()
    if fail:
        print(f"鼠标按键验收 FAIL ({len(fail)} 项)")
        return 1
    print("鼠标按键验收 PASS（按下/抬起/解掩码/释放/点击前清理）")
    return 0


if __name__ == "__main__":
    sys.exit(main())