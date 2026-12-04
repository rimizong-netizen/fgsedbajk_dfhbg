"""共享内存（LKVM）监视面板：读 LocalKVM_Frame_v1 并实时显示

用法（在页面里）：
    self.mon = LkvmMonitorPanel(parent_card_body, log=self._lie_log)
    self.mon.start()   # 「开始监视」
    self.mon.stop()    # 「停止监视」

特性
  · 只读共享内存，不碰采集卡，不影响挂机/过测谎的帧率
  · 用 GDI StretchDIBits（失败自动退回 Tk PhotoImage）
  · 显示：分辨率、格式、seq、帧率、帧龄、撕裂/回退计数
"""
import threading
import time

import tkinter as tk

from ui import theme as T

try:
    import cv2
    _CV = True
except Exception:                                  # noqa: BLE001
    _CV = False


class LkvmMonitorPanel:
    def __init__(self, parent, log=print, shm_name: str = "", max_w=760, max_h=428):
        self.log = log
        self.shm_name = shm_name
        self.max_w, self.max_h = max_w, max_h
        self.reader = None
        self._th = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._pending = None        # (bgra_bytes, w, h) 交给 UI 线程
        self.stats = {"frames": 0, "seq": 0, "fps": 0.0, "tears": 0, "backs": 0,
                      "size": (0, 0), "fmt": "", "age_ms": 0.0}
        self._t0 = 0.0
        self._last_seq = 0
        self.overlay_fn = None       # (frame)->frame 预览标注（可选）
        self._surface = None
        self._photo = None
        self._tk_img = None

        # ---- 画布 ----
        self.frame_box = tk.Frame(parent, bg="#0b0d10", height=max_h,
                                  width=max_w, highlightthickness=0)
        self.frame_box.pack(fill="both", expand=True)
        self.frame_box.pack_propagate(False)
        self.canvas = tk.Canvas(self.frame_box, bg="#0b0d10", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.lbl = tk.Label(parent, text="未开始监视", bg=T.BG_CARD, fg=T.TEXT_MUTED,
                            font=("Consolas", 9), anchor="w", justify="left")
        self.lbl.pack(fill="x")

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if self._th is not None and self._th.is_alive():
            return True
        try:
            from core.lkvm import LkvmReader
        except Exception as e:                     # noqa: BLE001
            self.log(f"[mon] 导入 LKVM 失败: {e!r}")
            return False
        name = self.shm_name or self._name_from_cfg()
        rd = LkvmReader(name, log=lambda m: None)
        if not rd.open():
            self.log(f"[mon] 共享内存打不开: {name}（{getattr(rd, 'error', '')}）")
            self.lbl.config(text=f"共享内存打不开：{name}")
            return False
        self.reader = rd
        self.shm_name = name
        self._stop.clear()
        self._t0 = time.monotonic()
        self.stats.update({"frames": 0, "seq": 0, "fps": 0.0,
                           "tears": 0, "backs": 0})
        self._last_seq = 0
        self._th = threading.Thread(target=self._loop, name="lkvm-mon", daemon=True)
        self._th.start()
        self.lbl.config(text=f"监视中：{name}")
        self.log(f"[mon] 开始监视共享内存 {name}")
        return True

    def stop(self):
        self._stop.set()
        th = self._th
        if th is not None:
            th.join(timeout=1.5)
        self._th = None
        rd = self.reader
        self.reader = None
        if rd is not None:
            try:
                rd.close()
            except Exception:                      # noqa: BLE001
                pass
        self.lbl.config(text="已停止监视")
        self.log("[mon] 停止监视")

    def running(self) -> bool:
        return self._th is not None and self._th.is_alive()

    # ------------------------------------------------------------ 内部
    @staticmethod
    def _name_from_cfg() -> str:
        try:
            import yaml
            with open("config/device.yaml", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            return str((cfg.get("lkvm_shm") or {}).get("name")
                       or "LocalKVM_Frame_v1")
        except Exception:                          # noqa: BLE001
            return "LocalKVM_Frame_v1"

    def _loop(self):
        while not self._stop.is_set():
            try:
                fr, seq, ts = self.reader.read(timeout=0.2)
            except Exception as e:                 # noqa: BLE001
                self.log(f"[mon] 读取异常: {e!r}")
                time.sleep(0.1)
                continue
            if fr is None:
                continue
            h, w = fr.shape[:2]
            with self._lock:
                if seq < self._last_seq:
                    self.stats["backs"] += 1
                self._last_seq = seq
                self.stats["seq"] = seq
                self.stats["frames"] += 1
                self.stats["size"] = (w, h)
                el = max(1e-6, time.monotonic() - self._t0)
                self.stats["fps"] = self.stats["frames"] / el
                if ts:
                    self.stats["age_ms"] = max(0.0, (time.time() - ts) * 1000.0)
                self._pending = (fr, w, h)

    # ------------------------------------------------------------ 刷图（UI 线程调）
    def _blit(self, fr, w, h) -> bool:
        """GDI 优先；不行就 Tk PhotoImage"""
        # 按画布当前实际大小缩放（布局变了也能自适应）
        try:
            cw = max(80, self.canvas.winfo_width())
            ch = max(60, self.canvas.winfo_height())
        except Exception:                          # noqa: BLE001
            cw, ch = self.max_w, self.max_h
        scale = min(cw / max(1, w), ch / max(1, h), 1.0)
        dw, dh = max(1, int(w * scale)), max(1, int(h * scale))
        img = fr
        if scale < 1.0 and _CV:
            img = cv2.resize(fr, (dw, dh), interpolation=cv2.INTER_AREA)
        bgra = None
        if _CV:
            bgra = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        else:                                      # 没有 cv2 时手工补 alpha
            import numpy as np
            bgra = np.dstack([img, np.full(img.shape[:2], 255, img.dtype)])
        # GDI
        try:
            from ui.gdi_surface import GdiSurface
            hwnd = self.canvas.winfo_id()
            if self._surface is None or self._surface.hwnd != hwnd:
                self._surface = GdiSurface(hwnd)
            if self._surface.ok:
                cw = max(1, self.canvas.winfo_width())
                ch = max(1, self.canvas.winfo_height())
                x = max(0, (cw - dw) // 2)
                y = max(0, (ch - dh) // 2)
                if self._surface.blit(bgra, dw, dh, x, y):
                    return True
        except Exception:                          # noqa: BLE001
            self._surface = None
        # Tk 回退
        try:
            rgb = bgra[:, :, [2, 1, 0]].tobytes()
            ppm = b"P6 %d %d 255 " % (dw, dh) + rgb
            self._tk_img = tk.PhotoImage(data=ppm, format="ppm")
            self.canvas.delete("all")
            self.canvas.create_image(dw // 2, dh // 2, image=self._tk_img)
            return True
        except Exception as e:                     # noqa: BLE001
            self.lbl.config(text=f"显示失败: {e!r}")
            return False

    def tick(self):
        """页面定时器里调用（~30Hz）：把线程里最新帧刷到画布"""
        if not self.running():
            return
        with self._lock:
            item = self._pending
            self._pending = None
            st = dict(self.stats)
        if item is not None:
            fr, w, h = item
            if self.overlay_fn is not None:
                try:
                    fr = self.overlay_fn(fr)
                    h, w = fr.shape[:2]
                except Exception:                  # noqa: BLE001
                    pass
            self._blit(fr, w, h)
        self.lbl.config(text=(
            f"共享内存 {self.shm_name}  {st['size'][0]}x{st['size'][1]}  "
            f"{st['fps']:.1f} fps  seq={st['seq']}  "
            f"回退={st['backs']}  帧龄={st['age_ms']:.0f}ms"))