"""识别决策: 锚点门(去抖) + 条状态(EMA平滑) — 由主循环驱动 ~10Hz

- 原始 conf>=阈值 = 画面有效(可读条), 连续好帧数达标才开注入门
- 窗口丢失时保留最后一次条读数(陈旧标记由主循环处理), 不更新位置相关量
"""


class Decision:
    def __init__(self, anchor, extractor, cfg: dict):
        self.anchor = anchor
        self.ext = extractor
        vis = cfg.get("vision", {})
        safety = cfg.get("safety", {})
        self.alpha = float(vis.get("ema_alpha", 0.6))
        self.bad_n = int(safety.get("gate_bad_frames", 3))
        self.good_n = int(safety.get("gate_good_frames", 5))
        self._hp = self._mp = self._exp = None
        self._bad = 0
        self._good = 0
        self.gate_open = False
        self.conf = 0.0
        self.state = "INIT"
        self.raw = {"hp": -1.0, "mp": -1.0, "exp": -1.0,
                    "level": None, "exp_value": None}
        self.level = None
        self.exp_value = None
        self._ocr = None
        self._ocr_t = 0.0
        try:
            from vision import digits as _dg
            self._ocr = _dg.get_ocr()
            if self._ocr is not None and self._ocr.coverage() == 0:
                self._ocr = None      # 还没学数字模板 -> 直接关掉, 不做无用功
        except Exception:  # noqa: BLE001
            self._ocr = None
        self._xy = None  # 上次锚点位置 (局部搜索起点)
        self.box = None  # 锚点框 (x,y,w,h) — UI 预览叠加

    def _read_level_exp(self, frame, ax, ay):
        """按 level_text / exp_text 两个区域读数字 -> (level, exp_value)

        · 只在"画面有效"时调用 (调用方已在 ok 分支)
        · 1Hz 限频: 128x20 的小图 x2 + 模板匹配, 成本约 1~2ms, 但没必要每帧
        · 读不到 -> None (保留上次值), 与"宁可空着也不乱报"一致
        """
        import time as _t
        if self._ocr is None or frame is None:
            return None, None
        now = _t.monotonic()
        if now - getattr(self, "_ocr_t", 0.0) < 1.0:
            return None, None
        self._ocr_t = now
        rois = getattr(getattr(self, "ext", None), "rois", None) or {}
        out = []
        for name in ("level_text", "exp_text"):
            if name not in rois:
                out.append(None)
                continue
            try:
                x0, y0, w0, h0 = self.ext.roi_px(name, ax, ay)
                patch = frame[max(0, y0):y0 + max(4, h0),
                              max(0, x0):x0 + max(4, w0)]
                if patch.size == 0:
                    out.append(None)
                    continue
                v, _c = self._ocr.read(patch)
                out.append(v)
            except Exception:  # noqa: BLE001
                out.append(None)
        return out[0], out[1]

    def update(self, frame) -> dict:
        x, y, w, h, conf = self.anchor.locate(frame, prev=self._xy)
        self.conf = conf
        ok = conf >= self.anchor.threshold
        if ok:
            self._xy = (x, y)
            self.box = (x, y, w, h)
        else:
            self.box = None

        if ok:
            self._bad = 0
            self._good += 1
            if not self.gate_open and self._good >= self.good_n:
                self.gate_open = True
                self.state = "OPEN"
        else:
            self._good = 0
            self._bad += 1
            if self._bad >= self.bad_n:
                self.gate_open = False
                self.state = "WINDOW_LOST"

        if ok:  # 画面有效即可读条 (与注入门解耦, EMA先平滑, 门稍后达标)
            hp = self.ext.bar_fill(frame, "hp_bar", x, y)
            mp = self.ext.bar_fill(frame, "mp_bar", x, y)
            exp = self.ext.bar_fill(frame, "exp_bar", x, y)
            # ---- 等级 / 经验值数字 (视觉 OCR; 模板来自你自己截图) ----
            try:
                lv, ev = self._read_level_exp(frame, x, y)
            except Exception:  # noqa: BLE001
                lv = ev = None
            if lv is not None:
                self.level = int(lv)
            if ev is not None:
                self.exp_value = int(ev)
            self.raw = {"hp": hp, "mp": mp, "exp": exp,
                        "level": self.level, "exp_value": self.exp_value}
            # 2026-10-24 审查修: 以前只判 hp<0 —— mp/exp 的 -1(未识别/被挡)会被 EMA
            # 平均成负值(实测 mp=-0.22), 喝药判据 0<=v 失效; hp 从 -1 跳回正常值还会
            # 触发"假掉血" -> 导航误以为受击。现在三条各自判无效, 无效就保留上次值。
            a = self.alpha

            def _mix(prev, v):
                if v is None or v < 0:
                    return prev
                if prev is None:
                    return float(v)
                return a * v + (1 - a) * prev

            self._hp = _mix(self._hp, hp)
            self._mp = _mix(self._mp, mp)
            self._exp = _mix(self._exp, exp)

        return {"conf": conf, "gate": self.gate_open, "state": self.state,
                "hp": self._hp, "mp": self._mp, "exp": self._exp}
