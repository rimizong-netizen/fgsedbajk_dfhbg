# -*- coding: utf-8 -*-
"""回归: 自动 Buff (5 键, 各自间隔, 固定长按)

覆盖: features.buff 开关、5 个槽独立间隔、固定长按时长、空槽跳过、
      暂停/门禁不按、旧写法 keys/cooldown 兜底、长按顺序 down->sleep->up。
"""
import os
import sys
import time
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop        # noqa: E402
from core.pause import PauseHolders    # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


class _Prim:
    """假注入: 记录 hold_key 的 (键, 时长)"""

    def __init__(self):
        self.holds = []

    def hold_key(self, name, ms=1000.0):
        """真机 hold_key 会阻塞 ms 毫秒 (inj.hold 里 sleep), 这里照样阻塞,
        否则假注入瞬间返回, 1 秒间隔会被压成几十毫秒 (测试假象)。"""
        self.holds.append((name, float(ms)))
        time.sleep(min(1.2, float(ms) / 1000.0))
        return True

    def key_tap(self, name, ms=90.0):
        return True


class _Inj:
    keys = {}

    def tap(self, *a, **k):
        return True

    def hold(self, *a, **k):
        return True

    def key_down(self, *a, **k):
        return True

    def key_up(self, *a, **k):
        return True

    def click(self, *a, **k):
        return True


class _Cap:
    fps_ema = 30.0

    def latest(self):
        return None, 0, time.monotonic()


def make(hold_ms=1000, slots=None, feat=True):
    cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
    cfg.setdefault("features", {})["buff"] = feat
    cfg["buff"] = {"hold_ms": hold_ms, "slots": slots if slots is not None else [
        {"key": "NUM4", "interval_s": 1},
        {"key": "", "interval_s": 60},
        {"key": "NUM6", "interval_s": 1},
        {"key": "", "interval_s": 60},
        {"key": "F9", "interval_s": 1},
    ]}
    loop = FarmLoop(_Inj(), _Cap(), None, cfg)
    p = _Prim()
    loop.prim = p
    loop.st = {"gate": True}
    loop.holds.resume_all()
    return loop, p


def run_for(loop, secs):
    import threading
    loop._buff_stop.clear()
    th = threading.Thread(target=loop._buff_loop, daemon=True)
    th.start()
    time.sleep(secs)
    loop._buff_stop.set()
    th.join(timeout=3.0)


print("=== 1) slots 解析: 空槽被跳过, 只留 3 个 ===")
loop, _p = make()
slots = loop._buff_slots()
chk(len(slots) == 3, f"3 个有效槽 ({slots})")
chk([k for k, _i in slots] == ["NUM4", "NUM6", "F9"], f"键序正确 ({[k for k, _i in slots]})")
chk(abs(loop._buff_hold_ms() - 1000.0) < 1e-6, f"固定长按 1000ms ({loop._buff_hold_ms()})")

print("=== 2) 关着不按 ===")
loop, p = make(feat=False)
run_for(loop, 0.5)
chk(not p.holds, f"features.buff=False -> 0 次 ({p.holds})")

print("=== 3) 开着: 三个键各按一次, 都是 1000ms ===")
loop, p = make()
run_for(loop, 3.5)
keys = [k for k, _m in p.holds]
chk(set(keys) == {"NUM4", "NUM6", "F9"}, f"三个键都被按到 ({keys})")
chk(all(abs(m - 1000.0) < 1e-6 for _k, m in p.holds),
    f"全部固定长按 1000ms ({[m for _k, m in p.holds]})")
chk(len(p.holds) == 3, f"3.6 秒内每键 1 次 (共 {len(p.holds)} 次)")
chk(loop.stats.get("buff", 0) == 3, f"计数器 buff={loop.stats.get('buff')}")

print("=== 4) 暂停 / 门禁关闭 -> 不按 ===")
for label, st, pause in (("暂停", {"gate": True}, True), ("门禁", {"gate": False}, False)):
    loop, p = make()
    loop.st = st
    if pause:
        loop.holds.pause("user", 5.0)
    run_for(loop, 0.6)
    chk(not p.holds, f"{label}时不按 ({p.holds})")

print("=== 5) 长按时长可调 & 下限保护 ===")
loop, p = make(hold_ms=500)
run_for(loop, 1.4)
chk(p.holds and all(abs(m - 500.0) < 1e-6 for _k, m in p.holds),
    f"hold_ms=500 生效 ({[m for _k, m in p.holds]})")
loop2, _p2 = make(hold_ms=1)
chk(loop2._buff_hold_ms() >= 100.0, f"下限 100ms ({loop2._buff_hold_ms()})")
loop3, _p3 = make(hold_ms=9999)
chk(loop3._buff_hold_ms() <= 5000.0, f"上限 5000ms ({loop3._buff_hold_ms()})")

print("=== 6) 旧写法 keys/cooldown 兜底 ===")
cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
cfg["features"]["buff"] = True
cfg["buff"] = {"keys": ["NUM7", "NUM8"], "cooldown": [1, 2],
               "default_cooldown": 60}
loop = FarmLoop(_Inj(), _Cap(), None, cfg)
loop.prim = _Prim()
slots = loop._buff_slots()
chk(slots == [("NUM7", 1.0), ("NUM8", 2.0)], f"旧写法解析正确 ({slots})")

print("=== 7) 配置段与界面字段一致 ===")
cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
b = cfg.get("buff") or {}
chk("hold_ms" in b, f"buff.hold_ms 存在 ({b.get('hold_ms')})")
chk(isinstance(b.get("slots"), list) and len(b["slots"]) == 5,
    f"buff.slots 5 槽 ({len(b.get('slots') or [])})")
chk("buff" in (cfg.get("features") or {}), "features.buff 存在")

print("=== 8) hold_key 走 inj.hold (down->sleep->up) ===")
import inspect
from core.primitives import Primitives
src = inspect.getsource(Primitives.hold_key)
chk("inj.hold" in src, "hold_key 调用 inj.hold (内部 down->sleep->up, 抬起在 finally)")

print(f"\nBUFF5 TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)