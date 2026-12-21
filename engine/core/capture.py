"""采集线程: 持续推流(~50fps) + 单槽最新帧 + 开流瞬态守卫 + 健康统计

- start() 同步完成开流+暖机, 返回 True 时 latest() 已可取帧
- latest() 非阻塞; seq 单调递增, t_seq 供调用方判断新鲜度
- fps_ema / fails 供看门狗
"""
import threading
import time

import os

import cv2
import numpy as np
import yaml

# 设备级互斥: 同一进程里预览/挂机/自检可能先后 start(), 不加锁会同时 open
# 同一个 VideoCapture(0) -> "采集卡打开/暖机失败", 或两线程同读一个句柄
_DEV_LOCK = threading.Lock()

# 进程级共享实例: 采集卡是**独占设备**, 预览和挂机必须读同一条流。
# 以前预览自己 new 一个 CaptureThread, 挂机再 new 一个 -> 第二个 open 失败,
# 表现就是"启动挂机后预览黑屏/时好时坏, 预览按钮形同虚设"。
_SHARED = None
_SHARED_LOCK = threading.Lock()


def shared(cfg_path: str = "config/device.yaml"):
    """进程级共享采集实例 (懒创建)。挂机/预览/自检都从这里取, 别再自己 new。"""
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None or getattr(_SHARED, "dead", False):
            _SHARED = CaptureThread(cfg_path)
        return _SHARED


def shared_status() -> dict:
    """给 UI 用的采集健康状态 (没建实例就返回未启动)"""
    s = _SHARED
    if s is None:
        return {"state": "idle", "detail": "未启动", "age_s": None,
                "fps": 0.0, "backend": None, "consumers": []}
    try:
        return s.status()
    except Exception as e:  # noqa: BLE001
        return {"state": "error", "detail": repr(e), "age_s": None,
                "fps": 0.0, "backend": None, "consumers": []}


def probe_capture(cfg=None):
    """不开线程地探测采集卡 -> (ok: bool, detail: str)

    · KINGSMAN_NO_CAPTURE=1 时直接跳过(不碰设备)
    · 与采集线程同一套: 按 _api_order 逐个后端试, **读到一帧**才算可用
      (MSMF 在本机会"能打开但永远0帧", 只看 isOpened() 会假通过)
    """
    if str(os.environ.get("KINGSMAN_NO_CAPTURE", "")).lower() in (
            "1", "true", "yes", "on"):
        return False, "KINGSMAN_NO_CAPTURE=1: 跳过探测(未碰设备)"
    try:
        t = CaptureThread(cfg)
    except Exception as e:  # noqa: BLE001
        return False, f"探测初始化失败: {e!r}"
    tried = []
    for name, api in t._api_order():
        tried.append(name)
        try:
            cap = t._try_backend(name, api)
        except Exception as e:  # noqa: BLE001
            cap = None
            tried[-1] = f"{name}(异常 {e!r})"
        if cap is not None:
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                pass
            return True, f"{name} 可出帧 ({t._w}x{t._h}@{t._fps})"
    return False, f"没有后端能出帧 (试过: {', '.join(tried)})"


class CaptureThread:
    def __init__(self, cfg_path: str = "config/device.yaml"):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)["capture"]
        self._w, self._h = cfg["size"]
        self._fps = cfg.get("fps", 60)
        # 暖机瞬态守卫: 窗口模式下判标题栏白区稳定; 全屏无标题栏可关
        self._warmup = bool(cfg.get("warmup", True))
        self._warmup_box = cfg.get("warmup_box", [58, 80, 300, 1200])
        self._cap = None
        self._frame = None
        self._seq = 0
        self._t_seq = 0.0
        self._fps_ema = 0.0
        self._fails = 0
        self._lock = threading.Lock()
        # 实例级生命周期锁: 预览和挂机可能**同时** acquire 同一个共享实例,
        # 没有它会两个线程同时 _open() -> 第二个把第一个的句柄 release 掉,
        # 结果谁都开不起来(用户看到的就是"启动挂机 -> 采集重开失败 -> 没画面")。
        self._life_lock = threading.RLock()
        self._running = False
        self._thread = None
        self._last_smp = None       # 冻帧检测: 上次采样
        self._same_n = 0            # 连续完全相同的帧数
        self._static_after_open = False   # 重开设备后画面仍一模一样 -> 判定"本来就是静态画面"
        # 采集后端: auto = MSMF 先试, 出不了帧就退 DSHOW (这台机器 MSMF 已经出不了帧)
        self._backend = str(cfg.get("backend", "auto") or "auto").strip().lower()
        self._good_api = None             # 上次真正出过帧的后端名
        # MSMF 的 CONVERT_RGB=1 把 MJPG→BGR 的转换串行塞进 read()（本机实测 1080p 只有 16~19fps、
        # 单帧 read 60ms+）；CONVERT_RGB=0 时 MSMF 直接交 NV12 原始字节（30fps 满速 33ms），
        # 我们自己 cvtColor（实测 2.6ms，p95 3.7ms）——这是采集端延迟/吞吐的最大杠杆。
        self._raw_decode = bool(cfg.get("raw_decode", True))
        self._raw_mode = None             # "nv12" = 当前后端走原始帧自解码
        self._warm_tries = int(cfg.get("warm_frames", 4) or 4)
        # ---- V381: 打开/重连时间常数 (对齐系统「相机」: 一次协商 + 长期持有) ----
        self._reopen_wait_s = float(cfg.get("reopen_wait_s", 0.8) or 0.0)
        self._open_tries = max(1, int(cfg.get("open_tries", 1) or 1))
        self._open_timeout_ms = int(cfg.get("open_timeout_ms", 3000) or 3000)
        self._read_timeout_ms = int(cfg.get("read_timeout_ms", 800) or 800)
        self._no_frame_reopen_s = float(cfg.get("no_frame_reopen_s", 8.0) or 0.0)
        self._idle_grace_s = float(cfg.get("idle_grace_s", 8.0) or 0.0)
        self._idle_stop_after = 0.0
        self._idle_wd = None
        # ---- 共享消费方 + 健康状态 ----
        self._consumers = set()           # {"farm","preview","probe"}
        self._fps_want = {}               # consumer -> fps|None(=不限速)
        self.state = "idle"               # idle/ok/static/nosignal/open_failed/stuck/dead
        self.detail = "未启动"
        self.dead = False                 # 线程已死/句柄已弃用 -> shared() 会建新实例
        self._dark_n = 0                  # 连续"黑屏"采样数
        self._next_open_try = 0.0         # 无信号时下一次重试时间 (别疯开设备)
        self._reopens = 0                 # 重开次数 (诊断)
        # ---- LKVM v1 共享内存输出（把采集卡画面直接给本机识别程序读） ----
        self._shm = None
        self._shm_on = False
        self._shm_fail = ""
        self._shm_logged = False
        self._shm_cfg = {}
        try:
            self._shm_cfg = dict((yaml.safe_load(open(cfg_path, encoding="utf-8"))
                                  or {}).get("lkvm_shm") or {})
        except Exception:                          # noqa: BLE001
            self._shm_cfg = {}
        # 共享内存输出时给采集一个帧率下限（预览隐藏的 10fps 不能把共享内存一起限速）
        try:
            self._shm_min_fps = float(self._shm_cfg.get("min_capture_fps", 30) or 0)
        except Exception:                          # noqa: BLE001
            self._shm_min_fps = 30.0
        # 静帧自动重开：默认 0 = 关闭。>0 = "画面完全不变超过这么多秒"才重开。
        try:
            self._static_reopen_s = float(
                (yaml.safe_load(open(cfg_path, encoding="utf-8")) or {})
                .get("capture", {}).get("static_reopen_s", 0) or 0)
        except Exception:                          # noqa: BLE001
            self._static_reopen_s = 0.0
        self._boost_prio = True
        self._prof_on = str(os.environ.get("KINGSMAN_CAP_PROF", "")).strip() in (
            "1", "true", "yes")
        self._prof = {"read_ms": 0.0, "pub_ms": 0.0, "gap_ms": 0.0,
                      "target": None, "n": 0}
        self._t_last_frame = 0.0

    def _freeze_reopen_ok(self) -> bool:
        """画面连续不变时, 要不要重开采集设备?

        ⚠ 区分不了"采集卡冻帧"和"画面本来就是静态的"(登录/菜单/加载界面完全不动):
        两者都表现为"帧时间戳在走、内容一模一样"。实测登录界面**零像素噪声** ->
        每 1.5s 就误判一次冻帧并重开设备, 白白制造空档 (闭环点击找不到新帧)。
        策略: 静态画面只重开**一次**; 重开后还是完全一样 -> 认为本来就是静态,
        不再重开 (画面一旦变化会重新武装)。
        """
        if self._static_after_open:
            return False
        self._static_after_open = True
        return True

    def start(self) -> bool:
        with self._life_lock:
            # 已经在跑就不重复开设备 (重复 open 会抢同一个设备 -> 暖机失败)
            th = getattr(self, "_thread", None)
            if th is not None and th.is_alive():
                if self._running:
                    return True
                # 线程还活着但已进入退出流程 (stop 超时留下的): 等它退, 不要当成在跑
                th.join(timeout=1.5)
                if th.is_alive():
                    print("[capture] 旧采集线程仍未退出, 拒绝重复启动")
                    return False
            with _DEV_LOCK:
                return self._start_locked()

    def _start_locked(self) -> bool:
        # ⚠ 这里**必须**走 _open(): 它带 KINGSMAN_NO_CAPTURE 守卫 + 多后端回退 +
        #   "能读到帧才算打开"。以前直接 cv2.VideoCapture(0, CAP_MSMF) 会把自检
        #   变成真抢设备 (实测 start() 返回 True 而设备已经到手)。
        if not self._open():
            return False
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _warn_backend_for_shm(self, backend: str) -> None:
        """DSHOW 在 1080p MJPG 下实测只有 ~9fps，共享内存输出会被一起拖慢"""
        if not (self._shm_cfg or {}).get('enabled'):
            return
        name = str(backend or '').lower()
        _fps = float(getattr(self, "_cap_fps_reported", 0.0) or 0.0)
        # 只有协商回来的帧率偏低才告警：USB3 下 DSHOW 能拿 YUY2 1080p60（实测 60fps），
        # USB2 下 DSHOW 只有 ~9fps。不再无条件吓人。
        if (name in ('dshow', 'vfw') and 0 < _fps < 50
                and not getattr(self, '_backend_warned', False)):
            self._backend_warned = True
            print(f'[shm] ⚠ 当前采集后端 = {name.upper()}（1080p MJPG 实测 ~9fps），'
                  f'共享内存输出 FPS 会被它限制；'
                  f'请把 device.yaml 的 capture.backend 设为 msmf 后重启')

    def _open(self):
        """(重)开设备 — USB 采集卡掉流时自愈用

        ★ V381: UVC 设备 release 之后要 0.8~3s 才能重新枚举, 立刻 open 会失败/超时
        (实测"很慢才连上"就是这个窗口)。这里先等 _reopen_wait_s, 失败按
        0.8/1.6/3.2s 退避, 并打印每次 open 的**实际耗时**便于定位。
        """
        # KINGSMAN_NO_CAPTURE=1: 自动化/自检时绝不抢采集卡
        # (抢设备会把用户正在挂机的会话挤掉 -> 会话异常退出 -> 看护自动重启 -> 发键)
        if str(os.environ.get("KINGSMAN_NO_CAPTURE", "")).lower() in (
                "1", "true", "yes", "on"):
            if not getattr(self, "_nocap_logged", False):
                print("[capture] KINGSMAN_NO_CAPTURE=1: 不打开采集卡")
                self._nocap_logged = True
            return False
        # 采集卡是**独占设备**: 必须先释放旧的才能开新的。
        # 但旧代码释放后 self._cap 仍指着已释放的句柄 -> 开失败时 read() 拿到
        # 野句柄 -> CAP_STALE 持续很久。这里先把 self._cap 置空(采集循环看到
        # None 就走"重开"分支), 失败时也不会碰到已释放的句柄。
        old = self._cap
        self._cap = None
        if old is not None:
            try:
                old.release()
            except Exception:  # noqa: BLE001
                pass
            _w = float(getattr(self, "_reopen_wait_s", 0.8) or 0.0)
            if _w > 0:
                import time as _t0
                _t0.sleep(_w)            # 给驱动/端口时间重新枚举
        _t_all = time.monotonic()
        for _attempt in range(max(1, int(getattr(self, "_open_tries", 2) or 1))):
            for name, api in self._api_order():
                t0 = time.monotonic()
                cap = self._try_backend(name, api)
                _dms = (time.monotonic() - t0) * 1000.0
                if cap is not None:
                    self._cap = cap
                    if name != self._good_api:
                        self._good_api = name
                        self._warn_backend_for_shm(name)
                    print(f"[capture] 采集后端 = {name} "
                          f"({self._w}x{self._h}@{self._fps}) "
                          f"open={_dms:.0f}ms 总计={(time.monotonic() - _t_all) * 1000:.0f}ms")
                    return True
                print(f"[capture] 后端 {name} 不可用 (open={_dms:.0f}ms)")
            if _attempt + 1 < max(1, int(getattr(self, "_open_tries", 2) or 1)):
                import time as _t1
                _t1.sleep(min(3.2, 0.8 * (2 ** _attempt)))
        print("[capture] 重开设备失败 (采集卡被占用/掉线/没有信号?)")
        return False

    # ------------------------------------------------------------ 后端选择
    def _api_order(self):
        """★ V382: **DSHOW 优先**(UVC 打开通常 200~500ms), MSMF 兜底。

        OpenCV 5.0 的 Python 绑定**不支持** VideoCapture(0, api, params)
        (实测 "takes at most 2 arguments"), 所以 V381 的"打开时一次协商"走不通;
        改成"2 参数打开 + 严格属性顺序"(见 _try_backend), 用 DSHOW 这条快路径。
        配置 backend=msmf 或上次 msmf 成功过 -> 仍按配置/记忆优先。
        """
        import cv2 as _cv
        table = [("msmf", _cv.CAP_MSMF), ("dshow", _cv.CAP_DSHOW)]
        _bk = str(getattr(self, "_backend", "auto") or "auto")
        # ★ V383: 默认 **MSMF 优先**。实测这张 USB2 卡: MSMF 能协商到 MJPG 1080p30
        # (历史日志 `采集后端 = msmf` 一直正常), 而 DSHOW 只给 YUY2(USB2 带宽跑不动)。
        if _bk == "dshow":
            return [table[1], table[0]]
        return [table[0], table[1]]

    def _try_backend(self, name, api):
        """★ V382: 2 参数打开 + **严格属性顺序**(FOURCC -> 宽 -> 高 -> FPS) + 校验。

        V381 用的 `VideoCapture(0, api, params)` 在 OpenCV 5.0 的 Python 绑定里不存在
        (`takes at most 2 arguments (3 given)`) -> 所有后端全部抛异常、采集卡打不开。
        这里回到 2 参数, 但仍避免"打开后再换尺寸/编码"的二次协商:
          · 先设 FOURCC(锁定 MJPG), 再设宽高 —— 让驱动在 MJPG 允许的尺寸里选;
          · DSHOW 对顺序敏感, 顺序错了会静静回退到 YUY2(带宽爆掉)。
        分辨率必须 1920x1080(怪物模板全是 1080p 截图), 协商不到就换后端, 绝不降级。
        """
        import cv2 as _cv
        self._raw_mode = None
        cap = None
        try:
            cap = _cv.VideoCapture(0, api)          # 2 参数(5.0 绑定只支持这个)
            if not cap.isOpened():
                try:
                    cap.release()
                except Exception:                   # noqa: BLE001
                    pass
                return None
            _fcc = _cv.VideoWriter_fourcc(*"MJPG")
            # 顺序: 编码 -> 宽 -> 高 -> FPS (DSHOW/msmf 都要这个顺序)
            try:
                cap.set(_cv.CAP_PROP_FOURCC, _fcc)
            except Exception:                       # noqa: BLE001
                pass
            try:
                cap.set(_cv.CAP_PROP_FRAME_WIDTH, int(self._w))
                cap.set(_cv.CAP_PROP_FRAME_HEIGHT, int(self._h))
                cap.set(_cv.CAP_PROP_FPS, float(self._fps))
            except Exception:                       # noqa: BLE001
                pass
            _raw_try = bool(name == "msmf" and getattr(self, "_raw_decode", True))
            if name == "msmf":
                for _k, _v in ((_cv.CAP_PROP_CONVERT_RGB, 0 if _raw_try else 1),
                               (_cv.CAP_PROP_OPEN_TIMEOUT_MSEC,
                                int(getattr(self, "_open_timeout_ms", 3000))),
                               (_cv.CAP_PROP_READ_TIMEOUT_MSEC,
                                int(getattr(self, "_read_timeout_ms", 800)))):
                    try:
                        cap.set(_k, _v)
                    except Exception:               # noqa: BLE001
                        pass
            try:
                self._buffersize_set = 1 if cap.set(_cv.CAP_PROP_BUFFERSIZE, 1) else 0
            except Exception:                       # noqa: BLE001
                self._buffersize_set = 0
            # 校验实际协商结果 (旧代码从不校验 -> 可能落到超带宽格式还不知道)
            try:
                _fcc_i = int(cap.get(_cv.CAP_PROP_FOURCC) or 0)
            except Exception:                       # noqa: BLE001
                _fcc_i = 0
            _fcc_s = ("".join(chr((_fcc_i >> (8 * i)) & 0xFF) for i in range(4))
                      if _fcc_i else "?")
            try:
                _gw = int(cap.get(_cv.CAP_PROP_FRAME_WIDTH) or 0)
                _gh = int(cap.get(_cv.CAP_PROP_FRAME_HEIGHT) or 0)
                _gf = float(cap.get(_cv.CAP_PROP_FPS) or 0.0)
            except Exception:                       # noqa: BLE001
                _gw, _gh, _gf = 0, 0, 0.0
            self._cap_fps_reported = float(_gf or 0.0)
            # ★ V383: 校验只认"尺寸对不对 + 暖机是否真读到帧"。
            #   FOURCC 只记录不否决: MSMF 常把 FOURCC 读回 0/未知, DSHOW 又可能给 YUY2,
            #   硬性要求 "==MJPG" 会把**本来能用的后端**判死 (V382 就是这么全灭的)。
            _ok_size = (_gw == int(self._w) and _gh == int(self._h))
            _enc_warn = ""
            if str(_fcc_s).strip("\x00").upper() not in ("MJPG", "?"):
                _enc_warn = (f" 注意: 实际编码={_fcc_s} (非 MJPG); 若卡顿/掉流,"
                             f" 把 device.yaml 的 backend 设为 msmf")
            print(f"[capture] 协商 {name}: {_fcc_s} {_gw}x{_gh}@{_gf:.0f} "
                  f"{'OK' if _ok_size else '尺寸不符'}"
                  f" (需要 {int(self._w)}x{int(self._h)}, 编码优先 MJPG){_enc_warn}")
            if not _ok_size:
                print(f"[capture] {name} 尺寸不符 -> 换后端 (保持 1080p, 不降分辨率)")
                try:
                    cap.release()
                except Exception:                   # noqa: BLE001
                    pass
                return None
            # 暖机试读: 读到一帧才算可用
            _n = max(1, int(getattr(self, "_warm_tries", 3) or 1))
            t0 = time.monotonic()
            _raw_pending = _raw_try
            for _ in range(_n):
                try:
                    ok, fr = cap.read()
                except Exception:                   # noqa: BLE001
                    ok, fr = False, None
                if ok and fr is not None:
                    if _raw_pending:
                        _raw_kind = self._raw_kind(fr)
                        if _raw_kind:
                            self._raw_mode = _raw_kind
                            print(f"[capture] 原始帧直取 {name}: CONVERT_RGB=0 "
                                  f"{_raw_kind.upper()}->BGR 自解码 (绕开驱动内串行转换)")
                            return cap
                        # 驱动没给 NV12 -> 切回驱动内转换，下一帧重新验证是 BGR
                        _raw_pending = False
                        try:
                            cap.set(_cv.CAP_PROP_CONVERT_RGB, 1)
                        except Exception:           # noqa: BLE001
                            pass
                        continue
                    if name != "msmf" or self._is_bgr_frame(fr):
                        return cap
                if time.monotonic() - t0 > 3.0:
                    break
            try:
                cap.release()
            except Exception:                       # noqa: BLE001
                pass
            return None
        except Exception as e:                      # noqa: BLE001
            print(f"[capture] 后端 {name} 打开异常: {e!r}")
            try:
                if cap is not None:
                    cap.release()
            except Exception:                       # noqa: BLE001
                pass
            return None

    def _is_bgr_frame(self, frame) -> bool:
        try:
            return (frame is not None and getattr(frame, "ndim", 0) == 3
                    and int(frame.shape[0]) == int(self._h)
                    and int(frame.shape[1]) == int(self._w)
                    and int(frame.shape[2]) in (3, 4))
        except Exception:                           # noqa: BLE001
            return False

    def _raw_kind(self, frame):
        """MSMF CONVERT_RGB=0 原始帧格式：1920*1080*3/2=NV12；*2=YUY2。不符合返回 None。"""
        try:
            if frame is None:
                return None
            arr = np.ascontiguousarray(frame)
            px = int(self._w) * int(self._h)
            if arr.dtype != np.uint8:
                return None
            if arr.size == px * 3 // 2:
                return "nv12"
            if arr.size == px * 2:
                return "yuy2"
            return None
        except Exception:                           # noqa: BLE001
            return None

    def _raw_nv12_to_bgr(self, frame):
        """MSMF CONVERT_RGB=0 原始帧（NV12 或 YUY2）-> BGR；格式/形状不符返回 None。"""
        try:
            kind = self._raw_kind(frame)
            if not kind:
                return None
            arr = np.ascontiguousarray(frame)
            if kind == "nv12":
                yuv = arr.reshape(int(self._h) * 3 // 2, int(self._w))
                out = cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_NV12)
            else:
                yuv = arr.reshape(int(self._h), int(self._w), 2)
                out = cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_YUY2)
            return out if self._is_bgr_frame(out) else None
        except Exception:                           # noqa: BLE001
            return None

    def _loop(self) -> None:
        self._boost_thread()
        last = time.monotonic()
        _fails0 = 0
        while self._running:
            if self._cap is None:            # 设备没打开 (开局失败/重开进行中)
                if not self._open():
                    # ★ V381: 0.3s 死循环改成 1s 起步, 别对着 UVC 反复开
                    time.sleep(1.0)
                    continue
            _t_read0 = time.monotonic()
            _c0 = time.thread_time()
            try:
                ret, frame = self._cap.read()
            except Exception as e:  # noqa: BLE001 — 采集线程绝不能因为一次 read 挂掉
                print(f"[capture] read 异常: {e!r} -> 重开设备")
                self._cap = None
                time.sleep(0.2)
                continue
            try:
                from core.perfprobe import perf as _perf
                _perf.add("capture", time.thread_time() - _c0)
            except Exception:  # noqa: BLE001
                pass
            now = time.monotonic()
            if not ret:
                self._fails += 1
                # ★ V381: 只有"真的 N 秒一帧都没有"才重开 (读超时 800ms 已生效)。
                # 旧逻辑是"连续 20 次失败且停 1s" -> 20 x 1.5s ≈ 31s 才动作,
                # 而反复 close+open 本身才是断连主因, 所以门槛改成时间 + 间隔限流。
                _nfr = float(getattr(self, "_no_frame_reopen_s", 8.0) or 0.0)
                if (now - self._t_seq > _nfr
                        and now >= float(getattr(self, "_next_open_try", 0.0) or 0.0)):
                    self._next_open_try = now + max(8.0, _nfr)
                    self._reopens += 1
                    print(f"[capture] 已 {now - self._t_seq:.1f}s 无帧 "
                          f"(读失败 {self._fails} 次) -> 重启设备 (第 {self._reopens} 次)")
                    if self._open():
                        print("[capture] 设备已重开, 继续推流")
                        last = time.monotonic()
                time.sleep(0.05)
                continue
            if self._raw_mode:
                _dec = self._raw_nv12_to_bgr(frame)
                if _dec is None:
                    if not getattr(self, "_raw_fail_logged", False):
                        self._raw_fail_logged = True
                        print("[capture] NV12 解码失败 -> 回退驱动内转换")
                    self._raw_mode = None
                    try:
                        cap_now = self._cap
                        if cap_now is not None:
                            cap_now.set(cv2.CAP_PROP_CONVERT_RGB, 1)
                    except Exception:               # noqa: BLE001
                        pass
                    continue
                frame = _dec
                now = time.monotonic()
            # 目标帧率限速 (多个消费方时取最宽松的那个)
            _tgt = self._effective_fps()
            if _tgt:
                # ⚠ 必须扣掉 read 的耗时: 以前只看 now(读完之后) -> 每帧多睡一整个周期,
                #   目标 10fps 实际只有 ~5.7fps -> 门禁 min_fps=10 永远过不了 -> 原地不动。
                _spend = time.monotonic() - _t_read0
                _want = 1.0 / _tgt - _spend
                if _want > 0.002:
                    time.sleep(min(_want, 0.2))
            inst = 1.0 / max(now - last, 1e-4)
            last = now
            self._fps_ema = inst if self._fps_ema == 0.0 else 0.9 * self._fps_ema + 0.1 * inst
            # 内容冻结 / 无信号检测: read() 成功但画面一模一样
            #   ① 纯黑(亮度<12 且零方差) = **HDMI 没信号**, 不是"采集卡冻帧" —
            #     这时候疯重开设备只会让设备反复枚举, 预览/挂机一起废掉。
            #     处理: 标记 nosignal, 每 5 秒才重试一次 open。
            #   ② 非黑但不动 = 可能本来静止(登录/菜单), 维持旧策略(只重开一次)。
            try:
                # ⚠ 用 1/256 采样算亮度/方差: 直接对 1080p 全帧 mean/std 每帧要 ~20ms,
                #   等于白送 20% CPU(实测把 10fps 限速打成 8.4fps)
                _small = frame[::16, ::16]
                _mean = float(_small.mean())
                _std = float(_small.std())
                if _mean < 12.0 and _std < 3.0:
                    self._dark_n += 1
                else:
                    self._dark_n = 0
                if self._dark_n >= 20:
                    if self.state != "nosignal":
                        print("[capture] 采集到纯黑画面 -> 判定**无 HDMI 信号**"
                              " (游戏机没输出/线/分辨率不支持); 保持持有设备只等画面")
                        self._set_state("nosignal", "无 HDMI 信号(黑屏)")
                    # ★ V381: 黑屏**不再 close+open**。游戏切图/加载黑屏 1~2s 很正常,
                    #   旧逻辑每 5s 重开一次 = 反复枚举 UVC (1~3s/次) + 诱发端口复位,
                    #   越重开越连不上。现在只在"8s 无新帧"时重启, 间隔 >= 15s。
                    _nfr = float(getattr(self, "_no_frame_reopen_s", 8.0) or 0.0)
                    if (now - self._t_seq > _nfr
                            and now >= float(getattr(self, "_next_open_try", 0.0) or 0.0)):
                        self._next_open_try = now + 15.0
                        self._reopens += 1
                        print(f"[capture] 黑屏已 {now - self._t_seq:.1f}s -> 重启设备一次"
                              f" (第 {self._reopens} 次)")
                        if self._open():
                            print("[capture] 设备已重开, 继续推流")
                            self._dark_n = 0
                            last = time.monotonic()
                    time.sleep(0.1)
                    continue
                _smp = _small
                if (self._last_smp is not None
                        and _smp.shape == self._last_smp.shape
                        and np.array_equal(_smp, self._last_smp)):
                    self._same_n += 1
                else:
                    self._same_n = 0
                    self._static_after_open = False   # 画面动了 -> 重新武装冻帧重开
                    if self.state != "ok":
                        self._set_state("ok", "采集正常")
                self._last_smp = _smp
                _srs = float(getattr(self, "_static_reopen_s", 0.0) or 0.0)
                _need = int(max(1, _srs * 30)) if _srs > 0 else 10 ** 9
                if self._same_n >= _need:
                    self._same_n = 0
                    if self._freeze_reopen_ok():
                        print(f"[capture] 画面已连续 {_need} 帧不变"
                              f"(>={_srs:.0f}s) -> 重开采集设备…")
                        self._reopens += 1
                        if self._open():
                            print("[capture] 设备已重开, 继续推流")
                        continue
                    if self.state != "static":
                        self._set_state("static", "画面静止(登录/菜单/加载)")
            except Exception:  # noqa: BLE001
                pass
            with self._lock:
                self._frame = frame
                self._seq += 1
                self._t_seq = now
            _tp0 = time.monotonic()
            self._shm_publish(frame)          # 共享内存输出（失败不影响采集）
            _pub_ms = (time.monotonic() - _tp0) * 1000.0
            _p = self._prof
            _p["n"] += 1
            _r_ms = (now - _t_read0) * 1000.0
            _g_ms = (now - self._t_last_frame) * 1000.0 if self._t_last_frame else 0.0
            self._t_last_frame = now
            _k = 0.2
            _p["read_ms"] = _r_ms if not _p["read_ms"] else _p["read_ms"] * (1 - _k) + _r_ms * _k
            _p["pub_ms"] = _pub_ms if not _p["pub_ms"] else _p["pub_ms"] * (1 - _k) + _pub_ms * _k
            _p["gap_ms"] = _g_ms if not _p["gap_ms"] else _p["gap_ms"] * (1 - _k) + _g_ms * _k
            if self._prof_on and _p["n"] % 30 == 0:
                print(f"[cap-prof] read={_p['read_ms']:.1f}ms "
                      f"pub={_p['pub_ms']:.1f}ms gap={_p['gap_ms']:.1f}ms "
                      f"fps={self._fps_ema:.1f}")

    # ------------------------------------------------------------ LKVM 共享内存
    def _shm_ensure(self, frame) -> bool:
        """首次成功帧时创建共享内存；失败只提示一次，之后不再尝试"""
        if self._shm_on:
            return True
        if not self._shm_cfg or not self._shm_cfg.get("enabled", False):
            return False
        if self._shm is None:
            try:
                from core.lkvm import LkvmWriter
                name = str(self._shm_cfg.get("name") or "LocalKVM_Frame_v1")
                self._shm = LkvmWriter(
                    name, ts_mode=str(self._shm_cfg.get("ts") or "perf"),
                    log=lambda m: print(m))
            except Exception as e:                 # noqa: BLE001
                self._shm_fail = f"初始化失败: {e!r}"
                self._shm_cfg["enabled"] = False
                print(f"[shm] {self._shm_fail} -> 关闭共享内存输出")
                return False
        h, w = frame.shape[:2]
        force = bool(self._shm_cfg.get("force"))
        if not self._shm.open(w, h, force=force):
            # 段已存在但写入端是"残留/僵死"的 -> 自动接管（不必人工开 force）
            if not force and self._shm_stale():
                if self._shm.open(w, h, force=True):
                    print(f"[shm] 检测到残留写入端（{self._shm.name}），已接管")
                    self._shm_on = True
                    return True
            self._shm_fail = self._shm.error
            self._shm_cfg["enabled"] = False   # 只尝试一次，避免每帧刷日志
            print(f"[shm] 共享内存输出未开启: {self._shm_fail}")
            return False
        self._shm_on = True
        return True

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        """写入端 pid 是否还活着（PROCESS_QUERY_LIMITED_INFORMATION）"""
        try:
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            k32.CloseHandle(ctypes.c_void_p(h))
            return True
        except Exception:                          # noqa: BLE001
            return False

    def _shm_stale(self) -> bool:
        """已有同名段：写入端 pid 死了 / pid=0 / 帧停更 > 3s -> 认为可接管"""
        try:
            name = str(self._shm_cfg.get("name") or "LocalKVM_Frame_v1")
            from core.lkvm import LkvmReader
            r = LkvmReader(name)
            if not r.open():
                return False                       # 打不开就不是"残留"，别强占
            info = dict(r.info or {})
            r.close()
            pid = int(info.get("writer_pid") or 0)
            age = float(info.get("age_ms") or -1.0)
            if pid <= 0:
                return True
            if not self._pid_alive(pid):
                return True
            if age > 3000.0:
                return True                        # 进程活着但不写了（僵死）
            return False
        except Exception:                          # noqa: BLE001
            return False

    def _shm_publish(self, frame) -> None:
        """每帧调用：写入失败不影响采集（只关掉开关并提示一次）"""
        try:
            if not self._shm_on and not self._shm_ensure(frame):
                return
            if not self._shm_logged and self._shm is not None:
                self._shm_logged = True
                h, w = frame.shape[:2]
                print(f"[shm] 已开启 LKVM v1 共享内存输出: "
                      f"{self._shm.name} ({w}x{h} "
                      f"{'BGR' if frame.ndim == 3 and frame.shape[2] == 3 else 'BGRA'})")
            self._shm.publish(frame)
        except Exception as e:                     # noqa: BLE001
            self._shm_fail = f"发布失败: {e!r}"
            self._shm_on = False
            self._shm_cfg["enabled"] = False
            print(f"[shm] {self._shm_fail} -> 关闭共享内存输出")

    def _shm_close(self) -> None:
        try:
            if self._shm is not None:
                self._shm.close()
        except Exception:                          # noqa: BLE001
            pass
        self._shm = None
        self._shm_on = False

    # ------------------------------------------------------------ 共享 / 状态
    def acquire(self, consumer: str = "default") -> bool:
        """登记一个消费方 (挂机/预览) 并确保采集已启动。失败返回 False。

        注意: 预览和挂机会**同时**调它 —— 整个流程必须串行(见 _life_lock)。
        """
        try:
            self._consumers.add(str(consumer))
        except Exception:                             # noqa: BLE001
            pass
        with self._life_lock:
            th = getattr(self, "_thread", None)
            if self._running and th is not None and th.is_alive():
                return True
            ok = self.start()
        if not ok:
            self._set_state("open_failed",
                            "采集卡打不开/无信号 (点「采集体检」看详情)")
        return ok

    def release(self, consumer: str = "default") -> None:
        """注销消费方; 没人用了才真正停设备 (预览关掉不该把挂机的流掐了)"""
        try:
            self._consumers.discard(str(consumer))
        except Exception:                             # noqa: BLE001
            pass
        try:
            self._fps_want.pop(str(consumer), None)
        except Exception:                             # noqa: BLE001
            pass
        if not self._consumers:
            # ★ V381: 交接宽限 (系统「相机」是长期持有设备的)。
            #   预览 release("preview") -> 挂机 acquire("farm") 之间如果立刻 stop,
            #   设备会被关掉, 再开要走 1~3s 的 UVC 重枚举 -> "启动挂机那一下很慢/失败"。
            #   这里给 idle_grace_s 秒窗口, 期间有人 acquire 就继续跑。
            self._idle_stop_after = time.monotonic() + float(
                getattr(self, "_idle_grace_s", 8.0) or 0.0)
            self._spawn_idle_watchdog()

    def _set_state(self, state: str, detail: str = "") -> None:
        if state != self.state:
            self.state = state
        if detail:
            self.detail = detail

    def status(self) -> dict:
        """给 UI 的健康快照 (state: ok/static/nosignal/open_failed/stuck/dead)"""
        now = time.monotonic()
        age = (now - self._t_seq) if self._t_seq else None
        if self.dead:
            st = "dead"
        elif not self._running and self.state in ("ok", "static", "nosignal",
                                                  "lost"):
            # 没在跑就不该继续报"正常"; 但 open_failed/stuck 要如实报出来
            st = "idle"
        else:
            st = self.state
        if st in ("ok", "static", "nosignal") and age is not None and age > 3.0:
            st = "lost"
        return {"state": st, "detail": self.detail,
                "age_s": None if age is None else round(age, 2),
                "fps": round(self._fps_ema, 1), "backend": self._good_api,
                "seq": self._seq, "reopens": self._reopens,
                "consumers": sorted(self._consumers),
                "shm": (self._shm.describe() if self._shm is not None
                        else ("关闭" if not self._shm_cfg.get("enabled")
                              else (self._shm_fail or "未开启"))),
                "shm_frames": (self._shm.published
                               if self._shm is not None else 0),
                "prof": dict(getattr(self, "_prof", {})),
                # ---- 采集契约（零拷贝 / 限速 / 帧龄）----
                "age_ms": round(self.age_ms(), 1),
                "fps_want": dict(getattr(self, "_fps_want", {}) or {}),
                "eff_fps": self._effective_fps(),
                "shm_on": bool(getattr(self, "_shm_on", False)),
                "backend_fps": round(float(getattr(self, "_cap_fps_reported", 0.0) or 0.0), 1),
                "buffersize": getattr(self, "_buffersize_set", 0),
                "raw_mode": getattr(self, "_raw_mode", None)}

    def set_fps(self, fps: float, consumer: str = "default") -> None:
        """运行期改目标帧率 (None/0 = 不限速)。

        多个消费方时取**最宽松**的那个: 只要挂机要满速, 预览就不能把它压低;
        只有所有消费方都要求降频 (例如预览页不可见) 才真降。
        """
        try:
            key = str(consumer)
            self._fps_want[key] = (None if not fps or fps <= 0 else float(fps))
        except Exception:                             # noqa: BLE001
            return

    def _effective_fps(self):
        vals = list(self._fps_want.values())
        if not vals or any(v is None for v in vals):
            return None
        base = max(vals)
        # 共享内存输出开启时，采集不能被 UI 预览的降频（10fps）拖住
        if self._shm_cfg.get("enabled") and self._shm_min_fps > 0:
            return max(base, self._shm_min_fps)
        return base

    def latest(self):
        """-> (frame|None, seq, t_seq)  非阻塞

        零拷贝契约：返回的是采集线程内部同一份 ndarray 的**引用**（不复制）。
        调用方只读；需要改写或长期持有请用 latest_copy()。
        """
        with self._lock:
            return self._frame, self._seq, self._t_seq

    def latest_copy(self):
        """显式拷贝版（要长时间持有 / 要改帧时用）"""
        with self._lock:
            f, seq, t = self._frame, self._seq, self._t_seq
        return (None if f is None else f.copy()), seq, t

    def age_ms(self) -> float:
        """最新帧的年龄（毫秒）：越大说明消费方越落后"""
        with self._lock:
            t = self._t_seq
        if not t:
            return 999999.0
        return max(0.0, (time.monotonic() - t) * 1000.0)

    def wait_new(self, last_seq: int, timeout_ms: float = 50.0):
        """等到比 last_seq 更新的帧；超时返回当前帧

        -> (frame|None, seq, t_seq)
        视觉主循环用它：既不重复推理同一帧，也不空转烧 CPU。
        """
        t_end = time.monotonic() + max(0.0, float(timeout_ms)) / 1000.0
        while True:
            with self._lock:
                f, seq, t = self._frame, self._seq, self._t_seq
            if seq != last_seq or time.monotonic() >= t_end:
                return f, seq, t
            time.sleep(0.002)

    def _boost_thread(self) -> None:
        """采集线程提优先级：识别线程吃满 CPU 时避免采集被饿死"""
        if not getattr(self, "_boost_prio", True):
            return
        try:
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            THREAD_PRIORITY_ABOVE_NORMAL = 1
            k32.SetThreadPriority(k32.GetCurrentThread(),
                                  THREAD_PRIORITY_ABOVE_NORMAL)
        except Exception:                          # noqa: BLE001
            pass

    @property
    def fps_ema(self) -> float:
        return self._fps_ema

    @property
    def fails(self) -> int:
        return self._fails

    def _spawn_idle_watchdog(self) -> None:
        """交接宽限看门狗: 宽限期内没人 acquire 才真正停设备。"""
        if getattr(self, "_idle_wd", None) is not None:
            return

        def _watch():
            try:
                while self._running:
                    time.sleep(0.5)
                    _until = float(getattr(self, "_idle_stop_after", 0.0) or 0.0)
                    if not _until:
                        return
                    if self._consumers:
                        self._idle_stop_after = 0.0
                        return
                    if time.monotonic() >= _until:
                        self._idle_stop_after = 0.0
                        print("[capture] 交接宽限到期, 无人使用 -> 关设备")
                        self.stop()
                        return
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._idle_wd = None

        try:
            th = threading.Thread(target=_watch, daemon=True, name="cap-idle-grace")
            self._idle_wd = th
            th.start()
        except Exception as e:  # noqa: BLE001
            print(f"[capture] 交接看门狗启动失败: {e!r}")

    def _spawn_release_watchdog(self, th):
        """线程卡住没退 -> 后台等它退出再 release 句柄, 同时把实例标记 dead。

        为什么标记 dead: 采集卡是独占设备, 卡住的线程会把句柄占住最长 ~10s;
        这段时间**必须**让 shared() 建新实例去接管, 而不是让 UI 一直等旧实例
        (以前看门狗 join(120s) —— 用户看到的"有时能预览有时不能"就是这个窗口:
         关预览/停挂机后设备被占 2 分钟, 谁再开都失败)。
        """

        def _watch():
            try:
                th.join(timeout=10)
            except Exception:  # noqa: BLE001
                pass
            with _DEV_LOCK:
                cap = self._cap
                self._cap = None
            if cap is not None:
                try:
                    cap.release()
                    print("[capture] 看门狗已释放采集卡句柄")
                except Exception:  # noqa: BLE001
                    pass
            if th.is_alive():
                # 还卡着: 放弃这个实例, 让下一次 acquire/shared() 建新的
                self.dead = True
                self._set_state("dead", "采集线程卡死, 已放弃旧句柄")
                print("[capture] 采集线程 10s 仍未退出 -> 实例作废, 下次将新建")
            else:
                self._shm_close()
        self._set_state("idle", "已停止")

        try:
            threading.Thread(target=_watch, daemon=True,
                             name="cap-release-watch").start()
        except Exception as e:  # noqa: BLE001
            print(f"[capture] 看门狗启动失败: {e!r}")

    def stop(self) -> None:
        with self._life_lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        self._running = False
        th = self._thread
        self._thread = None
        if th is not None:
            th.join(timeout=1.5)
            if th.is_alive():
                # 线程还卡在 read(): 立刻 release 会让它抛 cv2 异常, 但也**不能**
                # 一直占设备 (用户等的就是"预览按钮能不能用")。折中: 标记 stuck,
                # 交给看门狗 10 秒内收尾; 期间 shared() 会另建实例接管设备。
                print("[capture] 采集线程 1.5s 未退出 — 起看门狗(≤10s)等它退出后释放句柄")
                self._set_state("stuck", "采集线程未退出")
                self._spawn_release_watchdog(th)
                return
        with _DEV_LOCK:
            if self._cap is not None:
                try:
                    self._cap.release()
                except Exception:  # noqa: BLE001
                    pass
                self._cap = None
        self._set_state("idle", "已停止")
