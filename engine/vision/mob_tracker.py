# -*- coding: utf-8 -*-
"""V4/03 §5 多目标时序追踪（TrackedMob / MobTracker）。

检测器只负责给候选框；本模块在完整扫描批次之间按中心距离/IoU 关联，
维护 track_id、速度外推、EMA 平滑、last_update_ts / last_track_ts 和
连续漏扫次数。攻击新鲜度由真实命中时间决定，运动外推不刷新真实命中时间。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field


def _center(d):
    if "cx" in d and "cy" in d:
        return float(d["cx"]), float(d["cy"])
    x = float(d.get("x", 0.0))
    y = float(d.get("y", 0.0))
    w = float(d.get("w", d.get("width", 1.0)) or 1.0)
    h = float(d.get("h", d.get("height", 1.0)) or 1.0)
    return x + w / 2.0, y + h / 2.0


def _wh(d):
    return (float(d.get("w", d.get("width", 1.0)) or 1.0),
            float(d.get("h", d.get("height", 1.0)) or 1.0))


def _iou(a, b):
    ax0, ay0 = a.cx - a.w / 2.0, a.cy - a.h / 2.0
    ax1, ay1 = a.cx + a.w / 2.0, a.cy + a.h / 2.0
    bx0, by0, bw, bh = b
    bx1, by1 = bx0 + bw, by0 + bh
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    union = a.w * a.h + bw * bh - inter
    return inter / union if union > 1e-6 else 0.0


@dataclass
class TrackedMob:
    track_id: int
    name: str
    cx: float
    cy: float
    w: float
    h: float
    score: float
    vx: float = 0.0
    vy: float = 0.0
    hits: int = 1
    time_since_update_sec: float = 0.0
    last_update_ts: float = field(default_factory=time.monotonic)
    last_track_ts: float = field(default_factory=time.monotonic)
    consecutive_full_scan_misses: int = 0
    attack_observation_hard_timeout_sec: float = 0.50
    attack_observation_hard_timeout_enabled: bool = True

    @property
    def bbox(self):
        return (int(round(self.cx - self.w / 2.0)),
                int(round(self.cy - self.h / 2.0)),
                int(round(self.w)), int(round(self.h)))

    def predict(self, dt_sec, now=None):
        """03 §5.1: 阻尼惯性外推；只刷新 last_track_ts，不刷新 last_update_ts。"""
        dt = max(0.0, float(dt_sec))
        if dt > 0:
            decay = max(0.2, 1.0 - dt * 3.0)
            self.cx += self.vx * dt * 60.0 * decay
            self.cy += self.vy * dt * 60.0 * decay
        self.time_since_update_sec += dt
        if now is not None:
            self.last_track_ts = max(self.last_track_ts, float(now))
        return self

    def update(self, det, current_ts, *, real=True):
        """03 §5.2: 关联后 EMA 平滑；只有 real 命中刷新 last_update_ts。"""
        now = float(current_ts)
        ncx, ncy = _center(det)
        nw, nh = _wh(det)
        dt = max(0.005, now - self.last_update_ts)
        ivx = (ncx - self.cx) / (dt * 60.0)
        ivy = (ncy - self.cy) / (dt * 60.0)
        self.vx = 0.35 * self.vx + 0.65 * ivx
        self.vy = 0.35 * self.vy + 0.65 * ivy
        self.cx = 0.75 * ncx + 0.25 * self.cx
        self.cy = 0.75 * ncy + 0.25 * self.cy
        self.w = 0.7 * nw + 0.3 * self.w
        self.h = 0.7 * nh + 0.3 * self.h
        self.score = float(det.get("conf", det.get("score", self.score)))
        self.hits += 1
        self.time_since_update_sec = 0.0
        self.last_track_ts = max(self.last_track_ts, now)
        if real:
            self.last_update_ts = max(self.last_update_ts, now)
            self.consecutive_full_scan_misses = 0
        return self

    def is_fresh_attack_observation(self, now=None, max_age=0.50,
                                     max_misses=20):
        """03 §6.2: 攻击新鲜度硬门控（真实命中时间 + miss 计数）。"""
        now = time.monotonic() if now is None else float(now)
        age = now - float(self.last_update_ts)
        if age > float(max_age):
            return False
        return int(self.consecutive_full_scan_misses) <= int(max_misses)

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else float(now)
        x, y, w, h = self.bbox
        return {
            "track_id": int(self.track_id), "name": str(self.name),
            "bbox": (x, y, w, h), "cx": float(self.cx), "cy": float(self.cy),
            "x": float(self.cx - self.w / 2.0),
            "y": float(self.cy - self.h / 2.0),
            "w": float(self.w), "h": float(self.h),
            "conf": float(self.score), "score": float(self.score),
            "vx": float(self.vx), "vy": float(self.vy), "hits": int(self.hits),
            "last_update_ts": float(self.last_update_ts),
            "last_track_ts": float(self.last_track_ts),
            "time_since_update_sec": float(self.time_since_update_sec),
            "consecutive_full_scan_misses": int(
                self.consecutive_full_scan_misses),
            "fresh": bool(self.is_fresh_attack_observation(now)),
            "age_s": float(max(0.0, now - self.last_update_ts)),
        }


class MobTracker:
    """贪心关联 + EMA/速度外推的轻量 MOT 内核。"""

    def __init__(self, *, match_radius_px=65.0, tracker_buffer_time_s=0.5,
                 max_full_scan_misses=3, max_tracks=64,
                 attack_observation_max_age_s=0.50,
                 attack_observation_max_misses=20,
                 iou_weight=20.0):
        self.match_radius_px = float(match_radius_px)
        self.tracker_buffer_time_s = float(tracker_buffer_time_s)
        self.max_full_scan_misses = max(1, int(max_full_scan_misses))
        self.max_tracks = max(1, int(max_tracks))
        self.attack_observation_max_age_s = float(
            attack_observation_max_age_s)
        self.attack_observation_max_misses = int(
            attack_observation_max_misses)
        self.iou_weight = float(iou_weight)
        self.tracks = []
        self._next_id = 1
        self._last_scan_id = None
        self._last_ts = 0.0

    def reset(self):
        self.tracks = []
        self._last_scan_id = None
        self._last_ts = 0.0

    def _predict_all(self, now):
        if self._last_ts <= 0.0:
            self._last_ts = now
            return
        dt = max(0.0, now - self._last_ts)
        for t in self.tracks:
            t.predict(dt, now=now)
        self._last_ts = now

    def update(self, detections, now=None, scan_id=None, full_scan=True):
        """消费一次检测批次，返回当前 TrackedMob 列表。"""
        now = time.monotonic() if now is None else float(now)
        if scan_id is not None and scan_id == self._last_scan_id:
            return list(self.tracks)
        self._last_scan_id = scan_id
        self._predict_all(now)
        dets = list(detections or [])
        pairs = []
        for ti, t in enumerate(self.tracks):
            for di, d in enumerate(dets):
                name = str(d.get("name") or "")
                if name and t.name and name != t.name:
                    continue
                cx, cy = _center(d)
                dist = math.hypot(cx - t.cx, cy - t.cy)
                if dist > self.match_radius_px:
                    continue
                x = float(d.get("x", cx - _wh(d)[0] / 2.0))
                y = float(d.get("y", cy - _wh(d)[1] / 2.0))
                iou = _iou(t, (x, y, *_wh(d)))
                pairs.append((dist - iou * self.iou_weight, ti, di, dist, iou))
        pairs.sort(key=lambda p: p[0])
        used_t, used_d = set(), set()
        for _cost, ti, di, _dist, _iou_v in pairs:
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti)
            used_d.add(di)
            d = dets[di]
            real = int(d.get("_carry_n", 0) or 0) == 0
            self.tracks[ti].update(d, now, real=real)
        for di, d in enumerate(dets):
            if di in used_d:
                continue
            if int(d.get("_carry_n", 0) or 0) != 0:
                continue                 # carry 不是新真实目标
            if len(self.tracks) >= self.max_tracks:
                break
            cx, cy = _center(d)
            w, h = _wh(d)
            t = TrackedMob(
                track_id=self._next_id, name=str(d.get("name") or ""),
                cx=cx, cy=cy, w=w, h=h,
                score=float(d.get("conf", d.get("score", 0.0))),
                last_update_ts=now, last_track_ts=now)
            self._next_id += 1
            self.tracks.append(t)
            used_t.add(len(self.tracks) - 1)
        if full_scan:
            for t in self.tracks:
                if t.time_since_update_sec > self.tracker_buffer_time_s or \
                        t.consecutive_full_scan_misses >= self.max_full_scan_misses:
                    # below only unmatched tracks are counted; a matched track was
                    # reset above, so it stays.
                    pass
            # increment misses only for tracks that this batch did not update
            for ti, t in enumerate(self.tracks):
                if ti in used_t:
                    continue
                t.consecutive_full_scan_misses += 1
            self.tracks = [
                t for t in self.tracks
                if t.time_since_update_sec <= self.tracker_buffer_time_s
                and t.consecutive_full_scan_misses < self.max_full_scan_misses
            ]
        return list(self.tracks)

    def target_snapshot(self, now=None, fresh_only=False):
        now = time.monotonic() if now is None else float(now)
        rows = []
        for t in self.tracks:
            row = t.snapshot(now)
            row["actionable"] = bool(row["fresh"])
            if fresh_only and not row["fresh"]:
                continue
            rows.append(row)
        return rows
