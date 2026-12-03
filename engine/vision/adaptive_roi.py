# -*- coding: utf-8 -*-
"""自适应 ROI: 读失败会自动把区域"挪"到真正有字的地方 (P2)

移植自枫记 `core/adaptive-roi.ts`（2026-11-23 精读）:
  · 三态: legacy(固定框) -> candidate(收集候选) -> adaptive(锁定学到的框)
  · 固定框连续失败 2 次才进 candidate; 自适应连续失败 3 次退回 legacy
  · 文字候选确认: 窗口 >= 6s (职业 65s), 两次框 IoU >= 0.65, 且
    level/mapName 这类"值必须相同"的字段还要求两次**值完全一致**
  · 确认后取两框的中位矩形; 血条类要 3 个候选且左右沿抖动 < 2%

这里只做"文字区"部分 (我们要挪的是等级/经验数字框)。
"""
from __future__ import annotations

TEXT_CONFIRMATION_WINDOW_MS = 6_000
VALUE_STABLE_WINDOW_MS = 65_000
TEXT_CONFIRMATION_IOU = 0.65
ADAPTED_FAILURE_LIMIT = 3
LEGACY_FAILURE_LIMIT = 2
STABLE_METRICS = ("level", "mapName", "jobName")


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1 = max(ax, bx)
    y1 = max(ay, by)
    x2 = min(ax + aw, bx + bw)
    y2 = min(ay + ah, by + bh)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _median_rect(rects):
    xs = sorted(r[0] for r in rects)
    ys = sorted(r[1] for r in rects)
    x1s = sorted(r[0] + r[2] for r in rects)
    y1s = sorted(r[1] + r[3] for r in rects)
    n = len(rects)
    x = xs[n // 2]
    y = ys[n // 2]
    return (x, y, x1s[n // 2] - x, y1s[n // 2] - y)


class AdaptiveRoi:
    """一个字段的自适应区域跟踪器"""

    def __init__(self, metric, search_rect, window_ms=None):
        self.metric = str(metric)
        self.search = tuple(search_rect)
        self.window = int(window_ms or (
            VALUE_STABLE_WINDOW_MS if self.metric in STABLE_METRICS
            else TEXT_CONFIRMATION_WINDOW_MS))
        self.text_rect = None
        self.candidates = []          # [(rect, key, conf, at)]
        self.legacy_failures = 0
        self.adaptive_failures = 0
        self.last_reason = ""
        self.locked_at = None

    # ---------------------------------------------------------- 状态
    @property
    def mode(self):
        if self.text_rect:
            return "adaptive"
        if self.candidates or self.legacy_failures > 0:
            return "candidate"
        return "legacy"

    def rect(self):
        """当前该用哪个框裁图"""
        return self.text_rect or self.search

    def status(self):
        return {"metric": self.metric, "mode": self.mode,
                "rect": self.rect(), "search": self.search,
                "locked": self.text_rect is not None,
                "legacy_failures": self.legacy_failures,
                "adaptive_failures": self.adaptive_failures,
                "candidates": len(self.candidates),
                "reason": self.last_reason,
                "locked_at": self.locked_at}

    # ---------------------------------------------------------- 反馈
    def mark_legacy_success(self, at):
        if self.text_rect or self.candidates or self.legacy_failures:
            self.last_reason = "legacy-success"
        self.text_rect = None
        self.candidates = []
        self.legacy_failures = 0
        self.adaptive_failures = 0
        self.locked_at = None
        return True

    def mark_legacy_failure(self, at):
        self.legacy_failures += 1
        self.last_reason = "legacy-failed"
        return False

    def mark_adaptive_failure(self, at):
        if not self.text_rect:
            return False
        self.adaptive_failures += 1
        if self.adaptive_failures < ADAPTED_FAILURE_LIMIT:
            return False
        self.text_rect = None
        self.candidates = []
        self.adaptive_failures = 0
        self.legacy_failures = 0
        self.locked_at = None
        self.last_reason = "adaptive-failed"
        return True

    def mark_adaptive_success(self, at):
        self.adaptive_failures = 0

    # ---------------------------------------------------------- 学新框
    def observe(self, rect, key, conf, at):
        """喂一个"刚才在 rect 里读到了值 key"的观察 -> 是否完成锁定"""
        if self.text_rect:
            return False
        if self.legacy_failures < LEGACY_FAILURE_LIMIT:
            return False                    # 固定框还能用, 不急着挪
        rect = tuple(float(v) for v in rect)
        self.candidates = [c for c in self.candidates
                           if at >= c[3] and at - c[3] <= self.window]
        self.candidates.append((rect, key, float(conf), float(at)))
        if len(self.candidates) < 2:
            return False
        prev = None
        for c in reversed(self.candidates[:-1]):
            if self.metric in STABLE_METRICS and c[1] != key:
                continue
            if _iou(c[0], rect) >= TEXT_CONFIRMATION_IOU:
                prev = c
                break
        if prev is None:
            return False
        self.text_rect = _median_rect([prev[0], rect])
        self.candidates = []
        self.adaptive_failures = 0
        self.locked_at = at
        self.last_reason = "adapted"
        return True

    def reset(self):
        self.text_rect = None
        self.candidates = []
        self.legacy_failures = 0
        self.adaptive_failures = 0
        self.locked_at = None
        self.last_reason = ""