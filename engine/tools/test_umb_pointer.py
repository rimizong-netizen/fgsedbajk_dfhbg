"""桥接执行端 dry/接线回归测试

覆盖:
  ① InjectorPointer 把桥接动作映射到 Injector 方法（abs_snap / click_at / release_all）
  ② 有 pointer + dry=false -> move/click 真执行，dry_drops==0
  ③ 无 pointer -> 走 dry 分支，dry_drops 递增，且日志里出现"(dry)"与原因
  ④ 静态检查：farm/loop.py 与 ui/pages_mini.py 不再引用已删除的 minigame_service
  ⑤ 启动日志会说明执行端状态（live / 未接入）
"""
import io
import json
import os
import socket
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


class FakeInjector:
    def __init__(self, dry=False):
        self.dry = dry
        self.calls = []

    def abs_snap(self, x, y):
        self.calls.append(("abs_snap", x, y))
        return True

    def move_rel(self, dx, dy):
        self.calls.append(("move_rel", dx, dy))
        return True

    def click_at(self, x, y, button="left"):
        self.calls.append(("click_at", x, y, button))
        return True

    def click_here(self, button="left"):
        self.calls.append(("click_here", button))
        return True

    def release_all(self):
        self.calls.append(("release_all",))


def test_pointer_mapping():
    from farm.um_bridge import InjectorPointer

    inj = FakeInjector()
    p = InjectorPointer(inj)
    p.absolute_frame(123.6, 45.2)
    p.click_at(10, 20, button="left")
    p.release_all()
    chk(inj.calls[0] == ("abs_snap", 124, 45),
        f"absolute_frame -> abs_snap(124,45)（实际 {inj.calls[0]}）")
    chk(("click_at", 10, 20, "left") in inj.calls, "click_at 透传")
    chk(("release_all",) in inj.calls, "release_all 透传")
    chk("live" in p.describe(), f"describe 标明 live（{p.describe()}）")


def _client(port, lines):
    s = socket.create_connection(("127.0.0.1", port), timeout=3)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    for ln in lines:
        s.sendall((ln + "\n").encode())
        time.sleep(0.1)
    time.sleep(0.2)
    s.close()


def test_live_mode():
    from farm.um_bridge import InjectorPointer, UmBridgeServer

    inj = FakeInjector()
    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25421"}, log=logs.append,
                         pointer=InjectorPointer(inj),
                         panel_box=[100, 50, 800, 500])
    chk(srv.start(), "live 模式服务端启动")
    chk(any("实时下发" in x for x in logs), f"启动日志说明执行端（{logs[:1]}）")
    _client(25421, ['{"id":1,"op":"start","game_type":"shapes","id":1}',
                    '{"op":"move_px","x":300,"y":200,"width":800,"height":500,"noreply":true}',
                    '{"id":2,"op":"click","x":300,"y":200,"width":800,"height":500}'])
    chk(srv.stats["moves"] >= 1, f"move 计数（{srv.stats['moves']}）")
    chk(any(c[0] == "abs_snap" for c in inj.calls),
        f"move_px 真的调用了 KMBOX abs_snap（{inj.calls[:2]}）")
    chk(any(c[0] == "click_at" for c in inj.calls), "click 真的调用了 KMBOX click_at")
    chk(srv.dry_drops == 0, f"live 模式没有 dry 跳过（{srv.dry_drops}）")
    srv.stop()


def test_dry_without_pointer():
    from farm.um_bridge import UmBridgeServer

    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25422"}, log=logs.append,
                         pointer=None, panel_box=[0, 0, 800, 500])
    chk(srv.start(), "无 pointer 服务端启动")
    chk(any("未接入 KMBOX" in x for x in logs),
        "启动日志明确提示未接入 KMBOX（不再静默）")
    _client(25422, ['{"op":"move_px","x":10,"y":20,"width":800,"height":500,"noreply":true}'])
    chk(srv.dry_drops >= 1, f"dry 跳过计数（{srv.dry_drops}）")
    chk(any("(dry)" in x and "pointer=None" in x for x in logs),
        "日志给出 dry 原因 pointer=None")
    srv.stop()


def test_no_dead_import():
    for f in ("farm/loop.py", "ui/pages_mini.py"):
        s = io.open(os.path.join(ROOT, f), encoding="utf-8").read()
        chk("minigame_service" not in s, f"{f} 不再引用已删除的 minigame_service")
        chk("InjectorPointer" in s or "injector" in s.lower(),
            f"{f} 有 KMBOX 接线")


def main():
    print("=== ① InjectorPointer 映射 ===")
    test_pointer_mapping()
    print("\n=== ② live 模式真执行 ===")
    test_live_mode()
    print("\n=== ③ 无 pointer 时明确 dry ===")
    test_dry_without_pointer()
    print("\n=== ④ 静态检查：不再引用已删模块 ===")
    test_no_dead_import()
    print()
    if FAIL:
        print(f"桥接 dry 修复验证 FAIL ({len(FAIL)} 项)")
        return 1
    print("桥接 dry 修复验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())