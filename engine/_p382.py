# -*- coding: utf-8 -*-
"""V382: 修 V381 的致命点 —— OpenCV 5.0 的 Python 绑定不支持 VideoCapture(0, api, params)

实测日志:
  OpenCV(5.0.0) error: (-5:Bad argument) in function 'VideoCapture'
  > VideoCapture() takes at most 2 arguments (3 given)
  > Can't parse 'params'. Input argument doesn't provide sequence protocol
-> V381 的三参数"打开时协商"在这套绑定上不存在, 导致**所有后端全部失败、采集卡完全打不开**。

本版: 回到 2 参数打开, 但用"属性设置顺序 + 校验 + 快路径后端"实现同样的目的:
  1) 默认 **DSHOW 优先**(UVC 打开通常 200~500ms, 比 msmf 快), MSMF 兜底
  2) 2 参数 open 后按 **FOURCC -> 宽 -> 高 -> FPS** 的顺序设置(DSHOW 顺序敏感;
     msmf 也要先定编码再定尺寸, 否则会为了尺寸做第二次协商)
  3) 用 (TypeError, cv2.error) 双重兜底, 不再让"参数重载不支持"直接打死所有后端
  4) 保留 V381 其它修复: 校验必须 MJPG 1920x1080(不降分辨率)、open 退避+计时、
     黑屏不重开(8s 无帧才重启/间隔>=15s)、读失败 8s 无帧才重开、交接宽限 8s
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


# ---------------- 后端顺序: DSHOW 优先 ----------------
rep("_api_order: DSHOW 快路径优先",
    '''    def _api_order(self):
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
        return [table[0], table[1]]''',
    '''    def _api_order(self):
        """★ V382: **DSHOW 优先**(UVC 打开通常 200~500ms), MSMF 兜底。

        OpenCV 5.0 的 Python 绑定**不支持** VideoCapture(0, api, params)
        (实测 "takes at most 2 arguments"), 所以 V381 的"打开时一次协商"走不通;
        改成"2 参数打开 + 严格属性顺序"(见 _try_backend), 用 DSHOW 这条快路径。
        配置 backend=msmf 或上次 msmf 成功过 -> 仍按配置/记忆优先。
        """
        import cv2 as _cv
        table = [("msmf", _cv.CAP_MSMF), ("dshow", _cv.CAP_DSHOW)]
        _bk = str(getattr(self, "_backend", "auto") or "auto")
        _good = str(getattr(self, "_good_api", "") or "")
        if _bk == "msmf" or _good == "msmf":
            return [table[0], table[1]]
        return [table[1], table[0]]''')

# ---------------- _try_backend 重写: 2 参数打开 + 严格顺序 ----------------
i0 = s.find("    def _try_backend(self, name, api):")
i1 = s.find("    def _loop(self) -> None:")
assert i0 > 0 and i1 > i0, "splice anchors miss"

NEW = '''    def _try_backend(self, name, api):
        """★ V382: 2 参数打开 + **严格属性顺序**(FOURCC -> 宽 -> 高 -> FPS) + 校验。

        V381 用的 `VideoCapture(0, api, params)` 在 OpenCV 5.0 的 Python 绑定里不存在
        (`takes at most 2 arguments (3 given)`) -> 所有后端全部抛异常、采集卡打不开。
        这里回到 2 参数, 但仍避免"打开后再换尺寸/编码"的二次协商:
          · 先设 FOURCC(锁定 MJPG), 再设宽高 —— 让驱动在 MJPG 允许的尺寸里选;
          · DSHOW 对顺序敏感, 顺序错了会静静回退到 YUY2(带宽爆掉)。
        分辨率必须 1920x1080(怪物模板全是 1080p 截图), 协商不到就换后端, 绝不降级。
        """
        import cv2 as _cv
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
            if name == "msmf":
                for _k, _v in ((_cv.CAP_PROP_CONVERT_RGB, 1),
                               (_cv.CAP_PROP_OPEN_TIMEOUT_MSEC,
                                int(getattr(self, "_open_timeout_ms", 3000))),
                               (_cv.CAP_PROP_READ_TIMEOUT_MSEC,
                                int(getattr(self, "_read_timeout_ms", 800)))):
                    try:
                        cap.set(_k, _v)
                    except Exception:               # noqa: BLE001
                        pass
            else:
                try:
                    cap.set(_cv.CAP_PROP_BUFFERSIZE, 1)
                except Exception:                   # noqa: BLE001
                    pass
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
            _ok_fmt = (str(_fcc_s).strip("\\x00").upper() == "MJPG"
                       and _gw == int(self._w) and _gh == int(self._h))
            print(f"[capture] 协商 {name}: {_fcc_s} {_gw}x{_gh}@{_gf:.0f} "
                  f"{'OK' if _ok_fmt else '不符'}"
                  f" (需要 MJPG {int(self._w)}x{int(self._h)})")
            if not _ok_fmt:
                print(f"[capture] {name} 协商不符 -> 换后端 (保持 1080p, 不降分辨率)")
                try:
                    cap.release()
                except Exception:                   # noqa: BLE001
                    pass
                return None
            # 暖机试读: 读到一帧才算可用
            _n = max(1, int(getattr(self, "_warm_tries", 3) or 1))
            t0 = time.monotonic()
            for _ in range(_n):
                try:
                    ok, fr = cap.read()
                except Exception:                   # noqa: BLE001
                    ok, fr = False, None
                if ok and fr is not None:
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

'''
s = s[:i0] + NEW + s[i1:]
applied.append("_try_backend 重写: 2 参数打开 + FOURCC->宽->高->FPS + 校验")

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