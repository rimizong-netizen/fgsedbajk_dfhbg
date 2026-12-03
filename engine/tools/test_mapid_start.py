# -*- coding: utf-8 -*-
"""回归: FarmLoop._mapid_start 真的能跑起来 (后台线程 + 防重入 + 结果回写)

背景: 2026-11-17 实机每次挂机都崩在 self._mapid_start(frame) —— 方法整个没写。
现在补上了, 这条测试保证它以后不会再"只有调用没有实现", 而且行为正确:
    1) 正常调用 -> 线程跑完写 _mapid_result, _mapid_busy 复位
    2) 忙的时候再调 -> 直接丢弃 (不排队、不叠加线程)
    3) 认图抛异常 -> 不影响调用方, 结果置空, busy 复位
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np                       # noqa: E402

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

from farm.loop import FarmLoop           # noqa: E402

ok = []


def chk(cond, msg):
    ok.append(bool(cond))
    print(("  [OK] " if cond else "  [!!] ") + msg)


class StubMapID:
    """假的认图器: 记录调用次数, 可控制耗时/抛异常"""

    def __init__(self, delay=0.15, boom=False):
        self.n = 0
        self.delay = delay
        self.boom = boom

    def identify_frame(self, frame, decision):
        self.n += 1
        time.sleep(self.delay)
        if self.boom:
            raise RuntimeError("模拟 ORB 崩了")
        return {"name": "野猪的领土", "good": 42, "second": 3, "scores": []}


def make_loop(mapid):
    """绕过 __init__ (它要采集卡/注入器), 只装 _mapid_start 需要的字段"""
    lp = FarmLoop.__new__(FarmLoop)
    lp.mapid = mapid
    lp.dec = None
    lp._mapid_result = None
    lp._mapid_busy = False
    return lp


frame = np.zeros((1080, 1920, 3), np.uint8)

# 1) 正常路径
print("=== 1) 正常调用 ===")
stub = StubMapID(delay=0.15)
lp = make_loop(stub)
t0 = time.monotonic()
lp._mapid_start(frame)
elapsed_ms = (time.monotonic() - t0) * 1000
chk(elapsed_ms < 60, f"调用立即返回 (耗时 {elapsed_ms:.1f}ms, 不等认图)")
chk(lp._mapid_busy is True, "忙标志已置位")
for _ in range(40):
    if not lp._mapid_busy:
        break
    time.sleep(0.05)
chk(lp._mapid_busy is False, "认图完成后忙标志复位")
chk((lp._mapid_result or {}).get("name") == "野猪的领土",
    f"结果已回写: {(lp._mapid_result or {}).get('name')}")
chk(stub.n == 1, f"认图器被调用 {stub.n} 次")

# 2) 防重入
print("=== 2) 忙时再调 -> 丢弃 ===")
stub2 = StubMapID(delay=0.30)
lp2 = make_loop(stub2)
lp2._mapid_start(frame)
lp2._mapid_start(frame)          # 这一下应该被丢掉
lp2._mapid_start(frame)
for _ in range(40):
    if not lp2._mapid_busy:
        break
    time.sleep(0.05)
chk(stub2.n == 1, f"忙时重复调用被丢弃 (实际只跑了 {stub2.n} 次)")

# 3) 异常路径
print("=== 3) 认图抛异常 ===")
stub3 = StubMapID(delay=0.05, boom=True)
lp3 = make_loop(stub3)
lp3._mapid_start(frame)
for _ in range(40):
    if not lp3._mapid_busy:
        break
    time.sleep(0.05)
chk(lp3._mapid_busy is False, "异常后忙标志仍复位 (不会永久卡住)")
chk((lp3._mapid_result or {}).get("name") is None, "异常时结果置空")

# 4) mapid 为 None
print("=== 4) 没装认图器 ===")
lp4 = make_loop(None)
lp4._mapid_start(frame)
chk(lp4._mapid_busy is False and lp4._mapid_result is None,
    "mapid=None 时直接返回, 不留状态")

print(f"\nMAPID START TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)