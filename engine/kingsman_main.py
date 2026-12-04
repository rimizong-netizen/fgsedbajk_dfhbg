

"""kingsman 打包入口 (PyInstaller -> kingsman.exe, 可视化控制台)

冻结运行: 定位 exe 同级的 engine 仓库并 chdir, config/ 与 vision/templates/
全走仓库相对路径 (源码内无任何绝对路径, 换机/换盘零修改);
源码运行: python kingsman_main.py  |  纯CLI: python tools/run_farm.py
"""
import os
import sys
import time


class _NullWriter:
    """windowed 冻结下 sys.stdout/stderr 为 None, 导入期 print 会崩 → 先兜底"""

    def write(self, s: str) -> None:
        pass

    def flush(self) -> None:
        pass


if getattr(sys.stdout, "write", None) is None:
    sys.stdout = _NullWriter()
if getattr(sys.stderr, "write", None) is None:
    sys.stderr = _NullWriter()

from ui.app import launch  # noqa: E402 - stdout 兜底之后再导入


# ---- 打包自检：KINGSMAN_LIE_SELFTEST=1 时只加载过测谎模型，把结果写 logs/lie_selftest.log ----
def _lie_selftest() -> int:
    import os as _os
    import time as _t
    _os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
    _os.makedirs("logs", exist_ok=True)
    out = []
    rc = 0
    try:
        try:
            from ui.pages_lie import LiePageMixin
            _cf = LiePageMixin._cfg_file()
            import yaml as _y
            with open(_cf, encoding="utf-8") as _f:
                _lie = (_y.safe_load(_f) or {}).get("lie") or {}
            out.append(f"配置: {_cf}")
            out.append(f"  imgsz={_lie.get('imgsz')} 触发阈值={_lie.get('trigger_threshold')} "
                       f"多模板闸={_lie.get('trigger_min_templates')}")
        except Exception as _e2:                   # noqa: BLE001
            out.append(f"配置自检失败: {_e2!r}")

        from farm.minigame.shapes import LieEngine
        t0 = _t.monotonic()
        eng = LieEngine({"conf": 0.35}, log=lambda m: out.append(str(m)))
        ok = eng.model.sess is not None
        out.append(f"模型加载={ok} 类别={eng.model.names} "
                   f"imgsz={eng.model.in_w}x{eng.model.in_h} "
                   f"用时 {(_t.monotonic()-t0)*1000:.0f}ms")
        if ok:
            import numpy as _np
            dets = eng.model.detect(_np.zeros((1080, 1920, 3), _np.uint8))
            out.append(f"空帧推理完成，检出 {len(dets)}")
        rc = 0 if ok else 2
    except Exception as _e:                        # noqa: BLE001
        out.append(f"失败: {_e!r}")
        rc = 3
    with open(_os.path.join("logs", "lie_selftest.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return rc


if __import__("os").environ.get("KINGSMAN_LIE_SELFTEST"):
    raise SystemExit(_lie_selftest())


def _locate_root() -> str:
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        # onedir 版通常放在子目录里, 所以从 exe 所在目录往上找三层
        cands = []
        _d = base
        for _ in range(3):
            cands.append(os.path.join(_d, "engine"))
            cands.append(_d)
            _up = os.path.dirname(_d)
            if _up == _d or not _up:
                break
            _d = _up
        for cand in cands:
            if os.path.isfile(os.path.join(cand, "config", "farm.yaml")):
                return cand
        _msg = ("找不到 engine/config/farm.yaml\n"
                f"请把 kingsman.exe 和 engine 文件夹放在同一目录 (当前: {base})")
        print("FAIL: " + _msg)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, _msg, "kingsman 启动失败", 0x10)
        except Exception:  # noqa: BLE001
            pass
        sys.exit(2)
    return os.path.dirname(os.path.abspath(__file__))


_SINGLE_INSTANCE_MUTEX = "Global\\Kingsman.Engine.SingleInstance"
_mutex_handle = None


def _single_instance() -> bool:
    """只允许跑一个实例 (第二个会抢采集卡 -> 两边都没画面)"""
    global _mutex_handle
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = wintypes.HANDLE
        _mutex_handle = k32.CreateMutexW(None, False, _SINGLE_INSTANCE_MUTEX)
        if k32.GetLastError() == 183:            # ERROR_ALREADY_EXISTS
            return False
        return True
    except Exception:                             # noqa: BLE001
        return True                               # 拿不到互斥量就别拦用户


def _say_single(msg: str) -> None:
    print("FAIL: " + msg)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "kingsman 已经在运行", 0x40)
    except Exception:                             # noqa: BLE001
        pass


def _fatal(msg: str) -> None:
    """启动失败兜底: 写 logs/startup_error.log + 弹窗 (windowed 下没有控制台)"""
    try:
        os.makedirs("logs", exist_ok=True)
        with open(os.path.join("logs", "startup_error.log"), "a",
                  encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n{msg}\n")
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, msg[-800:], "kingsman 启动失败", 0x10)
    except Exception:  # noqa: BLE001
        pass


    # UI 与采集/检测线程抢 GIL: 默认 5ms 切换会让点击变卡, 缩到 2ms
    try:
        sys.setswitchinterval(0.002)
    except Exception:  # noqa: BLE001
        pass
def main() -> None:
    # 诊断入口: KINGSMAN_OCR_SELFTEST=<图片> 只跑 OCR 自检, 不启动界面/采集
    _st = os.environ.get("KINGSMAN_OCR_SELFTEST")
    if _st:
        try:
            from vision.ocr_paddle import selftest as _selftest
            raise SystemExit(_selftest(_st))
        except SystemExit:
            raise
        except Exception as e:                 # noqa: BLE001
            print(f"[selftest] 失败: {e!r}")
            raise SystemExit(9)
    if not _single_instance():
        _say_single("kingsman 已经有一个在运行了。\n\n"
                    "采集卡是独占设备，两个实例会互相抢，"
                    "表现为\"预览没画面 / 采集打不开\"。\n\n"
                    "请关掉已经开着的那个窗口再启动。")
        sys.exit(3)
    try:
        root = _locate_root()
        os.chdir(root)
        if root not in sys.path:
            sys.path.insert(0, root)
        launch()
    except SystemExit:
        raise
    except BaseException:
        import traceback
        tb = traceback.format_exc()
        try:
            print(tb)
        except Exception:  # noqa: BLE001
            pass
        _fatal(tb)
        sys.exit(1)


if __name__ == "__main__":
    main()
