"""指针后端: 把"帧内位移(dx,dy)"换成设备动作

为什么单独一层:
  · 同机用户 -> 系统鼠标 SetCursorPos(绝对)，一步到位、不需要标定
  · 跨机用户(游戏在 A 端) -> kmbox 只能相对移动；本层负责 k(帧像素→设备单位)、
    单步上限、死区、速率上限、累计熔断、焦点/就绪守卫

约定(全项目统一):
  · 输入永远是**帧像素位移**（帧 = 采集卡画面，1080p 时与 A 端屏幕 1:1）
  · k = 设备单位 / 帧像素（1080p 1:1 时 k=1.0）
  · 只有在 `ready_fn()` 为真（面板在场/窗口在前台）时才允许动
"""
import time


class PointerBase:
    name = "base"

    def __init__(self, cfg=None, log=print):
        c = cfg or {}
        self.cfg = c
        self.log = log or (lambda *a: None)
        # k: 设备单位 / 帧像素
        self.k = float(c.get("k", 1.0) or 1.0)
        self.deadzone = float(c.get("deadzone_px", 6.0) or 0.0)
        self.max_step = float(c.get("max_step_px", 60.0) or 0.0)
        self.hz = float(c.get("pointer_hz", 30.0) or 0.0)
        self.ready_fn = c.get("ready_fn")
        self._t_last = 0.0
        self.moves = 0          # 成功发出的移动次数
        self.skipped_ready = 0  # 因为"没就绪"被挡下的次数
        self.skipped_rate = 0   # 因为限速被挡下的次数
        self.px_sent = 0.0      # 累计帧像素位移（熔断用）
        self.fails = 0
        self.last_err = ""

    # ---------- 子类实现 ----------
    def _do_move(self, dx_units: int, dy_units: int) -> bool:
        raise NotImplementedError

    def home(self) -> bool:
        return True

    # ---------- 公共逻辑 ----------
    def ready(self) -> bool:
        fn = self.ready_fn
        if fn is None:
            return True
        try:
            return bool(fn())
        except Exception:                             # noqa: BLE001
            return False

    def move_frame(self, dx: float, dy: float) -> int:
        """帧像素位移 -> 设备动作。返回实际发出的设备位移(帧像素, 取整后)"""
        if not self.ready():
            self.skipped_ready += 1
            return 0
        dist = (dx * dx + dy * dy) ** 0.5
        if dist <= self.deadzone or dist <= 0:
            return 0
        # 单步上限(帧像素)
        if self.max_step > 0 and dist > self.max_step:
            s = self.max_step / dist
            dx, dy = dx * s, dy * s
            dist = self.max_step
        # 速率上限
        now = time.monotonic()
        if self.hz > 0 and (now - self._t_last) < (1.0 / self.hz) - 0.002:
            self.skipped_rate += 1
            return 0
        ux, uy = int(round(dx * self.k)), int(round(dy * self.k))
        if ux == 0 and uy == 0:
            return 0
        ok = False
        try:
            ok = bool(self._do_move(ux, uy))
        except Exception as e:                        # noqa: BLE001
            self.last_err = repr(e)
            ok = False
        if not ok:
            self.fails += 1
            return 0
        self._t_last = now
        self.moves += 1
        self.px_sent += dist
        return int(round(dist))

    def status(self) -> dict:
        return {"backend": self.name, "k": round(self.k, 3),
                "moves": self.moves, "px_sent": round(self.px_sent, 1),
                "skipped_ready": self.skipped_ready,
                "skipped_rate": self.skipped_rate, "fails": self.fails,
                "err": self.last_err}


class NoopPointer(PointerBase):
    """不动物理指针(自检/演练/单元测试): 只记录，不发出"""
    name = "noop"

    def __init__(self, cfg=None, log=print):
        super().__init__(cfg, log)
        self.history = []

    def _do_move(self, dx_units, dy_units) -> bool:
        self.history.append((dx_units, dy_units))
        return True


class SystemPointer(PointerBase):
    """同机部署: 系统鼠标绝对定位(不需要 k 标定，k 只用于把位移换算成像素)"""
    name = "system"

    def __init__(self, cfg=None, log=print):
        super().__init__(cfg, log)
        self._pos = None

    def home(self) -> bool:
        self._pos = (0, 0)
        return True

    def move_frame(self, dx: float, dy: float) -> int:
        # 系统鼠标能读回绝对位置 -> 直接按像素移动，不用累积
        if not self.ready():
            self.skipped_ready += 1
            return 0
        dist = (dx * dx + dy * dy) ** 0.5
        if dist <= self.deadzone:
            return 0
        if self.max_step > 0 and dist > self.max_step:
            s = self.max_step / dist
            dx, dy = dx * s, dy * s
        try:
            import ctypes
            pt = ctypes.wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            ctypes.windll.user32.SetCursorPos(int(pt.x + dx), int(pt.y + dy))
        except Exception as e:                        # noqa: BLE001
            self.last_err = repr(e)
            self.fails += 1
            return 0
        self.moves += 1
        self.px_sent += (dx * dx + dy * dy) ** 0.5
        return int(round((dx * dx + dy * dy) ** 0.5))


class KmBoxPointer(PointerBase):
    """跨机部署: kmbox 相对移动

    · home(): 撞角定原点(每次开局做一次, 约 1.2s；只用于"绝对到位"那一步)
    · move_frame(): 逐帧相对修正（骑目标）
    """
    name = "kmbox"

    def __init__(self, cfg=None, log=print, injector=None):
        super().__init__(cfg, log)
        self.inj = injector
        self.homed = False

    def home(self) -> bool:
        if self.inj is None:
            self.last_err = "没有注入后端"
            return False
        try:
            ok = bool(self.inj.home_cursor())
        except Exception as e:                        # noqa: BLE001
            self.last_err = repr(e)
            ok = False
        self.homed = ok
        return ok

    def _do_move(self, dx_units, dy_units) -> bool:
        if self.inj is None:
            self.last_err = "没有注入后端"
            return False
        return bool(self.inj.move_rel(int(dx_units), int(dy_units)))

    def absolute_frame(self, x, y, fast=True):
        """把光标**直接放到**帧坐标 (x,y) —— 用于需要"绝对落点"的场合

        kmbox 是相对设备, 但 injector 记得上次绝对位置(home_cursor 定过原点),
        所以这里能算出"从已知位置到目标"的相对位移, 一次到位。
        返回 False = 没有绝对能力 -> 退回纯相对跟随。
        """
        inj = getattr(self, "inj", None)
        if inj is None or not hasattr(inj, "abs_move_to"):
            self.last_err = "注入后端不支持绝对定位"
            return False
        try:
            if fast and hasattr(inj, "abs_snap"):
                ok = bool(inj.abs_snap(int(round(x)), int(round(y))))
            else:
                ok = bool(inj.abs_move_to(int(round(x)), int(round(y))))
        except Exception as e:                        # noqa: BLE001
            self.last_err = repr(e)
            return False
        if ok:
            self.pos = (float(x), float(y))
        return ok


def make_pointer(cfg: dict, injector=None, log=print, dry: bool = False):
    """按配置造指针后端

    cfg(取 pointer 段 + 兜底):
        backend: auto | system | kmbox | noop
        k / deadzone_px / max_step_px / pointer_hz / ready_fn
    """
    c = dict(cfg or {})
    backend = str(c.get("backend") or "auto").strip().lower()
    if dry or backend == "noop":
        return NoopPointer(c, log)
    if backend == "auto":
        backend = "kmbox" if injector is not None else "system"
    if backend == "kmbox" and injector is None:
        log("[pointer] 配置要 kmbox 但没有注入后端 -> 退回系统鼠标")
        backend = "system"
    if backend == "system":
        return SystemPointer(c, log)
    return KmBoxPointer(c, log, injector=injector)