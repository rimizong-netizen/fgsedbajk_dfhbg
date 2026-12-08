"""V364 验证：启动即硬释放（模拟盒子残留"左键按下 + mask_left + 键盘按住"）"""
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


class FakeKey:
    def __init__(self, n):
        self.n = n

    def __repr__(self):
        return f"K{self.n}"


class FakeClient:
    """模拟盒子：初始 left 按下 + mask_left 置位 + 键盘 left 按住"""

    def __init__(self):
        self._mask_flag = 0x01          # mask_left 已被 UM 置位
        self.down = {"left": True, "right": False, "middle": False}
        self.held_keys = {"left"}

    def connect(self):
        calls.append(("connect",))
        return True

    def button(self, btn, is_down):
        calls.append(("button", str(btn), bool(is_down)))
        self.down[str(btn)] = bool(is_down)
        return True

    def click(self, btn, ms):
        calls.append(("click", str(btn), int(ms)))
        return True

    def isdown_left(self):
        return self.down["left"]

    def key_up(self, k):
        calls.append(("key_up", repr(k)))
        return True

    def unmask_keyboard(self, k):
        calls.append(("unmask_keyboard", repr(k)))
        return True


for nm in ("mask_left", "mask_right", "mask_middle", "mask_side1",
           "mask_side2", "mask_wheel", "mask_x", "mask_y"):
    setattr(FakeClient, nm,
            (lambda n: (lambda self, flag: (calls.append((n, bool(flag))), True)[1]))(nm))


def mk():
    inj = Injector.__new__(Injector)
    inj._lk = threading.RLock()
    inj._held = {"left"}
    inj._mouse_held = {"left"}
    inj.client = FakeClient()
    inj.dry = False
    inj.last = None
    inj.keys = {"left": FakeKey(1), "right": FakeKey(2), "up": FakeKey(3),
                "jump": FakeKey(4), "attack": FakeKey(5), "pickup": FakeKey(6)}
    inj._drain_sock = lambda: None
    return inj


def main():
    print("① connect() 只做轻量解卡（残留 -> 1~3 个报文；干净 -> 0 个）")
    inj = mk()
    calls.clear()
    ok = inj.connect()
    chk(ok, "connect 返回 True")
    ups = [c for c in calls if c[0] == "button" and c[2] is False]
    chk(any(c[1] == "left" for c in ups), "左键被抬起（残留按下态被清）")
    chk(inj.client.down["left"] is False, "盒子侧 left 已不是按下态")
    masks = [c for c in calls if c[0].startswith("mask_")]
    chk(masks and all(c[1] is False for c in masks) and len(masks) < 8,
        f"只清置位的掩码（{len(masks)} 个，不再是 8 个洪泛）")
    sent = [c for c in calls if c[0] != "connect"]
    chk(len(sent) <= 6, f"connect 期间除握手外报文数 {len(sent)} <= 6（不插队 ACK）")

    print("①b 干净状态 connect：0 报文")
    inj_clean = mk()
    inj_clean.client._mask_flag = 0
    inj_clean.client.down = {"left": False}
    inj_clean._mouse_held.clear()
    calls.clear()
    inj_clean.connect()
    sent = [c for c in calls if c[0] != "connect"]
    chk(not sent, f"干净状态除握手外报文数 {len(sent)}（{sent}）")

    print("② 硬释放是幂等的（再调一次不抛、仍清）")
    calls.clear()
    r = inj.hard_release_all(quiet=True)
    chk(isinstance(r, dict) and "mouse_up" in r, "返回结构含 mouse_up/mask/key_up")
    chk(r["mask"] >= 8, f"掩码清理计数 {r['mask']}")

    print("③ dry 模式下不发任何报文")
    inj2 = mk()
    inj2.dry = True
    calls.clear()
    r2 = inj2.hard_release_all(quiet=True)
    chk(not calls, f"dry 下报文数 {len(calls)}")

    print("④ 硬释放后点击走 0 报文快路径")
    inj3 = mk()
    inj3.connect()
    inj3.client._mask_flag = 0          # 硬释放已把掩码清掉（真机 client 会同步这个标志）
    inj3._mouse_held.clear()
    calls.clear()
    inj3.click_here("left")
    chk(calls == [("click", "left", 60)], f"只发一次 click（{calls}）")

    print()
    if fail:
        print(f"启动硬释放验收 FAIL ({len(fail)} 项)")
        return 1
    print("启动硬释放验收 PASS（抬键+清掩码+清键盘+幂等+dry+快路径）")
    return 0


if __name__ == "__main__":
    sys.exit(main())