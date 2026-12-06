"""真假图形判别（对齐 UM 的 shape_candidates 语义）

UM 的做法（从 session JSON 反推）：
    shape_candidates = [{box, conf, ratio, selected, motion_support, track_id, is_proven_decoy}]
    · 模型只给"是不是图形"（单类 camo_target）
    · 真假由**时序**决定：
        - motion_support：这条轨迹累计动了多少（UM 里假目标恒为 0.001）
        - is_proven_decoy：连续多帧不动 -> 证明是假目标
        - ratio：框的长宽/尺寸比，用来过滤异常框
        - shape_mode: ACQUIRE -> TRACK（锁到会动的那个才开始跟随）

本模块就是这套东西的最小实现：
    sel = CandidateSelector(cfg, now=..., log=...)
    out = sel.update(dets, frame)      # 返回 (标注过 kind 的 dets, 选中的真目标)
"""
import math
import time

DEFAULTS = {
    "decoy_min_frames": 8,      # 同一候选观察这么多帧后才敢判假
    "decoy_motion_px": 4.0,     # 累计位移小于它 -> 视为不动
    "match_dist_px": 90.0,      # 帧间关联的最大中心距离
    "ttl_ms": 900,              # 轨迹失联多久后丢弃
    "conf_alpha": 0.35,         # 置信度 EMA
    "ratio_min": 0.35,          # 长宽比允许范围（min(w,h)/max(w,h)）
    "transparent_eps": 2.0,     # 亮度下降超过它算"正在变透明"（相当于动了）
    "prefer_motion": True,      # 选目标时优先"动得多"的
}


class _Track:
    __slots__ = ("id", "cx", "cy", "w", "h", "conf", "frames", "motion",
                 "born", "seen", "brightness", "bright_trend", "decoy")

    def __init__(self, tid, cx, cy, w, h, conf, now):
        self.id = tid
        self.cx, self.cy, self.w, self.h = cx, cy, w, h
        self.conf = conf
        self.frames = 1
        self.motion = 0.0
        self.born = now
        self.seen = now
        self.brightness = None
        self.bright_trend = 0.0
        self.decoy = False


class CandidateSelector:
    def __init__(self, cfg: dict | None = None, log=print, now=None):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.cfg = c
        self.log = log
        self._now = now or time.monotonic
        self.tracks: list[_Track] = []
        self._next_id = 1
        self.stats = {"seen": 0, "decoy": 0, "selected": 0, "dropped": 0,
                      "transparent": 0}

    # ------------------------------------------------------------------
    def _brightness(self, frame, cx, cy, w, h):
        try:
            import numpy as np
            x0 = max(0, int(cx - w / 2))
            y0 = max(0, int(cy - h / 2))
            x1 = min(frame.shape[1], int(cx + w / 2))
            y1 = min(frame.shape[0], int(cy + h / 2))
            if x1 - x0 < 4 or y1 - y0 < 4:
                return None
            patch = frame[y0:y1, x0:x1]
            if patch.ndim == 3:
                patch = patch.mean(axis=2)
            return float(np.mean(patch))
        except Exception:                          # noqa: BLE001
            return None

    def _associate(self, d, now):
        best, best_d = None, self.cfg["match_dist_px"]
        for t in self.tracks:
            dist = math.hypot(d["cx"] - t.cx, d["cy"] - t.cy)
            if dist < best_d:
                best, best_d = t, dist
                if dist < 1e-6:
                    pass
        return best, best_d

    # ------------------------------------------------------------------
    def update(self, dets, frame=None):
        """返回 (relabeled_dets, target)；target 为选中的真目标 dict 或 None"""
        now = self._now()
        cfg = self.cfg
        self.stats["seen"] += len(dets)
        keep = []

        for d in dets:
            cx, cy = float(d.get("cx") or 0), float(d.get("cy") or 0)
            w, h = float(d.get("w") or 0), float(d.get("h") or 0)
            conf = float(d.get("conf") or 0)
            ratio = (min(w, h) / max(1.0, max(w, h))) if w and h else 0.0
            if w and h and ratio < cfg["ratio_min"]:
                continue                                   # 形状太扁，丢
            t, dist = self._associate(d, now)
            if t is None:
                t = _Track(self._next_id, cx, cy, w, h, conf, now)
                self._next_id += 1
                self.tracks.append(t)
            else:
                t.motion += math.hypot(cx - t.cx, cy - t.cy)
                t.conf = (1 - cfg["conf_alpha"]) * t.conf + cfg["conf_alpha"] * conf
                t.cx, t.cy, t.w, t.h = cx, cy, w, h
                t.frames += 1
                t.seen = now
            keep.append((d, t, ratio))

            # 亮度趋势（透明度）：真图形会逐渐变透明 -> 亮度下降
            if frame is not None:
                b = self._brightness(frame, cx, cy, w, h)
                if b is not None:
                    if t.brightness is None:
                        t.brightness = b
                    else:
                        delta = b - t.brightness
                        t.bright_trend = 0.6 * t.bright_trend + 0.4 * (-delta)
                        t.brightness = 0.7 * t.brightness + 0.3 * b

        # 判假：观察够多帧，几乎不动，也没在变透明
        for t in self.tracks:
            if t.decoy:
                continue
            if (t.frames >= cfg["decoy_min_frames"]
                    and t.motion < cfg["decoy_motion_px"]
                    and t.bright_trend < cfg["transparent_eps"]):
                t.decoy = True
                self.stats["decoy"] += 1

        # 清理过期轨迹
        ttl = cfg["ttl_ms"] / 1000.0
        before = len(self.tracks)
        self.tracks = [t for t in self.tracks if (now - t.seen) <= ttl]
        self.stats["dropped"] += before - len(self.tracks)

        # 选目标：不假 + 动得最多（同分看 conf）
        cands = [t for _d, t, _r in keep if not t.decoy]
        target = None
        if cands:
            if cfg["prefer_motion"]:
                cands.sort(key=lambda t: (t.motion * t.bright_trend, t.conf), reverse=True)
            else:
                cands.sort(key=lambda t: t.conf, reverse=True)
            target = cands[0]

        # 重标 kind：选中=真，已判假=假，其余保持原样（原模型只有一类）
        out = []
        for d, t, _r in keep:
            dd = dict(d)
            if t is target:
                dd["kind"] = "true_shape"
                dd["track_id"] = t.id
                dd["motion"] = round(t.motion, 2)
                dd["bright_trend"] = round(t.bright_trend, 2)
            elif t.decoy:
                dd["kind"] = "false_shape"
                dd["track_id"] = t.id
                dd["proven_decoy"] = True
            else:
                dd["track_id"] = t.id
                dd["motion"] = round(t.motion, 2)
            out.append(dd)
        if target is not None:
            self.stats["selected"] += 1
            if target.bright_trend >= self.cfg["transparent_eps"]:
                self.stats["transparent"] += 1
        return out, target

    def reset(self) -> None:
        self.tracks = []