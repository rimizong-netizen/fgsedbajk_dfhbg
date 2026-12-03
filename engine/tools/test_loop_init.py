# -*- coding: utf-8 -*-
"""FarmLoop.__init__ 用真实 farm.yaml 跑一遍 (抓 NameError/KeyError)"""
import os
import sys
import threading
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("guard 失败")

import yaml  # noqa: E402

from farm.loop import FarmLoop  # noqa: E402
from farm.runner import load_config  # noqa: E402


class _Inj:
    held_climb = None

    def tap(self, *a, **k):
        return True

    def walk(self, *a, **k):
        return True

    def stop(self, *a, **k):
        return True


cfg = load_config("config/farm.yaml")
loop = FarmLoop(_Inj(), SimpleNamespace(latest=lambda: (None, 0)),
                SimpleNamespace(), cfg, stop=threading.Event())

print("pot_warmup  =", loop.pot_warmup)
print("pot_retry   =", loop.pot_retry)
print("pot_rearm   =", loop._pot_rearm)
print("aoe_key     =", repr(loop.aoe_key), "min =", loop.aoe_min_mobs,
      "cd =", loop.aoe_cd)
print("stats 键    =", sorted(loop.stats))
print("ppoint      =", getattr(loop.ppoint, "dot_stuck_s", "未装"))

assert loop.pot_warmup == 6, loop.pot_warmup
assert loop.pot_retry == {"hp": 2.0, "mp": 1.5}, loop.pot_retry
assert loop._pot_rearm == {"hp": 0.6, "mp": 0.4}, loop._pot_rearm
assert loop.aoe_min_mobs == 3 and loop.aoe_cd == 1.5
assert "aoe" in loop.stats
pp = getattr(loop, "ppoint", None)
if pp is not None:
    assert pp.dot_stuck_s == 3.0, pp.dot_stuck_s
    assert pp.dot_max_jump == 0.0, pp.dot_max_jump

loop.close() if hasattr(loop, "close") else None
print("FarmLoop 初始化 OK (真实配置)")
