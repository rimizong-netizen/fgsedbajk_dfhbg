"""KINGSMAN 画面发送端（游戏机双击就能用，无命令行）

作用：把游戏窗口画面抓下来 -> JPEG -> TCP 发给机器人机上的
      `\u63a5\u6536\u7aef`（tools/lkvm_net.py recv），由它写本机 LKVM 共享内存给 KINGSMAN 读。

特点：
  · 双击运行，图形界面，不需要命令行
  · 设置存 `sender_config.json`（跟 exe 同目录），下次自动带出
  · 端口/窗口/裁切/帧率/质量/缩放 都能调；有实时日志与状态灯
  · 只抓屏 + 发帧：不注入、不读游戏内存、不发键鼠
"""
from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

MAGIC = b"KVL1"
HDR = struct.Struct(">4sIHHQI")
APP_TITLE = "KINGSMAN 画面发送端 v1.0"


_LOG_OK = {"on": False}


def _flog(msg: str):
    """只在 debug_log=true 时写文件（默认不留日志）"""
    if not _LOG_OK["on"]:
        return
    try:
        base = os.path.dirname(sys.executable if getattr(sys, "frozen", False)
                               else os.path.abspath(__file__))
        p = os.path.join(base, "sender_debug.log")
        if os.path.exists(p) and os.path.getsize(p) > 2 * 1024 * 1024:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + str(msg) + "\n")
    except Exception:                              # noqa: BLE001
        pass
CFG_NAME = "sender_config.json"

DEFAULTS = {
    "host": "192.168.1.2",
    "port": 443,          # 伪装成 HTTPS 端口（接收端也监听 443）
    "source": "screen",      # 固定全屏采集（与 KINGSMAN 采集卡逻辑一致）
    "window": "",            # 保留字段（全屏模式下不用）
    "crop": "",              # "x,y,w,h" 或空
    "size": [1920, 1080],    # 与 device.yaml 的 capture.size 一致（1:1 不缩放）
    "fps": 30,               # 与 device.yaml 的 capture.fps 一致
    "quality": 85,          # 实测 q70 会让 <20px 命中从 88% 掉到 71%，q85/q90 基本无损
    "scale": 1.0,
    "auto_send": True,       # 双击打开就自动开始发送
    "start_hidden": True,    # 隐藏运行（无窗口/无任务栏/无 Alt-Tab）
    "debug_log": False,      # 默认不写 sender_debug.log（少留痕迹）
    "portable": False,       # False=配置放 %LOCALAPPDATA%\KMSender
    "autostart": False,      # 开机自启（HKCU Run）
    "idle_exit_s": 180,      # 未连上接收端多久就自动退出（0=不退出）
    "max_run_s": 0,          # 最长运行秒数（0=不限）
}


# ----------------------------------------------------------------- 采集
def list_windows(keyword: str = ""):
    try:
        import win32gui
    except Exception:                              # noqa: BLE001
        return []
    out = []

    def _cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        t = win32gui.GetWindowText(hwnd)
        if not t:
            return
        l, tp, r, b = win32gui.GetClientRect(hwnd)
        if r - l < 64 or b - tp < 64:
            return
        if keyword and keyword.lower() not in t.lower():
            return
        out.append((t, r - l, b - tp))

    win32gui.EnumWindows(_cb, None)
    return out


class WindowGrabber:
    def __init__(self, keyword: str, crop=None):
        self.keyword = keyword
        self.crop = crop
        self.hwnd = None
        self._w = self._h = 0
        self._bmp = None
        self._hwnd_dc = None

    def find(self):
        import win32gui
        if self.hwnd and win32gui.IsWindow(self.hwnd):
            return self.hwnd

        def _cb(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            t = win32gui.GetWindowText(hwnd)
            if t and self.keyword.lower() in t.lower():
                self._hit = hwnd
                return

        self._hit = None
        win32gui.EnumWindows(_cb, None)
        self.hwnd = self._hit
        self._bmp = None
        return self.hwnd

    def grab(self):
        import numpy as np
        import win32gui
        import win32ui
        if not self.find():
            return None
        l, t, r, b = win32gui.GetClientRect(self.hwnd)
        w, h = r - l, b - t
        if w < 64 or h < 64:
            return None
        if self._bmp is None or (w, h) != (self._w, self._h):
            self._w, self._h = w, h
            self._hwnd_dc = win32gui.GetWindowDC(self.hwnd)
            mfc = win32ui.CreateDCFromHandle(self._hwnd_dc)
            self._mfc = mfc
            self._save = mfc.CreateCompatibleDC()
            self._bmp = win32ui.CreateBitmap()
            self._bmp.CreateCompatibleBitmap(mfc, w, h)
            self._save.SelectObject(self._bmp)
        ctypes = __import__("ctypes")
        ctypes.windll.user32.PrintWindow(self.hwnd, self._save.GetSafeHdc(), 3)
        raw = self._bmp.GetBitmapBits(True)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 4)
        return self._crop(arr)

    def _crop(self, arr):
        if not self.crop:
            return arr
        x, y, cw, ch = self.crop
        h, w = arr.shape[:2]
        x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
        cw = min(cw, w - x); ch = min(ch, h - y)
        if cw < 32 or ch < 32:
            return arr
        return arr[y:y + ch, x:x + cw]


class ScreenGrabber:
    """整屏抓取（GDI BitBlt）—— DC 与位图**只建一次**，按帧复用

    2026-11-30: 原来每帧新建 DC/位图（1920x1080 每帧 8MB），导致游戏机内存飙到 90%+。
    现在: 尺寸不变就复用同一套 DC+位图，只在分辨率变化时重建，close() 统一释放。
    """

    def __init__(self, crop=None):
        self.crop = crop
        self._w = self._h = 0
        self._bmp = None
        self._save = None
        self._mfc = None
        self._hdc = None
        self._desk = None
        self.frames = 0

    # ------------------------------------------------------------------
    def find(self):
        return 1

    def _release(self):
        try:
            if self._bmp is not None:
                import win32gui
                win32gui.DeleteObject(self._bmp.GetHandle())
        except Exception:                          # noqa: BLE001
            pass
        for attr in ("save", "mfc"):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.DeleteDC()
                except Exception:                  # noqa: BLE001
                    pass
        try:
            if self._hdc is not None and self._desk is not None:
                import win32gui
                win32gui.ReleaseDC(self._desk, self._hdc)
        except Exception:                          # noqa: BLE001
            pass
        self._bmp = self._save = self._mfc = self._hdc = self._desk = None
        self._w = self._h = 0

    def _ensure(self, w, h):
        if self._bmp is not None and (w, h) == (self._w, self._h):
            return True
        import win32gui
        import win32ui
        self._release()
        self._desk = win32gui.GetDesktopWindow()
        self._hdc = win32gui.GetWindowDC(self._desk)
        self._mfc = win32ui.CreateDCFromHandle(self._hdc)
        self._save = self._mfc.CreateCompatibleDC()
        self._bmp = win32ui.CreateBitmap()
        self._bmp.CreateCompatibleBitmap(self._mfc, w, h)
        self._save.SelectObject(self._bmp)
        self._w, self._h = w, h
        return True

    # ------------------------------------------------------------------
    def grab(self):
        import numpy as np
        import win32api
        import win32con
        w = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        h = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
        if w < 64 or h < 64:
            return None
        if not self._ensure(w, h):
            return None
        self._save.BitBlt((0, 0), (w, h), self._mfc, (0, 0), win32con.SRCCOPY)
        raw = self._bmp.GetBitmapBits(True)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 4)
        self.frames += 1
        if self.crop:
            x, y, cw, ch = self.crop
            x = max(0, min(x, w - 1)); y = max(0, min(y, h - 1))
            cw = min(cw, w - x); ch = min(ch, h - y)
            if cw >= 32 and ch >= 32:
                arr = arr[y:y + ch, x:x + cw]
        return arr

    def close(self):
        self._release()


# ----------------------------------------------------------------- 发送
class Sender:
    def __init__(self, cfg, log, on_idle=None):
        self.cfg = cfg
        self.log = log
        self.on_idle = on_idle
        self.stop = threading.Event()
        self.th = None
        self.sock = None
        self.frames = 0
        self.kb = 0
        self.fps = 0.0
        self.state = "idle"

    def start(self):
        if self.th is not None and self.th.is_alive():
            return
        _flog(f"Sender.start cfg={self.cfg}")
        self.stop.clear()
        self.state = "connecting"
        self.frames = 0
        self.kb = 0
        self.th = threading.Thread(target=self._run, name="sender", daemon=True)
        self.th.start()

    def _exit_app(self):
        if self.on_idle is not None:
            try:
                self.on_idle()
            except Exception:                      # noqa: BLE001
                pass

    def stop_now(self):
        self.stop.set()
        th = self.th
        if th is not None and th.is_alive():
            th.join(timeout=2.0)
        self.th = None
        self.state = "idle"
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:                          # noqa: BLE001
            pass
        self.sock = None

    def _run(self):
        import cv2
        try:
            cv2.setNumThreads(1)          # 1080p JPEG 编码用 1 线程更省内存/更稳
        except Exception:                          # noqa: BLE001
            pass
        cfg = self.cfg
        crop = None
        if str(cfg.get("crop") or "").strip():
            try:
                crop = tuple(int(v) for v in str(cfg["crop"]).split(","))
                if len(crop) != 4:
                    raise ValueError
            except Exception:
                self.log("裁切格式应为 x,y,w,h（留空=不裁）")
                self.state = "error"
                return
        # 全屏采集（不做窗口抓取）；桌面分辨率与目标尺寸不同时缩放对齐
        grab = ScreenGrabber(crop)
        period = 1.0 / max(1.0, float(cfg.get("fps", 30)))
        t_next = time.perf_counter()
        t_stat = time.perf_counter()
        n_stat = 0
        self.state = "waiting"
        # 连接（带重试，接收端没起也能一直等）
        self.log(f"连接 {cfg['host']}:{cfg['port']} …")
        _idle0 = float(cfg.get("idle_exit_s") or 0)
        _t_conn0 = time.time()
        while not self.stop.is_set():
            if _idle0 > 0 and time.time() - _t_conn0 > _idle0:
                self.log(f"未连上接收端 {_idle0:.0f}s，自动退出（少留痕迹）")
                self.state = "idle"
                if self.on_idle is not None:
                    try:
                        self.on_idle()
                    except Exception:              # noqa: BLE001
                        pass
                return
            try:
                self.sock = socket.create_connection(
                    (str(cfg["host"]), int(cfg["port"])), timeout=3)
                self.sock.setsockopt(socket.IPPROTO_TCP,
                                     socket.TCP_NODELAY, 1)
                _flog("  connected")
                self.log("已连接接收端，开始发送")
                self.state = "running"
                t_alive = time.time()
                break
            except OSError as e:
                _flog(f"  connect fail {e!r}")
                self.log(f"  连接失败({e.__class__.__name__})，2s 后重试")
                self.stop.wait(2.0)
        if self.stop.is_set():
            self.state = "idle"
            return
        seq = 0
        t_alive = time.time()          # 最近一次"连上并且在用"的时间
        t_start = time.time()
        idle_exit = float(cfg.get("idle_exit_s") or 0)
        max_run = float(cfg.get("max_run_s") or 0)
        while not self.stop.is_set():
            if (idle_exit > 0 and self.state != "running"
                    and time.time() - t_alive > idle_exit):
                self.log(f"未连上接收端 {idle_exit:.0f}s，自动退出（少留痕迹）")
                self._exit_app()
                break
            if max_run > 0 and time.time() - t_start > max_run:
                self.log(f"已运行 {max_run:.0f}s，自动退出（限时运行）")
                self._exit_app()
                break
            frame = grab.grab()
            if frame is None or self.frames % 120 == 0:
                _flog(f"  grab={'None' if frame is None else frame.shape}")
            if frame is None:
                self.state = "waiting"
                if not self._once("noframe"):
                    self.log("抓不到画面：检查窗口标题/是否被最小化")
                self.stop.wait(0.3)
                continue
            h, w = frame.shape[:2]
            # ① 先与 KINGSMAN 采集卡的目标尺寸对齐（device.yaml: size=[1920,1080]）
            tgt = cfg.get("size") or [0, 0]
            try:
                tw, th = int(tgt[0]), int(tgt[1])
            except Exception:                      # noqa: BLE001
                tw = th = 0
            if tw >= 64 and th >= 64 and (w, h) != (tw, th):
                frame = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA)
                h, w = th, tw
            # ② 再按 scale 做可选的降采样（默认 1.0 = 不动）
            sc = float(cfg.get("scale", 1.0) or 1.0)
            if 0.05 < sc < 0.999:
                frame = cv2.resize(frame, (max(16, int(w * sc)),
                                           max(16, int(h * sc))),
                                   interpolation=cv2.INTER_AREA)
                h, w = frame.shape[:2]
            bgr = frame[:, :, :3] if frame.shape[2] == 4 else frame
            ok, buf = cv2.imencode(
                ".jpg", bgr,
                [int(cv2.IMWRITE_JPEG_QUALITY),
                 int(cfg.get("quality", 70))])
            if not ok:
                continue
            data = buf.tobytes()
            seq += 1
            try:
                self.sock.sendall(HDR.pack(MAGIC, seq, w, h,
                                           time.perf_counter_ns(),
                                           len(data)) + data)
            except OSError as e:
                self.log(f"发送断开({e.__class__.__name__})，回到连接状态")
                try:
                    self.sock.close()
                except Exception:                  # noqa: BLE001
                    pass
                self.state = "waiting"
                seq -= 1
                self.stop.wait(1.0)
                while not self.stop.is_set():
                    try:
                        self.sock = socket.create_connection(
                            (str(cfg["host"]), int(cfg["port"])), timeout=3)
                        self.sock.setsockopt(socket.IPPROTO_TCP,
                                             socket.TCP_NODELAY, 1)
                        self.log("已重连接收端")
                        self.state = "running"
                        break
                    except OSError:
                        self.stop.wait(2.0)
                continue
            self.frames += 1
            n_stat += 1
            t_alive = time.time()
            self.kb = len(data)
            now = time.perf_counter()
            if now - t_stat >= 1.0:
                self.fps = n_stat / (now - t_stat)
                t_stat, n_stat = now, 0
            t_next += period
            dt = t_next - now
            if dt > 0:
                self.stop.wait(dt)
            else:
                t_next = now
        try:
            self.sock.close()
        except Exception:                          # noqa: BLE001
            pass
        self.sock = None
        try:
            grab.close()                           # 释放常驻的 DC/位图
        except Exception:                          # noqa: BLE001
            pass
        self.state = "idle"
        self.log(f"已停止（共发送 {self.frames} 帧）")

    def _once(self, key):
        seen = getattr(self, "_once_keys", None)
        if seen is None:
            seen = self._once_keys = set()
        if key in seen:
            return True
        seen.add(key)
        return False


# ----------------------------------------------------------------- 界面
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("620x560")
        root.minsize(560, 520)
        try:
            root.iconbitmap(default="")
        except Exception:                          # noqa: BLE001
            pass
        self.cfg = self._load()
        _LOG_OK["on"] = bool(self.cfg.get("debug_log"))
        _flog(f"BOOT frozen={getattr(sys, 'frozen', False)} "
              f"cfg={self._cfg_path()} data={self.cfg}")
        self.sender = None
        self._build()
        self._tick()

    # ---------- 配置 ----------
    def _cfg_path(self):
        # 注意: _load() 会先调这里, 那时 self.cfg 还不存在 -> 必须用 getattr 兜底
        if bool(getattr(self, "cfg", {}).get("portable", False)):
            base = os.path.dirname(sys.executable
                                   if getattr(sys, "frozen", False)
                                   else os.path.abspath(__file__))
            return os.path.join(base, CFG_NAME)
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(root, "KMSender")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:                          # noqa: BLE001
            pass
        return os.path.join(d, CFG_NAME)

    def _load(self):
        cfg = dict(DEFAULTS)
        try:
            with open(self._cfg_path(), encoding="utf-8-sig") as f:
                cfg.update(json.load(f) or {})
        except Exception:                          # noqa: BLE001
            pass
        return cfg

    def _save(self):
        try:
            with open(self._cfg_path(), "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
        except Exception:                          # noqa: BLE001
            pass

    # ---------- 界面 ----------
    def _build(self):
        pad = {"padx": 8, "pady": 4}
        top = tk.LabelFrame(self.root, text=" 接收端（机器人机） ")
        top.pack(fill="x", padx=10, pady=(10, 6))
        tk.Label(top, text="IP").grid(row=0, column=0, **pad)
        self.v_host = tk.StringVar(value=str(self.cfg["host"]))
        tk.Entry(top, textvariable=self.v_host, width=20).grid(
            row=0, column=1, **pad)
        tk.Label(top, text="端口").grid(row=0, column=2, **pad)
        self.v_port = tk.StringVar(value=str(self.cfg["port"]))
        tk.Entry(top, textvariable=self.v_port, width=8).grid(
            row=0, column=3, **pad)
        tk.Label(top, text="（机器人机先开「接收端(本机)」，"
                           "防火墙放行该端口）",
                 fg="#777").grid(row=1, column=0, columnspan=4, sticky="w",
                                 padx=8)

        src = tk.LabelFrame(self.root, text=" 采集方式（全屏，与 KINGSMAN 采集卡一致） ")
        src.pack(fill="x", padx=10, pady=6)
        tk.Label(src,
                 text="全屏采集（游戏建议设为全屏无标题栏）"
                      "，与 KINGSMAN 采集卡一样 1:1 不缩放",
                 fg="#555").grid(row=0, column=0, columnspan=4, sticky="w", padx=8, pady=2)
        tk.Label(src, text="目标尺寸 W x H").grid(row=1, column=0, sticky="w", padx=8)
        self.v_w = tk.StringVar(value=str(self.cfg.get("size", [1920, 1080])[0]))
        self.v_h = tk.StringVar(value=str(self.cfg.get("size", [1920, 1080])[1]))
        tk.Entry(src, textvariable=self.v_w, width=7).grid(row=1, column=1, sticky="w")
        tk.Entry(src, textvariable=self.v_h, width=7).grid(row=1, column=2, sticky="w")
        tk.Label(src, text="裁切 x,y,w,h（留空=全屏）").grid(
            row=2, column=0, sticky="w", padx=8, pady=2)
        self.v_crop = tk.StringVar(value=str(self.cfg["crop"]))
        tk.Entry(src, textvariable=self.v_crop, width=24).grid(
            row=2, column=1, columnspan=2, sticky="w", pady=2)

        par = tk.LabelFrame(self.root, text=" 画质 / 帧率 ")
        par.pack(fill="x", padx=10, pady=6)
        tk.Label(par, text="帧率").grid(row=0, column=0, padx=8, pady=4)
        self.v_fps = tk.StringVar(value=str(self.cfg["fps"]))
        ttk.Combobox(par, textvariable=self.v_fps, width=6,
                     values=["15", "20", "24", "30", "45", "60"]
                     ).grid(row=0, column=1)
        tk.Label(par, text="JPEG 质量").grid(row=0, column=2, padx=8)
        self.v_q = tk.StringVar(value=str(self.cfg["quality"]))
        ttk.Combobox(par, textvariable=self.v_q, width=6,
                     values=["70", "80", "85", "90", "95"]).grid(row=0, column=3)
        tk.Label(par, text="缩放").grid(row=0, column=4, padx=8)
        self.v_scale = tk.StringVar(value=str(self.cfg["scale"]))
        ttk.Combobox(par, textvariable=self.v_scale, width=6,
                     values=["1", "0.75", "0.6", "0.5"]).grid(row=0, column=5)

        self.v_auto = tk.BooleanVar(value=bool(self.cfg.get("auto_send", True)))
        chk = tk.Frame(self.root)
        chk.pack(anchor="w", padx=12)
        tk.Checkbutton(chk, text="启动即发送",
                       variable=self.v_auto).pack(side="left")
        self.v_hidden = tk.BooleanVar(value=bool(self.cfg.get("start_hidden",
                                                              True)))
        tk.Checkbutton(chk, text="隐藏运行(无窗口)",
                       variable=self.v_hidden).pack(side="left", padx=10)
        self.v_autoos = tk.BooleanVar(value=bool(self.cfg.get("autostart",
                                                              False)))
        cb_os = tk.Checkbutton(chk, text="开机自启",
                               variable=self.v_autoos,
                               command=lambda: self.set_autostart(
                                   bool(self.v_autoos.get())))
        cb_os.pack(side="left", padx=10)
        self.v_dbg = tk.BooleanVar(value=bool(self.cfg.get("debug_log", False)))
        tk.Checkbutton(chk, text="写调试日志",
                       variable=self.v_dbg).pack(side="left", padx=10)

        btns = tk.Frame(self.root)
        btns.pack(fill="x", padx=10, pady=8)
        self.btn_start = tk.Button(btns, text="▶ 开始发送", height=2, width=16,
                                   command=self._start,
                                   bg="#1f6feb", fg="white")
        self.btn_start.pack(side="left")
        self.btn_stop = tk.Button(btns, text="■ 停止", height=2, width=10,
                                  command=self._stop, state="disabled")
        self.btn_stop.pack(side="left", padx=8)
        tk.Button(btns, text="保存设置", height=2, width=10,
                  command=self._save_from_ui).pack(side="left", padx=8)

        self.lbl = tk.Label(self.root, text="未开始", anchor="w",
                            fg="#333", font=("Microsoft YaHei", 10, "bold"))
        self.lbl.pack(fill="x", padx=12)
        self.txt = tk.Text(self.root, height=12, font=("Consolas", 9))
        self.txt.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        _LOG_OK["on"] = bool(self.cfg.get("debug_log"))
        self.log("把 IP 填成机器人机的地址；机器人机上先开『接收端(本机)』")
        self.log("提示：勾上『启动即发送』后，以后双击本程序就会自动推流")
        if self.v_auto.get():
            self.root.after(900, self._auto_start)

    def log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        self.txt.insert("end", f"{ts} {msg}\n")
        self.txt.see("end")
        if int(self.txt.index("end-1c").split(".")[0]) > 400:
            self.txt.delete("1.0", "120.0")

    # ---------- 动作 ----------
    def _collect(self, quiet: bool = False) -> bool:
        try:
            self.cfg.update({
                "host": self.v_host.get().strip(),
                "port": int(self.v_port.get()),
                "source": "screen",
                "size": [int(self.v_w.get()), int(self.v_h.get())],
                "crop": self.v_crop.get().strip(),
                "fps": float(self.v_fps.get()),
                "quality": int(self.v_q.get()),
                "scale": float(self.v_scale.get()),
                "auto_send": bool(self.v_auto.get()),
                "start_hidden": bool(self.v_hidden.get()),
                "debug_log": bool(self.v_dbg.get()),
                "autostart": bool(self.v_autoos.get()),
            })
            _LOG_OK["on"] = bool(self.cfg.get("debug_log"))
            return True
        except Exception as e:                     # noqa: BLE001
            if not quiet:
                messagebox.showerror(APP_TITLE, f"设置有误: {e!r}")
            return False

    def _save_from_ui(self):
        if not self._collect():
            return
        self._save()
        self.log("设置已保存（下次打开自动带出）")

    def _auto_start(self):
        try:
            _flog(f"auto_start sender={getattr(self.sender, 'state', None)}")
            if self.sender is None or self.sender.state == "idle":
                self.log("启动即发送：已自动开始")
                self._start()
        except Exception:                          # noqa: BLE001
            pass

    def _start(self):
        self._collect(quiet=True)       # 只读 UI 到内存，不落盘（避免冲掉用户手填的 IP）
        s = Sender(dict(self.cfg), self.log,
                   on_idle=lambda: self.root.after(0, self.on_close))
        self.sender = s
        s.start()
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")

    def _toggle(self):
        s = self.sender
        if s is not None and s.state != "idle":
            self._stop()
        else:
            self._start()

    def set_autostart(self, on: bool):
        """开机自启（隐藏模式启动）——写入 HKCU Run，默认关"""
        try:
            import winreg
            exe = (sys.executable if getattr(sys, "frozen", False)
                   else os.path.abspath(__file__))
            key = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                                winreg.KEY_SET_VALUE) as k:
                if on:
                    cmd = f'"{exe}" --hidden'
                    if not getattr(sys, "frozen", False):
                        cmd = (f'"{exe}" "{os.path.abspath(__file__)}" '
                               f'--hidden')
                    winreg.SetValueEx(k, "KMSender", 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(k, "KMSender")
                    except FileNotFoundError:
                        pass
            self.cfg["autostart"] = bool(on)
            self._save()
            self.log("开机自启: " + ("已开启（隐藏启动）" if on else "已关闭"))
        except Exception as e:                     # noqa: BLE001
            self.log(f"开机自启设置失败: {e!r}")

    def _stop(self):
        if self.sender is not None:
            self.sender.stop_now()
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")

    def _tick(self):
        s = self.sender
        if s is not None:
            state_cn = {"idle": "未开始", "connecting": "连接中…",
                        "waiting": "等待接收端/画面",
                        "running": f"发送中 · {s.frames} 帧 · "
                                   f"{s.fps:.1f} fps · {s.kb/1024:.0f} KB/帧",
                        "error": "出错"}.get(s.state, s.state)
            color = "#1a7f37" if s.state == "running" else "#b26a00"
            self.lbl.configure(text=state_cn, fg=color)
            if s.state == "idle" and self.btn_start["state"] == "disabled":
                self.btn_start.configure(state="normal")
                self.btn_stop.configure(state="disabled")
        self.root.after(400, self._tick)

    def on_close(self):
        try:
            if self.sender is not None:
                self.sender.stop_now()
        except Exception:                          # noqa: BLE001
            pass
        self._save_from_ui()
        self.root.destroy()


HOTKEY_SHOW, HOTKEY_TOGGLE, HOTKEY_QUIT = 1, 2, 3
_WIN = None


def _single_instance() -> bool:
    """同一个用户只允许一个发送端（重复双击静默退出，不留第二个进程）"""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        h = k32.CreateMutexW(None, False, "Local\\KMSender_SingleInstance")
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            return False
        _LOG_OK.setdefault("mutex", h)
        return True
    except Exception:                              # noqa: BLE001
        return True


def _start_hotkeys(win, on_show, on_toggle, on_quit):
    """单独线程跑 Win32 热键消息循环（不占 Tk 主线程）"""
    import threading

    def _run():
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        if not u32.RegisterHotKey(None, HOTKEY_SHOW, 0x0003, 0x78):   # ^!F9
            pass
        u32.RegisterHotKey(None, HOTKEY_TOGGLE, 0x0003, 0x79)          # ^!F10
        u32.RegisterHotKey(None, HOTKEY_QUIT, 0x0003, 0x7B)            # ^!F12
        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:                                   # WM_HOTKEY
                if msg.wParam == HOTKEY_SHOW:
                    on_show()
                elif msg.wParam == HOTKEY_TOGGLE:
                    on_toggle()
                elif msg.wParam == HOTKEY_QUIT:
                    on_quit()

    threading.Thread(target=_run, name="hotkeys", daemon=True).start()


def main():
    try:
        if not _single_instance():
            # 已经在跑：明确提示（否则用户觉得"双击没反应"）
            try:
                import tkinter as _tk
                import tkinter.messagebox as _mb
                _r = _tk.Tk()
                _r.withdraw()
                _mb.showinfo(
                    "KINGSMAN 发送端",
                    "发送端已经在运行。\n\n"
                    "· 隐藏窗口时按 Ctrl+Alt+F9 显示\n"
                    "· 开始/停止 Ctrl+Alt+F10\n"
                    "· 退出 Ctrl+Alt+F12")
                _r.destroy()
            except Exception:                      # noqa: BLE001
                pass
            return
        root = tk.Tk()
        app = App(root)
        root.protocol("WM_DELETE_WINDOW", app.on_close)

        def _show():
            try:
                root.after(0, lambda: (root.deiconify(), root.lift(),
                                       root.focus_force()))
            except Exception:                      # noqa: BLE001
                pass

        def _toggle():
            try:
                root.after(0, app._toggle)
            except Exception:                      # noqa: BLE001
                pass

        def _quit():
            try:
                root.after(0, app.on_close)
            except Exception:                      # noqa: BLE001
                pass

        if app.cfg.get("start_hidden"):
            root.withdraw()                        # 隐藏：无窗口/无任务栏
            app.log("已隐藏运行 · Ctrl+Alt+F9 显示 · F10 开始/停止 · F12 退出")
        _start_hotkeys(root, _show, _toggle, _quit)
        root.mainloop()
    except Exception:
        import traceback
        _flog("FATAL " + traceback.format_exc())


if __name__ == "__main__":
    main()