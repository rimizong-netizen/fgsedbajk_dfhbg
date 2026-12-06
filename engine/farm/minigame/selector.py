"""真假图形判别 v2：**每局自标定、只用相对量**，不依赖任何录像/绝对像素阈值

依据游戏自身规则（弹窗原文）：
    "移动鼠标，放置在**逐渐透明且移动**的图形上"
    每局 N 个图形里只有 1 个是"真"（会动 / 会变透明），其余是静止诱饵。

所以判别必须是**同一帧内候选之间的相对排名**，而不是"位移>4px"这种绝对阈值：
  · motion_norm  = 位移 / 框尺寸  （尺度无关：大图形走同样像素不算快）
  · fade_norm    = 亮度下降速率 / 初始亮度（尺度无关）
  · score        = 0.6*rank(motion_norm) + 0.4*rank(fade_norm)   ← 秩相关，天然自标定
  · 真目标 = argmax(score)，并要求连续 hold_frames 帧保持第一（防抖）
  · 假目标 = motion_norm 与 fade_norm 都 ≤ 当帧最大值的 decoy_ratio（相对比例，不是绝对值）
  · 未证明 = 其余（UI 画灰，不参与跟随）

约束：每局只允许一个"真"（argmax），不再有"看谁 conf 高就跟谁"。
"""
import math
import time

DEFAULTS = {
    "hold_frames": 3,          # 连续这么多帧保持第一才切换跟随目标
    "decoy_ratio": 0.25,       # 相对当帧最大值 <= 25% 视为"没动/没变透明"（比例，非像素）
    "match_dist_ratio": 1.4,   # 帧间关联距离上限 = 1.4 * 框尺寸（含速度外推）
    "ttl_ratio": 1.5,          # 轨迹失联时间上限 = ttl_ratio 秒
    "smooth_alpha": 0.4,       # 特征 EMA
    "w_motion": 0.6,           # 运动权重
    "w_fade": 0.4,             # 透明度权重
    "fade_window": 6,          # 亮度斜率窗口（帧）
}


class _Track:
    __slots__ = ("id", "cx", "cy", "w", "h", "conf", "first_seen", "seen",
                 "prev", "motion_norm", "fade_norm", "bright_hist", "decoy",
                 "frames", "last_score", "rank", "total_move", "total_time")

    def __init__(self, tid, cx, cy, w, h, conf, now):
        self.id = tid
        self.cx, self.cy, self.w, self.h = cx, cy, w, h
        self.conf = conf
        self.first_seen = now
        self.seen = now
        self.prev = (cx, cy)
        self.motion_norm = 0.0
        self.fade_norm = 0.0
        self.bright_hist = []
        self.decoy = False
        self.frames = 1
        self.last_score = 0.0
        self.rank = 0
        self.total_move = 0.0
        self.total_time = 0.0


class CandidateSelector:
    """每局自标定的真/假判别器（只用相对秩，不含绝对像素阈值）"""

    def __init__(self, cfg: dict | None = None, log=print, now=None):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.cfg = c
        self.log = log
        self._now = now or time.monotonic
        self.tracks: list[_Track] = []
        self._next_id = 1
        self._target_id = None
        self._lead_count = 0
        self.stats = {"frames": 0, "candidates": 0, "decoy": 0, "switches": 0,
                      "no_target": 0}

    # ------------------------------------------------------------------ 内部
    def _size(self, t):
        return max(4.0, 0.5 * (t.w + t.h))

    def _brightness(self, frame, cx, cy, w, h):
        try:
            import numpy as np
            x0 = max(0, int(cx - w / 2)); y0 = max(0, int(cy - h / 2))
            x1 = min(frame.shape[1], int(cx + w / 2)); y1 = min(frame.shape[0], int(cy + h / 2))
            if x1 - x0 < 4 or y1 - y0 < 4:
                return None
            patch = frame[y0:y1, x0:x1]
            if patch.ndim == 3:
                patch = patch.mean(axis=2)
            return float(np.mean(patch))
        except Exception:                          # noqa: BLE001
            return None

    def _match_all(self, dets):
        """全局贪心一对一配对：返回 {检出序号: 轨迹}"""
        pairs = []
        for di, d in enumerate(dets):
            for t in self.tracks:
                # 用上一帧速度外推的预测位置做关联（快速移动也能接上）
                px, py = t.cx, t.cy
                if t.frames >= 2 and t.total_time > 0:
                    vx = (t.cx - t.prev[0]) / max(1e-3, t.total_time / max(1, t.frames - 1))
                    vy = (t.cy - t.prev[1]) / max(1e-3, t.total_time / max(1, t.frames - 1))
                    px, py = t.cx + vx * 0.033, t.cy + vy * 0.033
                dist = math.hypot(d["cx"] - px, d["cy"] - py)
                limit = self.cfg["match_dist_ratio"] * self._size(t)
                if dist <= limit:
                    pairs.append((dist / max(1.0, limit), di, t.id, t))
        pairs.sort(key=lambda p: p[0])
        used_d, used_t, out = set(), set(), {}
        for _r, di, tid, t in pairs:
            if di in used_d or tid in used_t:
                continue
            used_d.add(di)
            used_t.add(tid)
            out[di] = t
        return out

    @staticmethod
    def _ranks(values):
        """把一组数转成 0..1 的秩（并列取平均），纯相对量"""
        n = len(values)
        if n == 0:
            return []
        if n == 1:
            return [1.0]
        order = sorted(range(n), key=lambda i: values[i])
        out = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and values[order[j + 1]] == values[order[i]]:
                j += 1
            avg = (i + j) / 2.0 / (n - 1)
            for k in range(i, j + 1):
                out[order[k]] = avg
            i = j + 1
        return out

    # ------------------------------------------------------------------ 主入口
    def update(self, dets, frame=None):
        """返回 (relabeled_dets, target)。target = 本帧判定的真目标（每局唯一）"""
        now = self._now()
        cfg = self.cfg
        self.stats["frames"] += 1
        self.stats["candidates"] += len(dets)
        live = []
        matched = self._match_all(dets)

        for di, d in enumerate(dets):
            cx, cy = float(d.get("cx") or 0), float(d.get("cy") or 0)
            w, h = float(d.get("w") or 0), float(d.get("h") or 0)
            conf = float(d.get("conf") or 0)
            t = matched.get(di)
            if t is None:
                t = _Track(self._next_id, cx, cy, w, h, conf, now)
                self._next_id += 1
                self.tracks.append(t)
            else:
                dt = max(1e-3, now - t.seen)
                step = math.hypot(cx - t.prev[0], cy - t.prev[1])
                t.total_move += step / self._size(t)     # 尺度无关：移动了几个"框身"
                t.total_time += dt
                t.motion_norm = t.total_move / max(0.2, t.total_time)
                t.prev = (t.cx, t.cy)
                t.cx, t.cy, t.w, t.h = cx, cy, w, h
                t.conf = max(conf, t.conf * 0.9)
                t.frames += 1
                t.seen = now
            live.append((d, t))

            if frame is not None:
                b = self._brightness(frame, cx, cy, w, h)
                if b is not None:
                    t.bright_hist.append(b)
                    if len(t.bright_hist) > cfg["fade_window"]:
                        t.bright_hist.pop(0)
                    if len(t.bright_hist) >= 3:
                        first, last = t.bright_hist[0], t.bright_hist[-1]
                        base = max(20.0, first)
                        # 变透明 = 亮度下降；归一化成"每秒下降比例"
                        t.fade_norm = max(0.0, (first - last) / base)

        # 清理过期
        ttl = cfg["ttl_ratio"]
        self.tracks = [t for t in self.tracks if (now - t.seen) <= ttl]

        if not live:
            self.stats["no_target"] += 1
            return [], None

        # ---- 同帧内相对排名（自标定核心）----
        motions = [t.motion_norm for _d, t in live]
        fades = [t.fade_norm for _d, t in live]
        rm = self._ranks(motions)
        rf = self._ranks(fades)
        max_m = max(motions) if motions else 0.0
        max_f = max(fades) if fades else 0.0

        for i, (_d, t) in enumerate(live):
            t.last_score = cfg["w_motion"] * rm[i] + cfg["w_fade"] * rf[i]
            t.rank = i

        # 假目标：两项都远低于当帧峰值（相对比例）
        for _d, t in live:
            quiet_m = t.motion_norm <= max_m * cfg["decoy_ratio"]
            quiet_f = t.fade_norm <= max_f * cfg["decoy_ratio"]
            t.decoy = bool(quiet_m and quiet_f and max_m > 0)

        # 真目标：唯一 argmax + 保持 hold_frames 帧（抖动迟滞）
        best = max(live, key=lambda p: p[1].last_score)[1]
        live_ids = {t.id for _d, t in live}
        if self._target_id not in live_ids:          # 原目标不在了 -> 立刻重选
            self._target_id = None
            self._lead_count = 0
        if self._target_id == best.id:
            self._lead_count = 0                     # 还是它 -> 计数清零
        else:
            self._lead_count += 1                    # 有更强的候选，累计"挑战者"帧数
            if self._target_id is None or self._lead_count >= cfg["hold_frames"]:
                if self._target_id is not None:
                    self.stats["switches"] += 1
                self._target_id = best.id
                self._lead_count = 0
        target = next((t for _d, t in live if t.id == self._target_id), best)

        out = []
        for d, t in live:
            dd = dict(d)
            dd["track_id"] = t.id
            dd["motion_norm"] = round(t.motion_norm, 3)
            dd["fade_norm"] = round(t.fade_norm, 3)
            dd["score"] = round(t.last_score, 3)
            if t is target:
                dd["kind"] = "true_shape"
            elif t.decoy:
                dd["kind"] = "false_shape"
                dd["proven_decoy"] = True
                self.stats["decoy"] += 1
            else:
                dd["kind"] = "unknown"
            out.append(dd)
        return out, target

    def reset(self) -> None:
        self.tracks = []
        self._target_id = None
        self._lead_count = 0