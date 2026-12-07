"""鼠标按键 + 报文节流 验收（V355）

V353 引入了真实抬键/解掩码，但"每次都无条件连发 10 个报文"把盒子 ACK 流水线打乱，
实机出现 `Response mismatch: cmd=..., expected ...` 后所有点击/ESC 全部失效。
V355 改为 **0 报文优先**：
  · mask 位为 0 -> unmask_all 不发任何报文
  · 没有按住的鼠标键 -> release_all 不发任何报文
  · 点击前没有残状态 -> 不清理，直接 click
  · 真需要时只发对应那一个报文
"""
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.injector import Injector  # noqa: E402

calls = []
fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class FakeClient:
    def __init__(self, mask=0):
        self._mask_flag = mask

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
    setattr(FakeClient, nm,
            (lambda n: (lambda self, flag: (calls.append((n, flag)), True)[1]))(nm))


def mk(mask=0, held=()):
    inj = Injector.__new__(Injector)
    inj._lk = threading.RLock()
    inj._held = set()
    inj._mouse_held = set(held)
    inj.client = FakeClient(mask)
    inj.dry = False
    inj.last = None
    inj._drain_sock = lambda: None
    return inj


def main():
    print("① 按下/抬起真发报文")
    inj = mk()
    calls.clear()
    inj.mouse_down("left")
    inj.mouse_up("left")
    chk(("button", "left", True) in calls, "按下 button(left, True)")
    chk(("button", "left", False) in calls, "抬起 button(left, False)")
    chk(not inj._mouse_held, "抬起后 _mouse_held 已清空")

    print("② mask=0 -> unmask_all 0 报文（V355 核心）")
    inj = mk(0)
    calls.clear()
    inj.unmask_all()
    chk(len(calls) == 0, f"0 报文（实际 {len(calls)}）")

    print("③ mask=0x01 -> 只发 mask_left(False)")
    inj = mk(0x01)
    calls.clear()
    inj.unmask_all()
    chk(calls == [("mask_left", False)], f"只发一条（实际 {calls}）")

    print("④ release_all：空状态 0 报文 / 有 left 只发一条")
    inj = mk(0)
    calls.clear()
    inj.release_all()
    chk(len(calls) == 0, f"空状态 0 报文（实际 {len(calls)}）")
    inj = mk(0, held=("left",))
    calls.clear()
    inj.release_all()
    chk(calls == [("button", "left", False)], f"只抬 left（实际 {calls}）")
    chk(not inj._mouse_held, "_mouse_held 已清空")

    print("⑤ click_here：干净时直接点，有残键先抬")
    inj = mk(0)
    calls.clear()
    inj.click_here("left")
    chk(calls == [("click", "left", 60)], f"干净 -> 只发 click（实际 {calls}）")
    inj = mk(0, held=("left",))
    calls.clear()
    inj.click_here("left")
    chk(calls and calls[0] == ("button", "left", False) and calls[-1][0] == "click",
        f"有残键 -> 先抬再点（实际 {calls}）")

    print("⑥ mouse_up 失败后进待抬集合（排空重试路径覆盖）")
    inj = mk()
    boom = {"n": 0}

    def bad(b, d):
        boom["n"] += 1
        raise RuntimeError("Response mismatch")

    inj.client.button = bad
    inj._drain_sock = lambda: None
    ok = inj.mouse_up("left", retries=2)
    chk(ok is False and "left" in inj._mouse_held, "失败后留在 _mouse_held 供 release_all 重试")
    chk(boom["n"] == 2, f"只重试 2 次（实际 {boom['n']}）")

    print()
    if fail:
        print(f"鼠标/报文节流验收 FAIL ({len(fail)} 项)")
        return 1
    print("鼠标/报文节流验收 PASS（抬放真实 + 0 报文优先 + 失败留待重试）")
    return 0


if __name__ == "__main__":
    sys.exit(main())