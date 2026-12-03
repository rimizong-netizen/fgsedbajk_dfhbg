"""LKVM 跨机桥：游戏机「发送端」 -> 局域网 -> 机器人机「接收端」-> 本地 LKVM 段

为什么需要它：Windows 命名共享内存**不跨机器**，而 KINGSMAN 必须留在机器人机上
（游戏机保持干净是这套双机方案的前提）。所以：

    游戏机 A：lkvm_net.py send   （抓窗口 -> JPEG -> TCP）
                    │  局域网 (TCP, TCP_NODELAY)
    机器人机 B：lkvm_net.py recv  （收 JPEG -> 解码 -> 写本地 LKVM v1 段）
                    └─ KINGSMAN core/lkvm.py 直接读（一行代码都不用改）

帧消息（大端，紧凑）：
    b"KVL1" | u32 seq | u16 w | u16 h | u64 ts_ns | u32 jpeg_len | jpeg bytes
"""
from __future__ import annotations

import os as _os
import sys as _sys


def _force_utf8() -> None:
    """子进程被重定向到日志时 stdout 默认 GBK -> 中文/符号会崩。强制 UTF-8。"""
    for _s in (_sys.stdout, _sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                          # noqa: BLE001
            pass


_force_utf8()

import argparse
import socket
import struct
import sys
import threading
import time

MAGIC = b"KVL1"
_HDR = struct.Struct(">4sIHHQI")
DEFAULT_PORT = 24915


# ------------------------------------------------------------------ 发送端
def cmd_send(a):
    import os

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tools.lkvm_writer import ScreenGrabber

    import cv2

    crop = None
    if a.crop:
        crop = tuple(int(v) for v in a.crop.split(","))
        if len(crop) != 4:
            raise SystemExit("--crop 需要 x,y,w,h")
    # 全屏采集（与 KINGSMAN 采集卡一致：1920x1080 1:1）
    grab = ScreenGrabber(crop)
    tgt_w, tgt_h = (int(a.size[0]), int(a.size[1])) if a.size else (0, 0)

    print(f"连接 {a.host}:{a.port} …", flush=True)
    s = None
    t0 = time.time()
    while s is None:
        try:
            s = socket.create_connection((a.host, a.port), timeout=5)
        except OSError as e:
            if time.time() - t0 > a.wait:
                raise SystemExit(f"连不上接收端: {e!r}")
            print(f"  等待接收端… ({e.__class__.__name__})", flush=True)
            time.sleep(1.0)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    print("已连接，开始推流", flush=True)

    seq = 0
    period = 1.0 / max(1.0, a.fps)
    t_next = time.perf_counter()
    n = 0
    t_end = time.time() + a.seconds if a.seconds else None
    try:
        while t_end is None or time.time() < t_end:
            frame = grab.grab()
            if frame is None:
                time.sleep(0.05)
                continue
            h, w = frame.shape[:2]
            if tgt_w >= 64 and tgt_h >= 64 and (w, h) != (tgt_w, tgt_h):
                frame = cv2.resize(frame, (tgt_w, tgt_h),
                                   interpolation=cv2.INTER_AREA)
                h, w = tgt_h, tgt_w
            if a.scale and a.scale != 1.0:
                frame = cv2.resize(frame, (int(w * a.scale), int(h * a.scale)),
                                   interpolation=cv2.INTER_AREA)
                h, w = frame.shape[:2]
            enc = frame[:, :, :3] if frame.shape[2] == 4 else frame
            ok, buf = cv2.imencode(".jpg", enc,
                                   [int(cv2.IMWRITE_JPEG_QUALITY), int(a.quality)])
            if not ok:
                continue
            data = buf.tobytes()
            seq += 1
            s.sendall(_HDR.pack(MAGIC, seq, w, h, time.perf_counter_ns(),
                                len(data)) + data)
            n += 1
            if n % max(1, int(a.fps)) == 0:
                print(f"  已发 {n} 帧  {w}x{h} {len(data)/1024:.0f}KB", flush=True)
            t_next += period
            dt = t_next - time.perf_counter()
            if dt > 0:
                time.sleep(dt)
            else:
                t_next = time.perf_counter()
    except (BrokenPipeError, ConnectionResetError) as e:
        print(f"接收端断开: {e!r}", flush=True)
    finally:
        try:
            s.close()
        except Exception:                          # noqa: BLE001
            pass
        grab.close()
        print(f"发送结束，共 {n} 帧", flush=True)


# ------------------------------------------------------------------ 接收端
def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def cmd_recv(a):
    import os

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)
    from tools.lkvm_writer import Writer

    import cv2
    import numpy as np

    host, _, port = a.listen.rpartition(":")
    port = int(port or DEFAULT_PORT)
    host = host or "0.0.0.0"
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(1)
    print(f"接收端监听 {host}:{port}  发布到 LKVM <{a.name}>", flush=True)

    wr = None
    n = 0
    while True:
        try:
            conn, peer = srv.accept()
        except KeyboardInterrupt:
            break
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        print(f"发送端已连接: {peer}", flush=True)
        try:
            while True:
                head = _recv_exact(conn, _HDR.size)
                if head is None:
                    break
                magic, seq, w, h, ts_ns, dlen = _HDR.unpack(head)
                if magic != MAGIC or dlen <= 0 or dlen > 32 * 1024 * 1024:
                    print(f"  坏包(magic={magic!r} len={dlen})，断开", flush=True)
                    break
                payload = _recv_exact(conn, dlen)
                if payload is None:
                    break
                img = cv2.imdecode(np.frombuffer(payload, np.uint8),
                                   cv2.IMREAD_COLOR)
                if img is None:
                    continue
                if wr is None:
                    wr = Writer(a.name, max_width=max(w, 1920),
                                max_height=max(h, 1080), fmt_code=1,
                                fps=a.fps)
                    print(f"  LKVM 段已创建: {wr.name} slot={wr.slot} "
                          f"（等待首帧）", flush=True)
                wr.push(img)
                n += 1
                if n % max(1, int(a.fps)) == 0:
                    age = (time.perf_counter_ns() - ts_ns) / 1e6
                    print(f"  已收 {n} 帧 {w}x{h} 端到端≈{age:.1f}ms", flush=True)
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            try:
                conn.close()
            except Exception:                      # noqa: BLE001
                pass
            print("发送端断开，等待重连…", flush=True)
    if wr is not None:
        wr.close()                                 # 会把 writer_pid 写 0
    srv.close()


def main():
    ap = argparse.ArgumentParser(description="LKVM 跨机桥（游戏机 send / 机器人机 recv）")
    sub = ap.add_subparsers(dest="mode", required=True)

    p1 = sub.add_parser("send", help="在**游戏机**上跑：抓画面 -> JPEG -> TCP")
    p1.add_argument("--host", required=True, help="接收端 IP（机器人机）")
    p1.add_argument("--port", type=int, default=DEFAULT_PORT)
    p1.add_argument("--source", default="screen", choices=["screen"])
    p1.add_argument("--size", nargs=2, type=int, default=[1920, 1080],
                    metavar=("W", "H"),
                    help="目标尺寸（与 device.yaml 的 capture.size 一致）")
    p1.add_argument("--crop", default="")
    p1.add_argument("--fps", type=float, default=30.0)
    p1.add_argument("--quality", type=int, default=70)
    p1.add_argument("--scale", type=float, default=1.0)
    p1.add_argument("--seconds", type=float, default=0.0)
    p1.add_argument("--wait", type=float, default=600.0)

    p2 = sub.add_parser("recv", help="在**机器人机**上跑：收帧 -> 写本机 LKVM 段")
    p2.add_argument("--listen", default=f"0.0.0.0:{DEFAULT_PORT}")
    p2.add_argument("--name", default="LocalKVM_Frame_v1")
    p2.add_argument("--fps", type=float, default=60.0)

    a = ap.parse_args()
    if a.mode == "send":
        cmd_send(a)
    else:
        cmd_recv(a)


if __name__ == "__main__":
    main()