# -*- coding: utf-8 -*-
"""会话看护 (RestartPolicy): 挂机会话异常结束后按策略自动重启

对照 GameAuto 的 `client/bot_runner.py::RestartPolicy`:
    退避重启 / 次数上限 / 时间窗内计数 / 成功运行够久则清零

我们不做子进程隔离 (UI 要读会话里的实时对象), 但把"崩了自动拉起"这层补上:
以前攻击线程致命错误 (kmbox 掉线/设备被拔) 只会让整个挂机停下来等人工。
"""
from __future__ import annotations

import time


class RestartPolicy:
    """重启策略: 窗口内最多 N 次, 每次延迟递增, 稳定运行 M 秒后清零计数"""

    def __init__(self, enabled=True, max_attempts=3, window_s=1800.0,
                 delays=(5.0, 15.0, 30.0), stable_s=300.0):
        self.enabled = bool(enabled)
        self.max_attempts = max(0, int(max_attempts))
        self.window_s = float(window_s)
        self.delays = tuple(float(d) for d in (delays or (5.0,))) or (5.0,)
        self.stable_s = float(stable_s)
        self._times = []          # 最近的重启时刻
        self.attempts = 0         # 累计次数 (展示用)

    @classmethod
    def from_cfg(cls, cfg: dict) -> "RestartPolicy":
        sp = ((cfg or {}).get("supervisor") or {})
        try:
            return cls(
                enabled=bool(sp.get("auto_restart", True)),
                max_attempts=int(sp.get("max_attempts", 3)),
                window_s=float(sp.get("window_s", 1800)),
                delays=tuple(sp.get("delays") or (5, 15, 30)),
                stable_s=float(sp.get("stable_s", 300)),
            )
        except Exception:  # noqa: BLE001 — 配置写坏了就用默认
            return cls()

    # ---------------- 判定 ----------------
    def _prune(self, now: float) -> None:
        cut = now - self.window_s
        self._times = [t for t in self._times if t >= cut]

    def should_restart(self, now: float, ran_for: float, rc: int = 0,
                       error=None) -> tuple:
        """-> (是否重启, 延迟秒, 原因文案)"""
        if not self.enabled:
            return False, 0.0, "看护已关闭 (supervisor.auto_restart=false)"
        # 正常结束 (rc=0 且没错误) 不重启
        if not error and rc == 0:
            return False, 0.0, "正常结束"
        # 稳定跑够久 -> 把计数清零, 当作新的一轮
        if ran_for >= self.stable_s and self._times:
            self._times.clear()
        self._prune(now)
        if len(self._times) >= self.max_attempts:
            return False, 0.0, (f"{self.window_s / 60:.0f} 分钟内已重启 "
                                f"{len(self._times)} 次 (上限 {self.max_attempts}) "
                                f"-> 停止自动重启, 请人工检查")
        delay = self.delays[min(len(self._times), len(self.delays) - 1)]
        self._times.append(now)
        self.attempts += 1
        why = f"rc={rc}" + (f" err={error}" if error else "")
        return True, delay, f"{why} -> {delay:.0f}s 后自动重启 (第 {self.attempts} 次)"

    def reset(self) -> None:
        self._times.clear()
        self.attempts = 0

    def status(self) -> str:
        if not self.enabled:
            return "看护: 关"
        return f"看护: 窗口内 {len(self._times)}/{self.max_attempts} 次"
