# -*- coding: utf-8 -*-
"""V4/03 §5/§6 MOT 自检（不碰采集卡/KMBOX）"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.mob_tracker import MobTracker  # noqa: E402

BAD = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        BAD.append(msg)


def det(x, y, name="mob", w=40, h=40, **kw):
    d = {"name": name, "x": x, "y": y, "w": w, "h": h, "conf": 0.9}
    d.update(kw)
    return d


def main():
    print("① 新目标 -> track_id，重复 scan_id 不重复计数")
    tr = MobTracker(tracker_buffer_time_s=0.5, max_full_scan_misses=3)
    tr.update([det(100, 100)], now=10.0, scan_id=1)
    chk(len(tr.tracks) == 1 and tr.tracks[0].track_id == 1,
        f"首次目标 track_id={tr.tracks[0].track_id if tr.tracks else None}")
    tr.update([det(100, 100)], now=10.0, scan_id=1)
    chk(tr.tracks[0].hits == 1, f"同一 scan_id 不重复 hits (hits={tr.tracks[0].hits})")
    tr.update([det(120, 100)], now=10.1, scan_id=2)
    chk(tr.tracks[0].track_id == 1 and tr.tracks[0].vx > 0,
        f"同目标关联并估计 vx={tr.tracks[0].vx:.2f}")
    chk(tr.tracks[0].hits == 2, "关联后 hits 递增")

    print("② 漏扫宽限：max_full_scan_misses 内保留，第 3 次回收")
    tr2 = MobTracker(tracker_buffer_time_s=1.0, max_full_scan_misses=3)
    tr2.update([det(100, 100)], now=10.0, scan_id=1)
    tr2.update([], now=10.1, scan_id=2)
    chk(len(tr2.tracks) == 1 and
        tr2.tracks[0].consecutive_full_scan_misses == 1, "漏扫1帧仍保留")
    tr2.update([], now=10.2, scan_id=3)
    chk(len(tr2.tracks) == 1, "漏扫2帧仍保留")
    tr2.update([], now=10.3, scan_id=4)
    chk(len(tr2.tracks) == 0, "漏扫3帧回收")

    print("③ 攻击新鲜度：真实命中 500ms 硬超时，不被 carry 刷新")
    tr3 = MobTracker(tracker_buffer_time_s=2.0, max_full_scan_misses=3)
    tr3.update([det(100, 100)], now=20.0, scan_id=1)
    tr3.update([det(100, 100, _carry_n=1)], now=20.4, scan_id=2)
    s = tr3.tracks[0]
    chk(s.last_update_ts <= 20.0001,
        f"carry 不刷新 last_update_ts (={s.last_update_ts:.3f})")
    chk(s.is_fresh_attack_observation(now=20.55) is False,
        "超过 500ms 后不允许攻击")
    tr3.update([det(100, 100)], now=20.6, scan_id=3)
    chk(tr3.tracks[0].is_fresh_attack_observation(now=20.61),
        "重新真实命中后恢复新鲜")

    print("④ 多目标交叉/交换顺序不串 ID")
    tr4 = MobTracker(tracker_buffer_time_s=1.0, max_full_scan_misses=3)
    tr4.update([det(100, 100, "a"), det(400, 100, "b")], now=30.0, scan_id=1)
    tr4.update([det(405, 100, "b"), det(105, 100, "a")], now=30.1, scan_id=2)
    ids = {t.name: t.track_id for t in tr4.tracks}
    chk(ids.get("a") == 1 and ids.get("b") == 2, f"ID 保持: {ids}")

    print("⑤ 速度外推/阻尼，不刷新真实命中时间")
    tr5 = MobTracker(tracker_buffer_time_s=1.0, max_full_scan_misses=3)
    tr5.update([det(100, 100)], now=40.0, scan_id=1)
    tr5.update([det(140, 100)], now=40.1, scan_id=2)
    old_update = tr5.tracks[0].last_update_ts
    old_x = tr5.tracks[0].cx
    tr5._predict_all(40.3)
    chk(tr5.tracks[0].cx > old_x, "空帧预测向前移动")
    chk(tr5.tracks[0].last_update_ts == old_update,
        "预测不刷新 last_update_ts")

    if BAD:
        print(f"\nMOT TRACKER FAIL ({len(BAD)})")
        return 1
    print("\nMOT TRACKER PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
