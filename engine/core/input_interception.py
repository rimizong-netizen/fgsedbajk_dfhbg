# -*- coding: utf-8 -*-
"""Interception 输入后端 (内核级注入) —— 移植上游 src/input/InterceptionController.py

何时有用:
    采集卡双机方案里, B 机通过 KMBox 给 A 机发键 —— **每次按键要一次网络往返**
    (实机日志实测 50~165ms/次), 走路/攻击全靠 tap 堆 -> 手感呆板。
    如果 B 机就是游戏机 (单机方案), 用 Interception 直接注入本机, 延迟 <1ms。

前置条件 (和上游一样, 必须单独装, 不是 pip 就有):
    1. 下载 https://github.com/oblitum/Interception/releases/latest
    2. 管理员 cmd 里执行 install-interception.exe /install
    3. **重启电脑**
    4. pip install interception-python

设计:
    · 与 core/injector.Injector **同接口子集** (tap/hold/key_down/key_up/release_all/close)
      -> 上层 Primitives 不用改, 换后端只换一个类
    · 驱动缺失时**不抛异常**: driver_status() 返回 (False, 人话原因), 上层自动回退 KMBox
"""
from __future__ import annotations

import time

DRIVER_URL = "https://github.com/oblitum/Interception/releases/latest"

# 我们的按键名 -> Interception 的键名/码
# Interception 的键盘码用"扫描码"表示, interception-python 用名字 (KeyCode 枚举)
_KEY_ALIASES = {
    "LEFT_CTRL": "left_ctrl", "RIGHT_CTRL": "right_ctrl",
    "LEFT_ALT": "left_alt", "RIGHT_ALT": "right_alt",
    "LEFT_SHIFT": "left_shift", "RIGHT_SHIFT": "right_shift",
    "UP": "up", "DOWN": "down", "LEFT": "left", "RIGHT": "right",
    "ENTER": "enter", "ESC": "esc", "TAB": "tab", "SPACE": "space",
    "HOME": "home", "END": "end", "PGUP": "page_up", "PGDN": "page_down",
    "NUM0": "num_0", "NUM1": "num_1", "NUM2": "num_2", "NUM3": "num_3",
    "NUM4": "num_4", "NUM5": "num_5", "NUM6": "num_6", "NUM7": "num_7",
    "NUM8": "num_8", "NUM9": "num_9",
}


def keymap(name: str) -> str:
    """我们的键名 -> interception 键名 (单字母直接用)"""
    n = str(name).strip().upper()
    if n in _KEY_ALIASES:
        return _KEY_ALIASES[n]
    if len(n) == 1:
        return n.lower()
    return n.lower()


def available() -> tuple:
    """(ok, detail) —— 不抛异常, detail 是给人看的原因"""
    try:
        import interception  # noqa: F401
    except Exception as e:  # noqa: BLE001
        return False, (f"Interception: 没装 interception-python ({e.__class__.__name__})；"
                       f"源环境执行 pip install interception-python")
    try:
        import interception
        _ = interception.get_keyboard()
        _ = interception.get_mouse()
        return True, "Interception 驱动就绪"
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "not found" in msg.lower() or "not installed" in msg.lower():
            return False, ("**Interception 内核驱动没装**（程序装了，驱动还要单独装一次，"
                           f"装完要重启）：{DRIVER_URL}")
        return False, f"Interception 初始化失败：{msg}"


def how_to_install() -> str:
    return ("Interception 需要单独装内核驱动（装完重启）：\n"
            f"  1. 打开 {DRIVER_URL} 下载 Interception.zip 解压\n"
            "  2. 管理员身份开 cmd，进解压目录执行：\n"
            "       install-interception.exe /install\n"
            "  3. 重启电脑\n"
            "  4. pip install interception-python\n"
            "⚠️ 只有『游戏就在本机』时才用得上；双机 + KMBox 方案请保持 backend=kmbox")


class InterceptionInjector:
    """与 Injector 同接口子集的本机注入后端"""

    name = "interception"

    def __init__(self, keybind=None, verbose=True, **_unused):
        self.keybind = dict(keybind or {})
        self._held = set()
        self._closed = False
        ok, detail = available()
        self.ok = ok
        self.detail = detail
        if not ok:
            raise RuntimeError(detail)
        import interception
        self._ic = interception
        interception.auto_capture_devices = False
        if verbose:
            print(f"[input] Interception 就绪（{detail}）—— 本机注入, 延迟 <1ms")

    # ---------------------------------------------------------------- 原语
    def key_down(self, name):
        k = keymap(name)
        self._ic.key_down(k)
        self._held.add(k)
        return True

    def key_up(self, name):
        k = keymap(name)
        try:
            self._ic.key_up(k)
        finally:
            self._held.discard(k)
        return True

    def tap(self, name, hold_ms=60.0):
        try:
            self.key_down(name)
            time.sleep(max(0.01, float(hold_ms) / 1000.0))
        finally:
            self.key_up(name)
        return True

    def hold(self, name, ms):
        return self.tap(name, ms)

    def press_dir(self, dirn, ms=60):
        d = {"left": "LEFT", "right": "RIGHT", "up": "UP", "down": "DOWN"}.get(
            str(dirn).lower())
        if not d:
            return False
        return self.tap(d, ms)

    def release_all(self):
        for k in list(self._held):
            try:
                self._ic.key_up(k)
            except Exception:  # noqa: BLE001
                pass
        self._held.clear()
        try:
            self._ic.release_all()
        except Exception:  # noqa: BLE001
            pass
        return True

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.release_all()
        except Exception:  # noqa: BLE001
            pass

    # ---- 鼠标 (保留接口, 需要时再补绝对坐标换算) ----
    def click_at(self, x, y, button="left", ms=60):
        raise NotImplementedError("Interception 后端的 click_at 暂未实现")

    def click_here(self, button="left", ms=60):
        try:
            self._ic.click(button=button)
            return True
        except Exception:  # noqa: BLE001
            return False


def make_input_backend(cfg, keybind, verbose=True):
    """按 input.backend 造后端: kmbox(默认) / interception / auto

    auto: 优先 Interception (本机、<1ms), 不可用则回退 KMBox。
    返回 (backend_obj, name, detail)
    """
    import os
    inp = {}
    try:
        from farm.runner import load_config
        c = cfg if isinstance(cfg, dict) else load_config()
        inp = dict((c or {}).get("input") or {})
    except Exception as e:  # noqa: BLE001
        # 原来静默 inp={} -> 配置坏了也照样按 kmbox 走, 用户完全看不到原因
        print(f"[input] 读取 input 配置失败(按默认 kmbox): {e!r}")
        inp = {}
    want = str(inp.get("backend", os.environ.get("KINGSMAN_INPUT", "kmbox"))).lower()

    if want in ("interception", "auto"):
        ok, detail = available()
        if ok:
            try:
                return InterceptionInjector(keybind=keybind, verbose=verbose), \
                    "interception", detail
            except Exception as e:  # noqa: BLE001
                if want == "interception":
                    raise
                detail = f"Interception 初始化失败({e!r}) -> 回退 KMBox"
        elif want == "interception":
            raise RuntimeError(detail)
        else:
            if verbose:
                print(f"[input] Interception 不可用 -> 回退 KMBox（{detail}）")

    from core.injector import Injector
    _kw = {}
    if isinstance(keybind, str):
        _kw["keybinds_cfg"] = keybind
    return Injector(**_kw), "kmbox", "KMBox 网络注入"
