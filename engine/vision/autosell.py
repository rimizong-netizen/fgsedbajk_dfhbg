# -*- coding: utf-8 -*-
"""P3 自动卖装 (复刻麦嘟嘟 auto_sell)

- 模板: 商店按钮/Tab/确认/离开 (vision/templates/autosell/) +
  逐件物品模板 (equip/consume/etc 子目录, <itemid>.png)
- 点击: kmbox 鼠标 click_at (采集帧 1:1 = A 端屏幕坐标)
- 配置 (farm.yaml autosell 段): enabled / interval_minutes /
  keep(保留 itemid 列表) / categories / 阈值

本模块只负责"商店已打开后的卖装流程"; 开店由任务/NPC 流程或 open_key 触发。
"""
from __future__ import annotations

import os

import cv2
import numpy as np


def _load_gray(path):
    # Windows 中文路径: cv2.imread 会失败 -> np.fromfile + imdecode
    try:
        buf = np.fromfile(path, dtype=np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    except Exception:  # noqa: BLE001
        return None


class TemplateMatcher:
    """灰度模板匹配 (TM_CCOEFF_NORMED), 返回最佳命中 (x,y,conf) 或 None

    scale<1: 加载时就把模板缩小 (配合调用方把画面也缩小) —— 全图匹配的代价 ≈
      位置数 x 模板像素数, 缩一半就是 1/16 的量级 (实测验证 captcha 类大模板:
      1920x1080 全图 133ms -> 0.5 缩放后 ~8ms)。坐标按 1/scale 还原到全图。
    """

    def __init__(self, root: str, sub=(), scale: float = 1.0):
        self.root = os.path.join(root, *sub)
        self.scale = float(scale or 1.0)
        self.tpls: dict = {}
        if os.path.isdir(self.root):
            for fn in os.listdir(self.root):
                if fn.lower().endswith(".png"):
                    g = _load_gray(os.path.join(self.root, fn))
                    if g is None:
                        continue
                    if self.scale != 1.0:
                        g = cv2.resize(g, None, fx=self.scale, fy=self.scale,
                                       interpolation=cv2.INTER_AREA)
                    if min(g.shape[:2]) >= 4:
                        self.tpls[os.path.splitext(fn)[0]] = g

    def find(self, frame, key, thr=0.9, region=None, gray=None):
        """gray: 调用方已转好(并按 scale 缩过)的灰度图 -> 省掉每 key 一次 cvtColor"""
        tpl = self.tpls.get(key)
        if tpl is None or (frame is None and gray is None):
            return None
        if gray is None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if region is not None:
            x0, y0, x1, y1 = region
            roi = gray[y0:y1, x0:x1]
        else:
            x0 = y0 = 0
            roi = gray
        th, tw = tpl.shape[:2]
        if roi.shape[0] < th or roi.shape[1] < tw:
            return None
        res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(res)
        if mv < thr:
            return None
        inv = 1.0 / self.scale
        return (int((x0 + ml[0] + tw // 2) * inv),
                int((y0 + ml[1] + th // 2) * inv), float(mv))

    def keys(self):
        return list(self.tpls.keys())


class SellAssistant:
    """商店卖装状态机 (无店则空转): DETECT -> TABS -> SCAN -> CONFIRM -> NEXT -> LEAVE"""

    def __init__(self, cfg: dict, injector, templates_root="vision/templates/autosell"):
        self.cfg = cfg or {}
        self.inj = injector
        self.enabled = bool(self.cfg.get("enabled", False))
        self.interval_s = float(self.cfg.get("interval_minutes", 60)) * 60.0
        self.keep = set(str(k) for k in self.cfg.get("keep", []))
        self.sell_thr = float(self.cfg.get("item_threshold", 0.9))
        self.btn_thr = float(self.cfg.get("button_threshold", 0.9))
        self.tabs = self.cfg.get("tabs", ["equip", "consume", "etc"])
        self._root = templates_root
        self.shop = TemplateMatcher(templates_root,
                                    sub=self.cfg.get("shop_sub", ("shop",)))
        self.items = {t: TemplateMatcher(templates_root, sub=(t,))
                      for t in self.tabs}
        self._last = 0.0
        self._t_tab = 0.0
        self._tab_i = 0
        self._page = 0
        self.stats = {"sold": 0, "rounds": 0}

    # ---- 对外 ----
    def ready(self) -> bool:
        return self.enabled and (self.shop.keys()
                                 or any(m.keys() for m in self.items.values()))

    def in_shop(self, frame) -> bool:
        return self.shop.find(frame, "shop_sell_button",
                              self.btn_thr) is not None

    def tick(self, frame, now: float):
        """有店且在售卖周期 -> 执行一轮卖装; 返回 True/False/None"""
        if not self.enabled or frame is None:
            return None
        if not self.in_shop(frame):
            return None
        if now - self._last < self.interval_s:
            return None
        return self._run_round(frame, now)

    def _click(self, x, y):
        try:
            # 走 Injector.click_at (修正过的绝对坐标 + 等硬件移动动画跑完再点)
            return bool(self.inj.click_at(int(x), int(y)))
        except Exception:  # noqa: BLE001
            return False

    def _run_round(self, frame, now) -> bool:
        """遍历各分类 tab, 点掉所有非保留物品, 最后离开商店"""
        sold = 0
        for tab in self.tabs:
            t_btn = self.shop.find(frame, f"shop_tab_{tab}_active", self.btn_thr)
            if t_btn is None:
                t_btn = self.shop.find(frame, f"shop_tab_{tab}_inactive",
                                       self.btn_thr)
            if t_btn is not None:
                self._click(t_btn[0], t_btn[1])
                frame = self._fresh() or frame
            matcher = self.items.get(tab)
            if matcher is None:
                continue
            for key in matcher.keys():
                if key in self.keep:
                    continue
                hit = matcher.find(self._fresh() or frame, key, self.sell_thr)
                while hit is not None and sold < 200:
                    self._click(hit[0], hit[1])
                    self._fresh()
                    cf = self.shop.find(self._fresh() or frame, "confirm",
                                        self.btn_thr)
                    if cf is not None:
                        self._click(cf[0], cf[1])
                    sold += 1
                    self._fresh()
                    hit = matcher.find(self._fresh() or frame, key, self.sell_thr)
        lv = self.shop.find(self._fresh() or frame, "leave_shop", self.btn_thr)
        if lv is not None:
            self._click(lv[0], lv[1])
        self.stats["sold"] += sold
        self.stats["rounds"] += 1
        self._last = now
        print(f"[autosell] 一轮完成: 卖出 {sold} 件 (累计 {self.stats['sold']})")
        return True

    # 由 FarmLoop 注入实时取帧回调 (点击后等 UI 刷新用)
    _fresh_cb = None

    def set_fresh(self, cb):
        self._fresh_cb = cb

    def _fresh(self):
        return self._fresh_cb() if self._fresh_cb else None
