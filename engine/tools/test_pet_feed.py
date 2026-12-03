# -*- coding: utf-8 -*-
"""回归: 宠物自动喂食

覆盖: features 开关、按键名、按键时长、间隔、暂停/门禁时不喂、无开关时不喂。
"""
import os
import sys
import time
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop          # noqa: E402
from core.pause import PauseHolders      # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


class _Prim:
    """假注入层: 记录 key_tap 的 (键, 时长)"""

    def __init__(self):
        self.taps = []

    def key_tap(self, name, ms=90.0):
        self.taps.append((name, float(ms)))
        return True

    # FarmLoop 其它线程可能碰到的接口
    def _pass(self):
        return True


class _Inj:
    keys = {}

    def tap(self, *a, **k):
        return True

    def key_down(self, *a, **k):
        return True

    def key_up(self, *a, **k):
        return True

    def click(self, *a, **k):
        return True

    def move(self, *a, **k):
        return True


class _Cap:
    fps_ema = 30.0

    def latest(self):
        return None, 0, time.monotonic()


def make_loop(pet_cfg, feat=True, interval=0.3):
    cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
    cfg.setdefault("features", {})["pet"] = feat
    cfg["pet"] = dict(cfg.get("pet") or {})
    cfg["pet"].update(pet_cfg)
    cfg["pet"]["interval_s"] = interval
    loop = FarmLoop(_Inj(), _Cap(), None, cfg)
    prim = _Prim()
    loop.prim = prim                 # 换掉真注入
    loop.st = {"gate": True}
    loop.holds.resume_all()          # FarmLoop 构造时会 pause("gate"), 这里模拟门禁已通过
    return loop, prim


print("=== 1) 关着就不喂 ===")
loop, prim = make_loop({"key": "NUM8", "hold_ms": 120}, feat=False)
# 直接跑一次循环体 (把 _pet_stop 设成已置位 -> 循环体一次就退出)
loop._pet_stop.set()
loop._pet_loop()
chk(not prim.taps, f"features.pet=False -> 0 次按键 ({prim.taps})")

print("=== 2) 开着: 立刻喂一次, 用配置的键和时长 ===")
loop, prim = make_loop({"key": "NUM8", "hold_ms": 150}, feat=True, interval=0.3)
loop._pet_next = 0.0
import threading
loop._pet_stop.clear()
th = threading.Thread(target=loop._pet_loop, daemon=True)
th.start()
time.sleep(0.5)
loop._pet_stop.set()
th.join(timeout=2.0)
chk(len(prim.taps) >= 1, f"至少喂了 1 次 ({len(prim.taps)} 次)")
chk(all(t[0] == "NUM8" for t in prim.taps), f"键位都是 NUM8 ({prim.taps[:3]})")
chk(all(30 <= t[1] <= 2000 for t in prim.taps),
    f"时长在允许范围 ({[t[1] for t in prim.taps][:3]})")
chk(loop.stats.get("pet", 0) >= 1, f"计数器 pet={loop.stats.get('pet')}")
chk(len(prim.taps) <= 4, f"0.5s 内不会刷屏 ({len(prim.taps)} 次)")

print("=== 3) 暂停 / 门禁关闭 -> 不喂 ===")
for reason, st in (("暂停", {"gate": True}), ("门禁", {"gate": False})):
    loop, prim = make_loop({"key": "NUM8", "hold_ms": 120}, feat=True)
    loop._pet_next = 0.0
    loop.st = st
    if reason == "暂停":
        loop.holds = PauseHolders()
        loop.holds.pause("user", 5.0)
    loop._pet_stop.clear()
    th = threading.Thread(target=loop._pet_loop, daemon=True)
    th.start()
    time.sleep(0.4)
    loop._pet_stop.set()
    th.join(timeout=2.0)
    chk(not prim.taps, f"{reason} 时不喂 ({prim.taps})")

print("=== 4) 键位留空 -> 用 keybinds 的 pet 键 (名字透传) ===")
loop, prim = make_loop({"key": "", "hold_ms": 100}, feat=True)
chk(loop._pet_key() == "pet", f"空键 -> {loop._pet_key()}")

print("=== 5) 参数越界被夹紧 ===")
loop, _p = make_loop({"key": "NUM8", "hold_ms": 5, "interval_s": 0.1}, feat=True)
hold, iv, jit = loop._pet_params()
chk(hold >= 30, f"按键时长下限 30ms (实际 {hold})")
chk(iv >= 5, f"间隔下限 5s (实际 {iv})")

print("=== 6) 配置段能被读到 (界面保存用的就是这段) ===")
cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
pet = cfg.get("pet") or {}
for k in ("key", "hold_ms", "interval_s", "jitter_s"):
    chk(k in pet, f"pet.{k} 存在 ({pet.get(k)!r})")
chk("pet" in (cfg.get("features") or {}), "features.pet 存在")
kb = yaml.safe_load(open("config/keybinds.yaml", encoding="utf-8"))
chk("pet" in kb, f"keybinds.pet 存在 ({kb.get('pet')})")

print(f"\nPET FEED TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)