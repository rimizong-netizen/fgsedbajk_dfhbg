# -*- coding: utf-8 -*-
"""G11-2: 诊断日志缓冲（给"地图诊断"页单独开一份日志用）

· 线程安全环形缓冲（deque 600 行）
· `install_tee()` 把 stdout 里 `[nav] / [mapdiag] / [onav] / [world]` 开头的行拷一份进来
  （只拷贝，不改变原输出；出错就自动停用，绝不影响挂机）
"""
from __future__ import annotations

import collections
import sys
import threading
import time

_LINES = collections.deque(maxlen=600)
_LOCK = threading.RLock()
_TAGS = ("[nav]", "[mapdiag]", "[onav]", "[world]", "[route-audit]")
_installed = False


def push(text: str) -> None:
    if not text:
        return
    ts = time.strftime("%H:%M:%S")
    with _LOCK:
        for ln in str(text).splitlines():
            if ln.strip():
                _LINES.append(f"{ts} {ln.rstrip()}")


def tail(n: int = 200) -> str:
    with _LOCK:
        return "\n".join(list(_LINES)[-int(n):])


def clear() -> None:
    with _LOCK:
        _LINES.clear()


def save(path: str) -> bool:
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(tail(len(_LINES)))
        return True
    except Exception:                                  # noqa: BLE001
        return False


class _Tee:
    def __init__(self, orig):
        self._orig = orig

    def write(self, s):
        try:
            if isinstance(s, str) and any(t in s for t in _TAGS):
                push(s)
        except Exception:                              # noqa: BLE001
            pass
        return self._orig.write(s)

    def flush(self):
        try:
            self._orig.flush()
        except Exception:                              # noqa: BLE001
            pass

    def __getattr__(self, name):
        return getattr(self._orig, name)


def install_tee() -> bool:
    """把 stdout 包一层（幂等）。返回是否已安装。"""
    global _installed
    if _installed:
        return True
    try:
        if isinstance(sys.stdout, _Tee):
            _installed = True
            return True
        sys.stdout = _Tee(sys.stdout)
        _installed = True
        return True
    except Exception:                                  # noqa: BLE001
        return False