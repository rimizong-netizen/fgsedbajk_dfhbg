# -*- coding: utf-8 -*-
"""P5: CombatController 接入 MobTracker/TargetSelector 的最小集成自检。"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from combat.controller import CombatController  # noqa: E402

BAD = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        BAD.append(msg)


class _Inj:
    pass


def main():
    cfg = {
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
        "features": {},
        "mob": {
            "mob_tracker_enabled": True,
            "route_first_attack": True,
            "target_acquire_frames": 1,
            "target_lost_frames": 3,
            "tracker_buffer_time_s": 0.5,
            "target_max_scan_misses": 3,
            "tracker_hold_ms": 150,
        },
    }
    cc = CombatController(cfg, _Inj(), None, random.Random(0))
    cc._center_coords = False
    cc.engage, cc.band_y = 170.0, 80.0
    m = {"x": 120, "y": 90, "w": 30, "h": 30, "name": "m", "conf": 0.9}
    cc._commit_mobs_scan([m], (100, 100))
    s = cc.target_snapshot()
    chk(cc.tracker_enabled and s["status"] == "locked"
        and s["actionable"] is True
        and s["target"] and s["target"].get("track_id") == 1,
        f"首扫由 tracker 选中 track_id=1: {s['status']}")
    for i in (1, 2):
        cc._commit_mobs_scan([], (100, 100))
        s = cc.target_snapshot()
        chk(s["status"] == "locked" and s["actionable"] is True,
            f"漏扫{i}仍在 500ms/3帧缓冲内保持目标")
    cc._commit_mobs_scan([], (100, 100))
    s = cc.target_snapshot()
    chk(s["status"] == "searching" and s["actionable"] is False
        and s["target"] is None,
        f"第3次漏扫回收目标: {s['status']}")
    if BAD:
        print(f"\nCONTROLLER TRACKER FAIL ({len(BAD)})")
        return 1
    print("\nCONTROLLER TRACKER PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
