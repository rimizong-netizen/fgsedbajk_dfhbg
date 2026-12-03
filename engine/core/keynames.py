# -*- coding: utf-8 -*-
"""按键名归一化 (界面手填 -> kmbox HidKey 名字)

界面里用户会直接填 `9` / `a` / `f9` / `ctrl`，而注入层要的是 `NUM9` / `A` / `F9` /
`LEFT_CTRL`。这里做一层容错，**填错时给明确提示**，不要静默失效。

用法:
    canon = normalize("9")        # -> "NUM9"
    canon = normalize("f9")       # -> "F9"
    canon = normalize("ctrl")     # -> "LEFT_CTRL"
    canon = normalize("乱写")     # -> ""  (并在 hint() 里给出可用清单)
"""
from __future__ import annotations

# 常用别名 -> HidKey 成员名
_ALIAS = {
    "0": "NUM0", "1": "NUM1", "2": "NUM2", "3": "NUM3", "4": "NUM4",
    "5": "NUM5", "6": "NUM6", "7": "NUM7", "8": "NUM8", "9": "NUM9",
    "num0": "NUM0", "num1": "NUM1", "num2": "NUM2", "num3": "NUM3",
    "num4": "NUM4", "num5": "NUM5", "num6": "NUM6", "num7": "NUM7",
    "num8": "NUM8", "num9": "NUM9",
    "k0": "NUM0", "k1": "NUM1", "k2": "NUM2", "k3": "NUM3", "k4": "NUM4",
    "k5": "NUM5", "k6": "NUM6", "k7": "NUM7", "k8": "NUM8", "k9": "NUM9",
    "ctrl": "LEFT_CTRL", "control": "LEFT_CTRL", "lctrl": "LEFT_CTRL",
    "rctrl": "RIGHT_CTRL",
    "alt": "LEFT_ALT", "lalt": "LEFT_ALT", "ralt": "RIGHT_ALT",
    "shift": "LEFT_SHIFT", "lshift": "LEFT_SHIFT", "rshift": "RIGHT_SHIFT",
    "space": "SPACE", "spacebar": "SPACE",
    "enter": "ENTER", "return": "ENTER",
    "esc": "ESCAPE", "escape": "ESCAPE",
    "tab": "TAB", "backspace": "BACKSPACE", "del": "DELETE",
    "delete": "DELETE", "ins": "INSERT", "insert": "INSERT",
    "home": "HOME", "end": "END", "pgup": "PAGE_UP", "pageup": "PAGE_UP",
    "pgdn": "PAGE_DOWN", "pagedown": "PAGE_DOWN",
    "up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT",
    "arrowup": "UP", "arrowdown": "DOWN",
    "arrowleft": "LEFT", "arrowright": "RIGHT",
    "win": "LEFT_GUI", "windows": "LEFT_GUI", "cmd": "LEFT_GUI",
    "caps": "CAPS_LOCK", "capslock": "CAPS_LOCK",
    "minus": "MINUS", "equal": "EQUAL", "comma": "COMMA",
    "period": "PERIOD", "slash": "SLASH", "semicolon": "SEMICOLON",
    "quote": "QUOTE", "grave": "GRAVE",
    "lbracket": "LBRACKET", "rbracket": "RBRACKET", "backslash": "BACKSLASH",
}

# 名字里带这些前缀的 HidKey 成员才允许 (剩下的都是鼠标/多媒体, 这里不暴露)
_ALLOW_HINT = ("NUM0~NUM9 / A~Z / F1~F12 / LEFT_CTRL / LEFT_ALT / "
               "SPACE / ENTER / TAB / ESC / UP DOWN LEFT RIGHT")


def _hid_names() -> set:
    try:
        from kmbox_universal import HidKey
        return {n for n in dir(HidKey) if n.isupper() or n[0].isupper()}
    except Exception:  # noqa: BLE001 — 没有 kmbox 库时按别名表宽松处理
        return set()


def normalize(name) -> str:
    """-> HidKey 成员名; 认不出返回 ''"""
    raw = str(name or "").strip()
    if not raw:
        return ""
    low = raw.lower().replace("-", "_").replace(" ", "")
    names = _hid_names()
    # 已是大写成员名
    if raw.upper() in names:
        return raw.upper()
    if low in _ALIAS:
        cand = _ALIAS[low]
        return cand if (not names or cand in names) else ""
    # 数字/字母/功能键简写
    if low.isdigit() and len(low) == 1:
        cand = "NUM" + low
        return cand if (not names or cand in names) else ""
    if len(low) == 1 and low.isalpha():
        cand = low.upper()
        return cand if (not names or cand in names) else ""
    if low.startswith("f") and low[1:].isdigit():
        cand = "F" + low[1:]
        return cand if (not names or cand in names) else ""
    if low.startswith("num") and low[3:].isdigit():
        cand = "NUM" + low[3:]
        return cand if (not names or cand in names) else ""
    if low.upper() in names:
        return low.upper()
    return ""


def hint() -> str:
    return _ALLOW_HINT


def validate(name) -> tuple:
    """-> (canon, ok, message); ok=False 时 message 说明可填什么"""
    c = normalize(name)
    if c:
        return c, True, ""
    return "", False, (f"按键 {name!r} 认不出 —— 可填 {hint()}；"
                       f"留空表示不用该键")