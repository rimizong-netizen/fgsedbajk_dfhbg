# -*- coding: utf-8 -*-
"""P4 任务自动化 task_clicker (复刻麦嘟嘟)

- 模板目录 (默认 vision/templates/task_clicker/):
    npc/       NPC 图标 (点它开始对话)
    dialog/    任务对话框特征图 (出现即代表对话中)
    buttons/   确定/结束对话/下一页/上一页/关闭任务 ...
    target/    步骤目标
- 规则 (farm.yaml task 段 rules): 优先级列表, 每项
    {tpl: 模板名, thr: 阈值, click_offset_x/y, region: [x0,y0,x1,y1],
     double: bool, wait: 秒}
  每 tick 取优先级最高且命中的规则 -> 点击 (kmbox 鼠标) -> 冷却 wait。
- 点击坐标 = 采集帧坐标 (1:1 = A 端屏幕)。
"""
from __future__ import annotations

import time

from vision.autosell import TemplateMatcher


class TaskClicker:
    def __init__(self, cfg: dict, injector,
                 templates_root="vision/templates/task_clicker"):
        self.cfg = cfg or {}
        self.inj = injector
        self.enabled = bool(self.cfg.get("enabled", False))
        self.templates_root = templates_root
        self.dialog_thr = float(self.cfg.get("dialog_threshold", 0.50))
        self.button_thr = float(self.cfg.get("button_threshold", 0.90))
        self.npc_thr = float(self.cfg.get("npc_threshold", 0.82))
        # 素材
        self.m_dialog = TemplateMatcher(templates_root, ("dialog",))
        self.m_buttons = TemplateMatcher(templates_root, ("buttons",))
        self.m_npc = TemplateMatcher(templates_root, ("npc",))
        self.m_target = TemplateMatcher(templates_root, ("target",))
        # 规则 (可配置; 缺省给一套通用规则)
        self.rules = self.cfg.get("rules") or self._default_rules()
        self._last_click = 0.0
        self._cd = float(self.cfg.get("click_cd_s", 0.6))
        self._bring = bool(self.cfg.get("bring_window_front", False))
        self.stats = {"clicks": 0, "phases": 0}

    def _default_rules(self):
        rules = []
        # 高优先: 按钮 (确定/结束对话/下一页)
        for k in self.m_buttons.keys():
            rules.append({"tpl": ("buttons", k), "thr": self.button_thr})
        # 目标
        for k in self.m_target.keys():
            rules.append({"tpl": ("target", k), "thr": self.npc_thr})
        # NPC
        for k in self.m_npc.keys():
            rules.append({"tpl": ("npc", k), "thr": self.npc_thr})
        return rules

    def _matcher(self, group):
        return {"dialog": self.m_dialog, "buttons": self.m_buttons,
                "npc": self.m_npc, "target": self.m_target}[group]

    def ready(self) -> bool:
        return self.enabled and bool(self.rules)

    def tick(self, frame, now: float):
        if not self.enabled or frame is None:
            return None
        if now - self._last_click < self._cd:
            return None
        for r in self.rules:
            tpl = r.get("tpl")
            if not tpl:
                continue
            group, key = tpl
            region = r.get("region")
            hit = self._matcher(group).find(frame, key,
                                            float(r.get("thr", 0.9)), region)
            if hit is None:
                continue
            x = hit[0] + int(r.get("click_offset_x", 0))
            y = hit[1] + int(r.get("click_offset_y", 0))
            self._click(x, y, double=bool(r.get("double", False)))
            self._last_click = now
            self.stats["clicks"] += 1
            self._cd = float(r.get("wait", self.cfg.get("click_cd_s", 0.6)))
            print(f"[task] 点击 {group}/{key} @({x},{y}) conf={hit[2]:.2f}")
            return True
        return None

    def _click(self, x, y, double=False):
        try:
            # 走 Injector.click_at: 修正过的绝对坐标 + 等硬件移动动画跑完再点
            # (直接用 inj.client.click_at 会漏掉 settle 等待 -> 点在半路上)
            self.inj.click_at(int(x), int(y))
            if double:
                time.sleep(0.08)
                self.inj.click_at(int(x), int(y))
            return True
        except Exception:  # noqa: BLE001
            return False
