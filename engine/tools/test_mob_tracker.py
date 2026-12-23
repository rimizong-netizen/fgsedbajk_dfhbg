# -*- coding: utf-8 -*-
"""V4/03 §5/§6 MOT 自检（不碰采集卡/KMBOX）"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.mob_tracker import MobTracker, TargetSelector, MonsterTarget  # noqa: E402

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

    print("⑥ 目标选择：朝向优先/攻击盒过滤/150ms Hold Latch")
    def row(tid, name, cx, cy=100, fresh=True):
        return {"track_id": tid, "name": name, "bbox": (cx - 20, cy - 20, 40, 40),
                "cx": cx, "cy": cy, "score": 0.9, "fresh": fresh,
                "last_update_ts": 100.0, "consecutive_full_scan_misses": 0}
    sel = TargetSelector(hold_s=0.15)
    rows = [row(1, "front", 150), row(2, "behind", 60)]
    got = sel.select(rows, (100, 100), facing="right", now=100.0,
                     in_box=lambda d, p, f: True)
    chk(isinstance(got, MonsterTarget) and got.relative_direction == "right",
        f"朝向一致优先 -> {got.relative_direction if got else None}")
    chk(sel.locked_track_id == 1, f"锁定 track_id={sel.locked_track_id}")
    # 同朝向的两只：距离小者 B=2；先选它，再在 hold 窗口内换顺序也不能切走
    sel2 = TargetSelector(hold_s=0.15)
    rows2 = [row(1, "far", 180), row(2, "near", 110)]
    picked = sel2.select(rows2, (100, 100), "right", now=200.0,
                         in_box=lambda d, p, f: True)
    chk(picked.track_id == 2, f"同朝向按距离选 {picked.track_id}")
    rows2[0]["cx"], rows2[0]["bbox"] = 105, (85, 80, 40, 40)
    rows2[1]["cx"], rows2[1]["bbox"] = 180, (160, 80, 40, 40)
    held = sel2.select(rows2, (100, 100), "right", now=200.05,
                       in_box=lambda d, p, f: True)
    chk(held.track_id == 2, f"Hold Latch 保持旧目标 {held.track_id}")
    after = sel2.select(rows2, (100, 100), "right", now=200.20,
                        in_box=lambda d, p, f: True)
    chk(after.track_id == 1, f"Hold 过期后重新按距离选 {after.track_id}")
    stale = [row(3, "old", 110, fresh=False)]
    chk(sel.select(stale, (100, 100), "right", now=300.0,
                   in_box=lambda d, p, f: True) is None,
        "过期目标不进入索敌")
    boxed = sel.select(rows2, (100, 100), "right", now=400.0,
                       in_box=lambda d, p, f: False)
    chk(boxed is None, "攻击盒外目标不进入索敌")

    if BAD:
        print(f"\nMOT TRACKER FAIL ({len(BAD)})")
        return 1
    print("\nMOT TRACKER PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
