"""LKVM v1 共享内存写入端（跑在游戏那台机器上）

把「游戏窗口」的画面按固定 fps 写进命名共享内存，kingsman 的测谎代打从里面只读取帧。
协议与 UnifiedMonitor v1.2.3 一致（64 字节头 + 双缓冲），kingsman 侧用 core/lkvm.py 读。

用法：
    # 先列出窗口标题
    python tools\\lkvm_writer.py list

    # 只写小游戏面板（推荐：带宽最小、无 HUD 干扰）
    python tools\\lkvm_writer.py run --name LocalKVM_Frame_v1 --fps 60 ^
        --window "Game" --crop 496,193,915,613

    # 写整个客户端画面
    python tools\\lkvm_writer.py run --name LocalKVM_Frame_v1 --fps 60 --window "Game"

说明：
  * `--crop x,y,w,h` 是**窗口客户区坐标**（不是屏幕坐标）；只写这块
  * 写入格式固定 BGRA（fmt_code=3），kingsman 侧零转换直接 cv2 用
  * 双缓冲：先写非活跃块 -> 再翻转 active_slot + seq+1（读者永远拿整帧）
  * 窗口最小化/被遮挡时 PrintWindow 仍能取到内容（PW_RENDERFULLCONTENT）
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
import ctypes
import mmap
import os
import re
import struct
import sys
import time

MAGIC = b"LKVM"
VERSION = 1
HEADER_SIZE = 64
_HDR = struct.Struct("<4sIIIIIII Q Q I 12x")
assert _HDR.size == HEADER_SIZE


# ---------------------------------------------------------------- 共享内存
FMT_BGR = 1
FMT_BGRA = 3
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


def normalize_name(name: str) -> str:
    n = str(name or "").strip()
    if n.startswith("Global\\"):
        raise ValueError("不要加 Global\\ 前缀（session 内可见即可）")
    if not _NAME_RE.match(n):
        raise ValueError(f"名字不合法: {n!r}（仅允许字母数字 _ . - ，最长 128）")
    return n


def expected_len(fmt_code: int, w: int, h: int) -> int:
    if fmt_code in (0, 6, 10):
        return w * h * 2
    if fmt_code in (2, 7, 8, 9):
        return w * h * 3 // 2
    if fmt_code in (3, 5):
        return w * h * 4
    return w * h * 3


class Writer:
    """LKVM v1 写入端（锁自由双缓冲；slot_size 创建后固定）"""

    def __init__(self, name: str, max_width: int = 1920,
                 max_height: int = 1080, fmt_code: int = FMT_BGR,
                 fps: float = 60.0):
        self.name = normalize_name(name)
        self.fmt = int(fmt_code)
        self.fps = max(1.0, float(fps or 60.0))
        self.max_w, self.max_h = int(max_width), int(max_height)
        raw = expected_len(self.fmt, self.max_w, self.max_h)
        self.slot = max(6144, ((raw + 4095) // 4096) * 4096)
        if self.slot > 64 * 1024 * 1024:
            raise ValueError("slot_size 超过 64 MiB 上限，请降低 max 分辨率")
        self.size = 2 * self.slot + HEADER_SIZE
        self.pid = os.getpid()
        self.seq = 0
        self._slot = 1
        self.seg = mmap.mmap(-1, self.size, tagname=self.name)
        self._w = self._h = 0
        self._write_header(0, 0)

    # ---- 头 ----
    def _write_header(self, active: int, data_len: int):
        h = _HDR.pack(MAGIC, VERSION, self.slot, active, self._w, self._h,
                      self.fmt, data_len, self.seq,
                      time.perf_counter_ns(), self.pid)
        self.seg.seek(0)
        self.seg.write(h)

    # ---- 发布 ----
    def push(self, frame) -> int:
        """frame: numpy HxWx3(BGR) 或 HxWx4(BGRA)；自动判格式并紧打包"""
        import numpy as np
        if frame is None:
            return self.seq
        arr = np.ascontiguousarray(frame)
        h, w = arr.shape[:2]
        ch = arr.shape[2] if arr.ndim == 3 else 1
        fmt = FMT_BGR if ch == 3 else FMT_BGRA if ch == 4 else self.fmt
        need = expected_len(fmt, w, h)
        if need > self.slot or w > self.max_w or h > self.max_h:
            # 超了：重建更大的段（slot 只增不减，避免读者看到尺寸跳变）
            self._grow(max(w, self.max_w), max(h, self.max_h))
        payload = arr.tobytes() if arr.flags["C_CONTIGUOUS"] else \
            np.ascontiguousarray(arr).tobytes()
        payload = payload[:need]
        target = 0 if self.seq == 0 else (1 - self._slot)
        self.seg.seek(HEADER_SIZE + target * self.slot)
        self.seg.write(payload)
        self.seq += 1
        self._slot = target
        self._w, self._h = w, h
        self.fmt = fmt
        self._write_header(target, need)
        return self.seq

    def _grow(self, w: int, h: int):
        seg = getattr(self, "seg", None)
        try:
            if seg is not None:
                seg.close()
        except Exception:                              # noqa: BLE001
            pass
        self.max_w, self.max_h = int(w), int(h)
        raw = expected_len(self.fmt, self.max_w, self.max_h)
        self.slot = max(6144, ((raw + 4095) // 4096) * 4096)
        self.size = 2 * self.slot + HEADER_SIZE
        self.seg = mmap.mmap(-1, self.size, tagname=self.name)
        self._slot = 1

    # ---- 退出 ----
    def close(self):
        """优雅退出：先把 writer_pid 写 0（读者立刻知道写入端没了），再关句柄"""
        try:
            self._write_header(self._slot, 0)
            self.pid = 0
            self._write_header(self._slot, 0)
        except Exception:                              # noqa: BLE001
            pass
        try:
            self.seg.close()
        except Exception:                              # noqa: BLE001
            pass


# ---------------------------------------------------------------- 抓窗口
def list_windows(keyword: str = ""):
    import win32gui

    out = []

    def _cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        l, t, r, b = win32gui.GetClientRect(hwnd)
        if r - l < 64 or b - t < 64:
            return
        if keyword and keyword.lower() not in title.lower():
            return
        out.append((hwnd, title, r - l, b - t))

    win32gui.EnumWindows(_cb, None)
    return out


class ScreenGrabber:
    """抓整个主屏（GDI BitBlt）。不需要窗口标题，适合"游戏全屏/不知道标题"。"""

    def __init__(self, crop=None, monitor: int = 0):
        self.crop = crop

    def hwnd_of(self):
        return 1                                     # 永远可用

    def grab(self):
        import numpy as np
        import win32api
        import win32con
        import win32gui
        import win32ui
        hdesk = win32gui.GetDesktopWindow()
        hdc = win32gui.GetWindowDC(hdesk)
        mfc = win32ui.CreateDCFromHandle(hdc)
        save = mfc.CreateCompatibleDC()
        w = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        h = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
        if w < 64 or h < 64:
            return None
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc, w, h)
        save.SelectObject(bmp)
        save.BitBlt((0, 0), (w, h), mfc, (0, 0), win32con.SRCCOPY)
        raw = bmp.GetBitmapBits(True)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 4)
        try:
            win32gui.DeleteObject(bmp.GetHandle())
            win32gui.ReleaseDC(hdesk, hdc)
        except Exception:                          # noqa: BLE001
            pass
        if self.crop:
            x, y, cw, ch = self.crop
            x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
            cw = min(cw, w - x); ch = min(ch, h - y)
            if cw >= 32 and ch >= 32:
                arr = arr[y:y + ch, x:x + cw]
        return np.ascontiguousarray(arr)

    def close(self):
        return


def make_grabber(kind: str, keyword: str, crop):
    """kind: 'screen' -> 抓全屏；其它 -> 按窗口标题抓（找不到时**回落全屏**）"""
    if str(kind).lower() == "screen":
        return ScreenGrabber(crop)
    return WindowGrabber(keyword, crop)


class WindowGrabber:
    """PrintWindow(PW_RENDERFULLCONTENT) 抓客户区 -> BGRA ndarray"""

    def __init__(self, keyword: str, crop=None):
        self.keyword = keyword
        self.crop = crop
        self.hwnd = None
        self._dc = None
        self._bmp = None
        self._w = self._h = 0

    def hwnd_of(self):
        if self.hwnd and self._alive():
            return self.hwnd
        cands = list_windows(self.keyword)
        if not cands:
            return None
        self.hwnd = cands[0][0]
        self._reset()
        return self.hwnd

    def _alive(self):
        try:
            import win32gui
            return bool(win32gui.IsWindow(self.hwnd))
        except Exception:                          # noqa: BLE001
            return False

    def _reset(self):
        import win32gui
        import win32ui
        if self._bmp is not None:
            try:
                win32gui.DeleteObject(self._bmp.GetHandle())
            except Exception:                      # noqa: BLE001
                pass
        self._bmp = None
        self._dc = None
        try:
            l, t, r, b = win32gui.GetClientRect(self.hwnd)
            self._w, self._h = r - l, b - t
        except Exception:                          # noqa: BLE001
            self._w = self._h = 0

    def grab(self):
        import numpy as np
        import win32gui
        import win32ui
        if not self.hwnd_of():
            return None
        l, t, r, b = win32gui.GetClientRect(self.hwnd)
        w, h = r - l, b - t
        if w < 64 or h < 64:
            return None
        if (w, h) != (self._w, self._h) or self._bmp is None:
            self._w, self._h = w, h
            hwnd_dc = win32gui.GetWindowDC(self.hwnd)
            mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
            save_dc = mfc_dc.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(mfc_dc, w, h)
            save_dc.SelectObject(bmp)
            self._mfc, self._save, self._bmp = mfc_dc, save_dc, bmp
            self._hwnd_dc = hwnd_dc
        ctypes.windll.user32.PrintWindow(self.hwnd, self._save.GetSafeHdc(), 3)
        raw = self._bmp.GetBitmapBits(True)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 4)
        if self.crop:
            x, y, cw, ch = self.crop
            x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
            cw = min(cw, w - x); ch = min(ch, h - y)
            if cw >= 32 and ch >= 32:
                arr = arr[y:y + ch, x:x + cw]
        return np.ascontiguousarray(arr)

    def close(self):
        try:
            import win32gui
            if self._bmp is not None:
                win32gui.DeleteObject(self._bmp.GetHandle())
            if getattr(self, "_hwnd_dc", None):
                win32gui.ReleaseDC(self.hwnd, self._hwnd_dc)
        except Exception:                          # noqa: BLE001
            pass


def cmd_list(a):
    rows = list_windows(a.keyword or "")
    if not rows:
        print("没有可见窗口（可加关键字过滤）")
        return
    for hwnd, title, w, h in rows[:40]:
        print(f"  hwnd={hwnd:<10} {w}x{h:<6} {title[:60]}")


def cmd_run(a):
    crop = None
    if a.crop:
        try:
            crop = tuple(int(v) for v in a.crop.split(","))
            assert len(crop) == 4
        except Exception:
            print("--crop 需要 x,y,w,h")
            return
    src_kind = "screen" if str(getattr(a, "source", "window")).lower() == "screen" \
        else "window"
    grab = make_grabber(src_kind, a.window, crop)

    # ★ 关键: **先建共享内存段**（读者随时能 attach；此时 seq=0 = "还没有帧"）
    try:
        wr = Writer(a.name, max_width=a.max_width, max_height=a.max_height,
                    fmt_code=FMT_BGRA, fps=a.fps)
    except ValueError as e:
        print(f"参数错误: {e}")
        return
    print(f"共享内存已创建: {wr.name!r} slot={wr.slot} size={wr.size} "
          f"pid={wr.pid}（等第一帧发布后才算 active）", flush=True)

    # 再等画面源
    if not grab.hwnd_of():
        wait_s = max(0.0, float(getattr(a, "wait", 900.0) or 0.0))
        t0 = time.time()
        print(f"等待画面源（{'全屏' if src_kind == 'screen' else a.window!r}）"
              f"最多 {wait_s:.0f}s …", flush=True)
        while not grab.hwnd_of():
            if a.seconds and time.time() - t0 > a.seconds:
                print("超时退出")
                grab.close(); wr.close(); return
            if wait_s and time.time() - t0 > wait_s:
                print("等待超时；try: python tools/lkvm_writer.py list "
                      "或 --source screen", flush=True)
                grab.close(); wr.close(); return
            time.sleep(1.0)

    frame = grab.grab()
    if frame is None:
        print("抓不到画面（源存在但抓不到）", flush=True)
        grab.close(); wr.close(); return
    h, w = frame.shape[:2]
    print(f"开始发布: {w}x{h} BGRA @ {a.fps:.0f} fps", flush=True)

    t_end = time.time() + a.seconds if a.seconds else None
    period = 1.0 / wr.fps
    t_next = time.perf_counter()
    n = 0
    try:
        while t_end is None or time.time() < t_end:
            f = grab.grab()
            if f is not None:
                wr.push(f)
                n += 1
            t_next += period
            dt = t_next - time.perf_counter()
            if dt > 0:
                time.sleep(dt)
            else:
                t_next = time.perf_counter()
            if n % max(1, int(wr.fps)) == 0 and n:
                print(f"  已写 {n} 帧", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        grab.close()
        wr.close()                                  # 会把 writer_pid 写 0
        print(f"结束，共 {n} 帧（writer_pid 已置 0）", flush=True)


def main():
    ap = argparse.ArgumentParser(description="LKVM v1 写入端（游戏机本地抓窗口 -> 共享内存）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_list = sub.add_parser("list")
    p_list.add_argument("--keyword", default="")
    p_run = sub.add_parser("run")
    p_run.add_argument("--name", default="LocalKVM_Frame_v1")
    p_run.add_argument("--fps", type=float, default=60.0)
    p_run.add_argument("--window", default="Game")
    p_run.add_argument("--source", default="window",
                       choices=["window", "screen"],
                       help="window=按标题抓窗口；screen=抓整个主屏")
    p_run.add_argument("--crop", default="", help="客户区坐标 x,y,w,h")
    p_run.add_argument("--seconds", type=float, default=0.0)
    p_run.add_argument("--wait", type=float, default=900.0,
                       help="等窗口出现的最长秒数（默认 900）")
    p_run.add_argument("--max-width", type=int, default=1920)
    p_run.add_argument("--max-height", type=int, default=1080)
    a = ap.parse_args()
    if a.cmd == "list":
        cmd_list(a)
    else:
        cmd_run(a)


if __name__ == "__main__":
    sys.exit(main())