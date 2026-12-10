# -*- coding: utf-8 -*-
"""V383: 修 V382 的"协商校验过严" —— 你的卡 DSHOW 只给 YUY2, 被硬拒 -> 全灭

实测日志:
  [capture] 协商 dshow: YUY2 1920x1080@30 不符 (需要 MJPG 1920x1080)
  -> 换后端 -> msmf 也失败 -> 预览 FAIL

原因两条:
 1) OpenCV 5.0 的 DSHOW 在 open **之后** set FOURCC 不生效(这是 DSHOW 老毛病),
    驱动就给了默认 YUY2; 而这张卡历史上一直是用 **MSMF** 打开并跑 MJPG 的
    (之前日志: `采集后端 = msmf (1920x1080@30)` 预览/挂机都正常)。
 2) 我对 fourcc 做了硬性校验(MJPG), 但 MSMF 经常把 FOURCC 读回 0/未知 ->
    相当于"本来能用的后端也被判死"。V382 就是被这条卡死的。

本版:
 1) **MSMF 优先**(历史可用路径), DSHOW 兜底(配置 backend=dshow 时反过来)
 2) 校验改为"尺寸必须 1920x1080 + 暖机真的读到帧"; FOURCC 只记录不否决
    (读回 YUY2/0 都接受, 但会打印提示 -> 若真卡顿再换后端)
 3) 绝不降分辨率(仍然是 1920x1080 硬要求)
 4) _open_tries 默认 1 (避免"每个后端试两轮"叠加把预览拖到超时)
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


# ---------------- 1) MSMF 优先 ----------------
rep("_api_order: MSMF 优先(历史可用路径)",
    '''        import cv2 as _cv
        table = [("msmf", _cv.CAP_MSMF), ("dshow", _cv.CAP_DSHOW)]
        _bk = str(getattr(self, "_backend", "auto") or "auto")
        _good = str(getattr(self, "_good_api", "") or "")
        if _bk == "msmf" or _good == "msmf":
            return [table[0], table[1]]
        return [table[1], table[0]]''',
    '''        import cv2 as _cv
        table = [("msmf", _cv.CAP_MSMF), ("dshow", _cv.CAP_DSHOW)]
        _bk = str(getattr(self, "_backend", "auto") or "auto")
        # ★ V383: 默认 **MSMF 优先**。实测这张 USB2 卡: MSMF 能协商到 MJPG 1080p30
        # (历史日志 `采集后端 = msmf` 一直正常), 而 DSHOW 只给 YUY2(USB2 带宽跑不动)。
        if _bk == "dshow":
            return [table[1], table[0]]
        return [table[0], table[1]]''')

# ---------------- 2) 校验放宽: 尺寸 + 真出帧 ----------------
rep("_try_backend: 校验放宽(尺寸+出帧), FOURCC 只记录",
    '''            _ok_fmt = (str(_fcc_s).strip("\\x00").upper() == "MJPG"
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
                return None''',
    '''            # ★ V383: 校验只认"尺寸对不对 + 暖机是否真读到帧"。
            #   FOURCC 只记录不否决: MSMF 常把 FOURCC 读回 0/未知, DSHOW 又可能给 YUY2,
            #   硬性要求 "==MJPG" 会把**本来能用的后端**判死 (V382 就是这么全灭的)。
            _ok_size = (_gw == int(self._w) and _gh == int(self._h))
            _enc_warn = ""
            if str(_fcc_s).strip("\\x00").upper() not in ("MJPG", "?"):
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
                return None''')

# ---------------- 3) _open_tries 默认 1 ----------------
rep("init: open_tries 默认 1",
    'self._open_tries = max(1, int(cfg.get("open_tries", 2) or 1))',
    'self._open_tries = max(1, int(cfg.get("open_tries", 1) or 1))')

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