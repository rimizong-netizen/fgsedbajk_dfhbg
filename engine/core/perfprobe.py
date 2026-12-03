# -*- coding: utf-8 -*-
"""按线程统计 CPU 占用（卡顿定位用）

`time.thread_time()` 是**当前线程**的 CPU 时间（Windows/Python3.8+），
所以在每个工作循环内部包一下，就能量出"哪个线程在吃 CPU"。

用法（在循环体内）：
    from core.perfprobe import perf
    _c0 = time.thread_time()
    ...做活...
    perf.add("scan", time.thread_time() - _c0)

打印：
    perf.report()  ->  "scan=48% anchor=6% dot=9% ..."
内部按 10 秒窗口滑动，超窗自动清零。
"""
from __future__ import annotations

import threading
import time

WINDOW_S = 10.0


class PerfProbe:
    def __init__(self):
        self._lock = threading.Lock()
        self._cpu = {}          # 当前 10s 窗口内 name -> 秒
        self._total = {}        # **进程启动以来** name -> 秒 (不受窗口影响)
        self._t0 = time.monotonic()
        self._t_start = self._t0

    def add(self, name: str, seconds: float) -> None:
        if seconds <= 0:
            return
        with self._lock:
            self._cpu[name] = self._cpu.get(name, 0.0) + float(seconds)
            self._total[name] = self._total.get(name, 0.0) + float(seconds)

    def snapshot(self) -> dict:
        """-> {线程: 单核百分比}; 窗口满 10s 自动清零重来

        注意: **span 只能算一次**。以前在 dict 推导里逐 key 调 _roll(),
        第一次调用把 _t0 归零 -> 后面每个 key 都除以 ~0 -> 出现 224820% 这种鬼值。
        """
        with self._lock:
            now = time.monotonic()
            span = max(1e-6, now - self._t0)
            cpu = dict(self._cpu)
            if now - self._t0 >= WINDOW_S:
                self._t0 = now
                self._cpu = {}
            return {k: v / span * 100.0 for k, v in cpu.items()}

    def report_total(self, keys=None, sep=" ") -> str:
        """按**进程启动以来**的平均占用输出 (不受窗口边界影响, 各项之和≈整进程 CPU)

        -> 'main=48% scan=18% dot=12%'
        """
        with self._lock:
            span = max(1e-6, time.monotonic() - self._t_start)
            pct = {k: v / span * 100.0 for k, v in self._total.items()}
        if not pct:
            return ""
        names = keys if keys else sorted(pct, key=lambda k: -pct[k])
        return sep.join("%s=%.0f%%" % (k, pct[k]) for k in names if k in pct)

    def report(self, keys=None, sep=" ") -> str:
        """-> 'scan=48% anchor=6%'  (当前 10s 窗口, 单核口径)"""
        pct = self.snapshot()
        if not pct:
            return ""
        names = keys if keys else sorted(pct, key=lambda k: -pct[k])
        parts = []
        for k in names:
            if k in pct:
                parts.append("%s=%.0f%%" % (k, pct[k]))
        return sep.join(parts)


perf = PerfProbe()