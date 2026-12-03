# -*- coding: utf-8 -*-
"""安全守卫 (复刻麦嘟嘟 assets/captcha + hpbar_templates)

- 验证码弹出 (captcha_prompt_*) -> 立即停手 (fail-safe)
- 死亡/残血红条 (hpbar_state_1_dead / hpbar_state_2_last_hit) -> 停手

用法: SafetyWatch(cfg).check(frame) -> None | 'captcha' | 'dead' | 'last_hit'
"""
from __future__ import annotations

import cv2

from vision.autosell import TemplateMatcher


class SafetyWatch:
    def __init__(self, cfg: dict = None, root="vision/templates"):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.thr = float(cfg.get("threshold", 0.8))
        # 全图匹配的代价 ≈ 位置数 x 模板像素数: 验证码模板 548x360/477x306 直接全图
        # 匹配实测 **278ms/次**, 而它每 0.5s 跑一次 -> 主循环视觉段被吃满 (实测
        # 日志 vis=8~10s/10s, loop 掉到 1Hz, 角色"越走越卡直到不动")。
        # 缩小再匹配: 代价按面积平方下降 (2 -> ~1/16), 置信度基本不变。
        # 觉得验证码偶尔漏检 -> 把 safety_watch.downscale 调回 1。
        self.downscale = max(1.0, float(cfg.get("downscale", 2.0) or 2.0))
        _sc = 1.0 / self.downscale
        self.m_captcha = TemplateMatcher(root, ("captcha",), scale=_sc)
        self.m_hpbar = TemplateMatcher(root, ("hpbar",), scale=_sc)
        self.stats = {"captcha": 0, "dead": 0, "last_hit": 0}

    def ready(self) -> bool:
        return bool(self.m_captcha.keys() or self.m_hpbar.keys())

    def check(self, frame) -> str | None:
        if not self.enabled or frame is None:
            return None
        # 一次灰度 + 一次缩放, 全部模板复用 (旧写法每个 key 都 cvtColor 一遍全图)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self.downscale != 1.0:
            gray = cv2.resize(gray, None, fx=1.0 / self.downscale,
                              fy=1.0 / self.downscale,
                              interpolation=cv2.INTER_AREA)
        for k in self.m_captcha.keys():
            if self.m_captcha.find(None, k, self.thr, gray=gray):
                self.stats["captcha"] += 1
                return "captcha"
        for k in self.m_hpbar.keys():
            if self.m_hpbar.find(None, k, self.thr, gray=gray):
                tag = "dead" if "dead" in k else "last_hit"
                self.stats[tag] += 1
                return tag
        return None
