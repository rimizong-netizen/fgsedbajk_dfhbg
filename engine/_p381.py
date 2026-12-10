# -*- coding: utf-8 -*-
"""V381: 采集卡打开慢/频繁断连 —— 照系统「相机」的做法改（保持 MJPG 1920x1080@30）

1) 打开时一次性带参数协商 (FOURCC/W/H/FPS/convert_rgb/OPEN&READ 超时)，
   打开后**不再 set 格式** -> 消除 MSMF 二次协商(1~3s)与"超时参数无效"
2) 后端顺序: MSMF 优先(与「相机」同一条路, 带参数), DSHOW 兜底(顺序敏感单独设)
3) _open: release 后等 0.8s 再开(给 UVC 重新枚举), 失败 0.8/1.6/3.2s 退避,
   并打印每次 open 的实际耗时
4) 黑屏**不再每 5s 重开**: 保持持有设备只等画面; 只有"真的 8s 一帧都没有"才重启,
   重启间隔 >=15s (黑屏) / >=8s (读失败) -> 不再出现"开-关-开"风暴
5) 读失败重开门槛: 20 次且停 1s -> 改成"8s 无帧"(读超时 800ms 现在真的生效)
6) 显式 CAP_PROP_CONVERT_RGB=1
7) 交接宽限: 最后一个消费方 release 后 8s 内不关设备(预览->挂机交接不再 close+open)
"""
import io
import os
import py_compile

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "core", "capture.py")
s = io.open(P, encoding="utf-8").read()
applied, missed = [], []


def rep(name, old, new):
    global s
    if old in s:
        s = s.replace(old, new, 1)
        applied.append(name)
    else:
        missed.append(name)


# ---------------- 新增参数初始化 ----------------
rep("init: V381 采集参数",
    '        self._warm_tries = int(cfg.get("warm_frames", 4) or 4)',
    '''        self._warm_tries = int(cfg.get("warm_frames", 4) or 4)
        # ---- V381: 打开/重连时间常数 (对齐系统「相机」: 一次协商 + 长期持有) ----
        self._reopen_wait_s = float(cfg.get("reopen_wait_s", 0.8) or 0.0)
        self._open_tries = max(1, int(cfg.get("open_tries", 2) or 1))
        self._open_timeout_ms = int(cfg.get("open_timeout_ms", 3000) or 3000)
        self._read_timeout_ms = int(cfg.get("read_timeout_ms", 800) or 800)
        self._no_frame_reopen_s = float(cfg.get("no_frame_reopen_s", 8.0) or 0.0)
        self._idle_grace_s = float(cfg.get("idle_grace_s", 8.0) or 0.0)
        self._idle_stop_after = 0.0''')

# ---------------- _open 重写 ----------------
OLD_OPEN = '''    def _open(self):
        """(重)开设备 — USB 采集卡掉流时自愈用"""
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
        try:
            if old is not None:
                old.release()
        except Exception:  # noqa: BLE001
            pass
        for name, api in self._api_order():
            cap = self._try_backend(name, api)
            if cap is None:
                import time as _t2
                _t2.sleep(0.35)          # 换后端前给驱动一点释放时间
            if cap is not None:
                self._cap = cap
                if name != self._good_api:
                    self._good_api = name
                    self._warn_backend_for_shm(name)
                    print(f"[capture] 采集后端 = {name} "
                          f"({self._w}x{self._h}@{self._fps})")
                return True
        print("[capture] 重开设备失败 (采集卡被占用/掉线/没有信号?)")
        return False
'''

NEW_OPEN = '''    def _open(self):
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
'''
rep("_open 重写: 退避 + 计时", OLD_OPEN, NEW_OPEN)

# ---------------- _api_order / _try_backend 重写 ----------------
OLD_TAIL_START = '''    # ------------------------------------------------------------ 后端选择
    def _api_order(self):'''
i0 = s.find(OLD_TAIL_START)
i1 = s.find("    def _loop(self) -> None:")
assert i0 > 0 and i1 > i0, "splice anchors miss"
NEW_BACKEND = '''    # ------------------------------------------------------------ 后端选择
    def _api_order(self):
        """★ V381: MSMF 优先(与系统「相机」同一条路, 但**带打开参数**), DSHOW 兜底。

        旧顺序 good_api -> 配置 -> msmf -> dshow, 且打开之后才 set 格式:
        MSMF 会二次协商(实测 1~3s)、`OPEN/READ_TIMEOUT_MSEC` 又设晚了(等于无效),
        于是"打开慢 + 无帧时 read 卡 10s"。
        """
        import cv2 as _cv
        table = [("msmf", _cv.CAP_MSMF), ("dshow", _cv.CAP_DSHOW)]
        if str(getattr(self, "_backend", "auto")) == "dshow":
            return [table[1], table[0]]
        if str(getattr(self, "_good_api", "") or "") == "dshow":
            return [table[1], table[0]]
        return [table[0], table[1]]

    def _try_backend(self, name, api):
        """★ V381: **打开时一次性带参数协商**, 打开后不再 set 格式。

        系统「相机」快且稳, 因为它在打开时就选定 native media type; 我们是打开后
        再 `set(FOURCC/宽/高/FPS)`, MSMF 必须停流重协商 -> 慢、偶发失败。
        分辨率必须保持 1920x1080 (怪物模板全是 1080p 截图), 协商不到就换后端,
        **绝不降分辨率**。
        """
        import cv2 as _cv
        cap = None
        params = {
            _cv.CAP_PROP_FOURCC: _cv.VideoWriter_fourcc(*"MJPG"),
            _cv.CAP_PROP_FRAME_WIDTH: int(self._w),
            _cv.CAP_PROP_FRAME_HEIGHT: int(self._h),
            _cv.CAP_PROP_FPS: float(self._fps),
            _cv.CAP_PROP_CONVERT_RGB: 1,
            _cv.CAP_PROP_OPEN_TIMEOUT_MSEC: int(getattr(self, "_open_timeout_ms", 3000)),
            _cv.CAP_PROP_READ_TIMEOUT_MSEC: int(getattr(self, "_read_timeout_ms", 800)),
        }
        try:
            try:
                cap = _cv.VideoCapture(0, api, params)   # 打开即协商 (OpenCV >= 4.5)
            except TypeError:                            # 老后端不支持 params 重载
                cap = _cv.VideoCapture(0, api)
                for _k, _v in params.items():
                    try:
                        cap.set(_k, _v)
                    except Exception:                    # noqa: BLE001
                        pass
            if not cap.isOpened():
                try:
                    cap.release()
                except Exception:                        # noqa: BLE001
                    pass
                return None
            if name == "dshow":
                # DSHOW 顺序敏感: FOURCC 必须在尺寸之前
                for _k, _v in ((_cv.CAP_PROP_FOURCC, params[_cv.CAP_PROP_FOURCC]),
                               (_cv.CAP_PROP_FRAME_WIDTH, int(self._w)),
                               (_cv.CAP_PROP_FRAME_HEIGHT, int(self._h)),
                               (_cv.CAP_PROP_FPS, float(self._fps))):
                    try:
                        cap.set(_k, _v)
                    except Exception:                    # noqa: BLE001
                        pass
            # 校验实际协商结果 (旧代码从不校验 -> 可能落到超带宽格式还不知道)
            try:
                _fcc_i = int(cap.get(_cv.CAP_PROP_FOURCC) or 0)
            except Exception:                            # noqa: BLE001
                _fcc_i = 0
            _fcc = "".join(chr((_fcc_i >> (8 * i)) & 0xFF) for i in range(4)) if _fcc_i else "?"
            try:
                _gw = int(cap.get(_cv.CAP_PROP_FRAME_WIDTH) or 0)
                _gh = int(cap.get(_cv.CAP_PROP_FRAME_HEIGHT) or 0)
                _gf = float(cap.get(_cv.CAP_PROP_FPS) or 0.0)
            except Exception:                            # noqa: BLE001
                _gw, _gh, _gf = 0, 0, 0.0
            _ok_fmt = (str(_fcc).strip("\\x00").upper() == "MJPG"
                       and _gw == int(self._w) and _gh == int(self._h))
            _tag = "OK" if _ok_fmt else "不符"
            print(f"[capture] 协商 {name}: {_fcc} {_gw}x{_gh}@{_gf:.0f} {_tag}"
                  f" (需要 MJPG {int(self._w)}x{int(self._h)})")
            if not _ok_fmt:
                print(f"[capture] {name} 协商不符 -> 换后端 (保持 1080p, 不降分辨率)")
                try:
                    cap.release()
                except Exception:                        # noqa: BLE001
                    pass
                return None
            # 暖机试读: 读到一帧才算可用 (读超时 800ms 现在真的生效)
            _n = max(1, int(getattr(self, "_warm_tries", 3) or 1))
            t0 = time.monotonic()
            for _ in range(_n):
                try:
                    ok, fr = cap.read()
                except Exception:                        # noqa: BLE001
                    ok, fr = False, None
                if ok and fr is not None:
                    return cap
                if time.monotonic() - t0 > 3.0:
                    break
            try:
                cap.release()
            except Exception:                            # noqa: BLE001
                pass
            return None
        except Exception as e:                           # noqa: BLE001
            print(f"[capture] 后端 {name} 打开异常: {e!r}")
            try:
                if cap is not None:
                    cap.release()
            except Exception:                            # noqa: BLE001
                pass
            return None

'''
s = s[:i0] + NEW_BACKEND + s[i1:]
applied.append("_api_order/_try_backend 重写: 打开时一次协商 + 校验 + 不降分辨率")

# ---------------- _loop: 未打开时的退避 ----------------
rep("loop: 未打开时 1s 退避",
    '''            if self._cap is None:            # 设备没打开 (开局失败/重开进行中)
                if not self._open():
                    time.sleep(0.3)
                    continue''',
    '''            if self._cap is None:            # 设备没打开 (开局失败/重开进行中)
                if not self._open():
                    # ★ V381: 0.3s 死循环改成 1s 起步, 别对着 UVC 反复开
                    time.sleep(1.0)
                    continue''')

# ---------------- _loop: 读失败重开门槛 ----------------
rep("loop: 读失败 -> 8s 无帧才重开",
    '''            if not ret:
                self._fails += 1
                # 掉流自愈: 连续读失败 -> 重开设备 (USB 采集卡常见, 否则画面永远停住,
                # 门禁判 CAP_STALE 一直暂停注入 -> 挂机卡死不动)
                if self._fails - _fails0 >= 20 and now - self._t_seq > 1.0:
                    _fails0 = self._fails
                    print(f"[capture] 连续读失败 {self._fails} 次 / "
                          f"画面已停 {now - self._t_seq:.1f}s -> 重开采集设备…")
                    if self._open():
                        print("[capture] 设备已重开, 继续推流")
                        last = time.monotonic()
                time.sleep(0.05)
                continue''',
    '''            if not ret:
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
                continue''')

# ---------------- _loop: 黑屏不再每 5s 重开 ----------------
rep("loop: 黑屏保持持有设备",
    '''                if self._dark_n >= 20:
                    if self.state != "nosignal":
                        print("[capture] 采集到纯黑画面 -> 判定**无 HDMI 信号**"
                              " (游戏机没输出/线/分辨率不支持); 每 5 秒重试一次")
                        self._set_state("nosignal", "无 HDMI 信号(黑屏)")
                    if now >= self._next_open_try:
                        self._next_open_try = now + 5.0
                        self._reopens += 1
                        if self._open():
                            print("[capture] 设备已重开, 继续推流")
                            self._dark_n = 0
                            last = time.monotonic()
                    time.sleep(0.2)
                    continue''',
    '''                if self._dark_n >= 20:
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
                    continue''')

# ---------------- release: 交接宽限 ----------------
rep("release: 交接 8s 宽限再关设备",
    '''        try:
            self._fps_want.pop(str(consumer), None)
        except Exception:                             # noqa: BLE001
            pass
        if not self._consumers:
            self.stop()''',
    '''        try:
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
            self._spawn_idle_watchdog()''')

rep("新增 _spawn_idle_watchdog",
    '''    def _spawn_release_watchdog(self, th):''',
    '''    def _spawn_idle_watchdog(self) -> None:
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

    def _spawn_release_watchdog(self, th):''')

rep("init: _idle_wd",
    '        self._idle_stop_after = 0.0',
    '        self._idle_stop_after = 0.0\n        self._idle_wd = None')

io.open(P, "w", encoding="utf-8", newline="\n").write(s)
py_compile.compile(P, doraise=True)

print("applied:")
for a in applied:
    print("  +", a)
if missed:
    print("MISSED:")
    for m in missed:
        print("  !", m)
print("compile OK")