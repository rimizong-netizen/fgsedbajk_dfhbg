"""UM 桥接执行端验收：用真实抓到的报文回放，检查解析/坐标换算/ACK/接管开关"""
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


# 真实抓到的报文（2026-11-29，UM v1.2.3 明文桥接）
REAL = [
    '{"id":1,"op":"ping"}',
    '{"op":"start","game_type":"shapes","phase":"ACTIVE","ttl_ms":2000,'
    '"mouse_mode":"absolute","release_all":true,"id":2}',
    '{"op":"move_px","x":417,"y":258,"width":750,"height":500,"noreply":true}',
    '{"op":"end","game_type":"shapes","phase":"IDLE",'
    '"reason":"shm_writer_stopped","id":3}',
]


class FakePtr:
    def __init__(self):
        self.abs = []
        self.clicks = []
        self.released = 0

    def absolute_frame(self, x, y, fast=True):
        self.abs.append((round(x, 1), round(y, 1)))

    def click_at(self, x, y, button="left"):
        self.clicks.append((round(x, 1), round(y, 1), button))

    def click_here(self, button="left"):
        self.clicks.append((None, None, button))

    def release_all(self):
        self.released += 1


class FakeHolds:
    def __init__(self):
        self.events = []

    def pause(self, who, seconds=None):
        self.events.append(("pause", who))

    def resume(self, who):
        self.events.append(("resume", who))


def main():
    from farm.um_bridge import UmBridgeServer

    ptr, holds = FakePtr(), FakeHolds()
    logs = []
    srv = UmBridgeServer({"listen": "127.0.0.1:25410",
                          "panel_box": [279, 164, 924, 614]},
                         log=lambda m: logs.append(m), pointer=ptr,
                         holds=holds, dry=False)
    chk(srv.start(), "服务端启动（127.0.0.1:25410）")

    cli = socket.create_connection(("127.0.0.1", 25410), timeout=3)
    cli.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    cli.settimeout(3)

    def send(line):
        cli.sendall((line + "\n").encode())
        time.sleep(0.15)

    # ping -> 必须有 ACK
    send(REAL[0])
    r1 = cli.recv(4096).decode().strip()
    chk(r1.startswith("{") and '"id":1' in r1 and '"ok":true' in r1,
        f"ping 收到 ACK: {r1[:80]}")
    ack1 = json.loads(r1)
    chk(ack1.get("hid_connected") is True, "ACK 带 hid_connected=true")

    # start -> 接管 + 暂停挂机
    send(REAL[1])
    time.sleep(0.2)
    chk(srv.takeover is True, "start 后 takeover=True")
    chk(("pause", "um_bridge") in holds.events, "start 后暂停挂机(holds.pause)")

    # move_px -> 坐标换算: 面板 750x500 -> panel_box 924x614, 原点 (279,164)
    send(REAL[2])
    time.sleep(0.3)
    chk(len(ptr.abs) == 1, f"move_px 产生 1 次绝对移动（实际 {len(ptr.abs)}）")
    if ptr.abs:
        ax, ay = ptr.abs[-1]
        ex = 279 + 417 * (924 / 750.0)
        ey = 164 + 258 * (614 / 500.0)
        chk(abs(ax - ex) <= 2 and abs(ay - ey) <= 2,
            f"换算正确: 实际({ax},{ay}) 期望({ex:.1f},{ey:.1f})")

    # end -> 释放 + 恢复挂机
    send(REAL[3])
    time.sleep(0.2)
    chk(srv.takeover is False, "end 后 takeover=False")
    chk(("resume", "um_bridge") in holds.events, "end 后恢复挂机(holds.resume)")
    chk(ptr.released >= 1, "end 时调用了 release_all")

    # click 分支
    send('{"op":"click","x":100,"y":50,"width":750,"height":500,"button":"left"}')
    time.sleep(0.3)
    chk(len(ptr.clicks) >= 1, f"click 年被执行（{len(ptr.clicks)} 次）")

    # 未知 op 不应崩
    send('{"op":"whatever","id":9}')
    time.sleep(0.2)
    chk(srv.stats["unknown"] >= 1, "未知 op 计入 unknown 且不崩")

    cli.close()
    time.sleep(0.3)
    st = srv.status()
    print("  统计:", {k: st[k] for k in ("moves", "clicks", "pings",
                                        "takeovers", "ends", "unknown")})
    srv.stop()
    chk(srv.state == "idle", "stop 后状态回到 idle")

    if FAIL:
        print(f"\nUM 桥接验收 FAIL ({len(FAIL)} 项)")
        return 1
    print("\nUM 桥接验收 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())