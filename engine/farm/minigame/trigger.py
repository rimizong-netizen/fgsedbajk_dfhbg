"""触发监控：多模板 ROI 匹配 + 连续命中 + 冷却（IDLE 阶段用）

设计要点
  · 只在 ROI 里匹配（默认整屏 = [0,0,0,0]，可用 trigger_roi 收窄到弹窗区域）
  · 多模板取最高分（弹窗标题栏 / 边框 / 内置的 gameEffect 阶段图都可当模板）
  · 连续 hits 帧命中才算触发（抗单帧噪声 / 动画残影）
  · 冷却窗口：RECOVER 退回 IDLE 后的 cooldown_s 内不响应，防止消退动画二次误触发
"""

import os

import cv2
from core.imgio import imread_u, imwrite_u
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "trigger_templates": [
        "assets/lie/lieDetector__gameEffect__start__0.png",
        "assets/lie/lieDetector__gameEffect__ready__2.png",
        "assets/lie/lieDetectorStandBy__back.png",
    ],
    "trigger_roi": [520, 180, 900, 700],   # 只搜弹窗区域（0 宽高=全屏）
    "trigger_threshold": 0.90,
    "trigger_threshold_mask": 0.92,
    "trigger_use_mask": True,
    "trigger_hits": 2,
    "trigger_min_templates": 2,     # 一帧里至少几张模板同时命中
    "cooldown_s": 2.5,
    "trigger_debug": True,          # 命中时打印模板/分值/位置
    "trigger_debug_interval_s": 1.5,  # 未过闸调试日志节流间隔
    "trigger_early_exit": True,     # 攒够 min_templates 个命中就停止扫描剩余模板
    "trigger_scale": 0.5,           # 扫描降采样比例（命中后用全分辨率细化框）
    "trigger_refine_pad": 16,       # 细化时在命中点周围搜索的像素半径（全分辨率）
}


class TriggerDetector:
    def __init__(self, cfg: dict | None = None, log=print, now=None):
        import time as _t
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.now = now or _t.monotonic
        self.threshold = float(c.get("trigger_threshold") or 0.82)
        self.threshold_mask = float(c.get("trigger_threshold_mask") or 0.86)
        self.use_mask = bool(c.get("trigger_use_mask", True))
        self.want_hits = max(1, int(c.get("trigger_hits") or 2))
        self.min_tpls = max(1, int(c.get("trigger_min_templates") or 2))
        self.cooldown_s = max(0.0, float(c.get("cooldown_s") or 0))
        self.debug = bool(c.get("trigger_debug", True))
        self.dbg_interval = float(c.get("trigger_debug_interval_s", 1.5) or 1.5)
        self._dbg_t = 0.0
        self._dbg_prev = ""
        self.early_exit = bool(c.get("trigger_early_exit", True))
        try:
            self.scale = max(0.2, min(1.0, float(c.get("trigger_scale", 0.5) or 1.0)))
        except Exception:                          # noqa: BLE001
            self.scale = 1.0
        self.refine_pad = int(c.get("trigger_refine_pad", 16) or 0)
        self._tpl_small = []                        # 降采样后的模板缓存
        self.roi = [int(v) for v in (list(c.get("trigger_roi") or [0, 0, 0, 0]) + [0, 0, 0, 0])[:4]]
        self.tpls = []
        paths = c.get("trigger_templates") or []
        if isinstance(paths, str):
            paths = [paths]
        for p in paths:
            fp = p if os.path.isabs(p) else os.path.join(ROOT, p)
            raw = imread_u(fp, cv2.IMREAD_UNCHANGED)
            if raw is None:
                self.log(f"[trig] 模板读不到（跳过）: {p}")
                continue
            mask = None
            if raw.ndim == 3 and raw.shape[2] == 4:
                bgr = raw[:, :, :3].astype("float32")
                al = raw[:, :, 3].astype("float32") / 255.0
                comp = (bgr * al[:, :, None]).astype("uint8")
                ys, xs = (al > 0.12).nonzero()
                if len(xs):
                    y0, y1 = ys.min(), ys.max() + 1
                    x0, x1 = xs.min(), xs.max() + 1
                    comp = comp[y0:y1, x0:x1]
                    mask = ((al[y0:y1, x0:x1] > 0.12).astype("uint8")) * 255
                img = cv2.cvtColor(comp, cv2.COLOR_BGR2GRAY)
            elif raw.ndim == 3:
                img = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
            else:
                img = raw
            if min(img.shape[:2]) < 12:
                self.log(f"[trig] 模板太小（跳过）: {p}")
                continue
            self.tpls.append((os.path.basename(p), img, mask))
        self.hits = 0
        self.last_score = 0.0
        self.last_tpl = ""
        self.last_box = None          # (x, y, w, h) 命中位置（整帧坐标）
        self.last_ratio = 0.0         # 最新原始分（0~1）
        self.last_raw = ("", 0.0, 0.0)  # (模板名, 原始分, 该模板阈值)
        self.last_limit = 0.0
        self.hit_tpls = []             # 本帧达到各自阈值的模板名
        self._cool_until = 0.0

    # ------------------------------------------------------------------
    def cool_down(self) -> None:
        """进入冷却（RECOVER 结束时调用）"""
        self.hits = 0
        self.last_box = None          # 清掉旧命中框，预览上不再显示残留
        self.last_ratio = 0.0
        self._cool_until = self.now() + self.cooldown_s

    def cooling(self) -> bool:
        return self.now() < self._cool_until

    def _roi_of(self, frame):
        h, w = frame.shape[:2]
        x, y, rw, rh = self.roi
        if rw <= 0 or rh <= 0:
            return 0, 0, w, h
        x = max(0, min(x, w - 1))
        y = max(0, min(y, h - 1))
        rw = max(1, min(rw, w - x))
        rh = max(1, min(rh, h - y))
        return x, y, rw, rh

    def _scaled_tpls(self):
        """惰性构建降采样模板缓存（比例变了才重建）"""
        if getattr(self, "_tpl_scale", None) == self.scale and len(self._tpl_small) == len(self.tpls):
            return self._tpl_small
        out = []
        for item in self.tpls:
            nm, t = item[0], item[1]
            mask = item[2] if len(item) > 2 else None
            ts = cv2.resize(t, None, fx=self.scale, fy=self.scale,
                            interpolation=cv2.INTER_AREA)
            ms = None
            if mask is not None:
                ms = cv2.resize(mask, (ts.shape[1], ts.shape[0]),
                                interpolation=cv2.INTER_NEAREST)
            if ts.shape[0] < 6 or ts.shape[1] < 6:
                ts, ms = t, mask                     # 太小就不降采样
            out.append((nm, ts, ms))
        self._tpl_small = out
        self._tpl_scale = self.scale
        return out

    def _refine(self, sub, tpl, mask, cx, cy):
        """在 (cx, cy) 周围用全分辨率模板重新定位，返回 (score, loc)"""
        th, tw = tpl.shape[:2]
        pad = self.refine_pad
        x0 = max(0, int(cx) - pad)
        y0 = max(0, int(cy) - pad)
        x1 = min(sub.shape[1], int(cx) + pad + tw)
        y1 = min(sub.shape[0], int(cy) + pad + th)
        win = sub[y0:y1, x0:x1]
        if win.shape[0] < th or win.shape[1] < tw:
            return None
        try:
            if self.use_mask and mask is not None:
                r = cv2.matchTemplate(win, tpl, cv2.TM_CCORR_NORMED, mask=mask)
            else:
                r = cv2.matchTemplate(win, tpl, cv2.TM_CCOEFF_NORMED)
            _, s, _, loc = cv2.minMaxLoc(r)
            return max(0.0, min(1.0, float(s))), (x0 + loc[0], y0 + loc[1])
        except Exception:                          # noqa: BLE001
            return None

    def score(self, frame) -> tuple:
        """-> (最高分, 模板名)"""
        if frame is None or not self.tpls:
            return 0.0, ""
        g = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, rw, rh = self._roi_of(g)
        sub = g[y:y + rh, x:x + rw]
        best, name, best_box, best_raw = 0.0, "", None, ("", 0.0, 0.0)
        hits_now = []
        scaled = self._scaled_tpls()
        sub_s = sub
        if self.scale < 1.0:
            sub_s = cv2.resize(sub, None, fx=self.scale, fy=self.scale,
                               interpolation=cv2.INTER_AREA)
        for idx, item in enumerate(self.tpls):
            nm, t = item[0], item[1]
            mask = item[2] if len(item) > 2 else None
            _, ts, ms = scaled[idx]
            th, tw = ts.shape[:2]
            if th > sub_s.shape[0] or tw > sub_s.shape[1]:
                continue
            try:
                if self.use_mask and ms is not None:
                    r = cv2.matchTemplate(sub_s, ts, cv2.TM_CCORR_NORMED, mask=ms)
                    _, s, _, loc = cv2.minMaxLoc(r)
                    lim = self.threshold_mask
                else:
                    r = cv2.matchTemplate(sub_s, ts, cv2.TM_CCOEFF_NORMED)
                    _, s, _, loc = cv2.minMaxLoc(r)
                    lim = self.threshold
            except Exception:                      # noqa: BLE001
                continue
            s = max(0.0, min(1.0, float(s)))
            hit = lim > 0 and s >= lim
            # 命中（或接近）时用全分辨率细化，保证框与分数精度
            if (hit or s >= lim * 0.96) and self.scale < 1.0 and self.refine_pad > 0:
                ref = self._refine(sub, t, mask,
                                   loc[0] / self.scale, loc[1] / self.scale)
                if ref is not None:
                    s_ref, loc_ref = ref
                    if s_ref >= s * 0.9:           # 细化不应明显变差
                        s = max(s, s_ref)
                        loc = loc_ref
                        hit = lim > 0 and s >= lim
                    th, tw = t.shape[:2]
                else:
                    loc = (loc[0] / self.scale, loc[1] / self.scale)
                    th, tw = t.shape[:2]
            elif self.scale < 1.0:
                loc = (loc[0] / self.scale, loc[1] / self.scale)
                th, tw = t.shape[:2]

            if hit:
                hits_now.append(nm)
                if s > best:
                    best, name = s, nm
                    best_box = (int(x + loc[0]), int(y + loc[1]), int(tw), int(th))
                    best_raw = (nm, s, float(lim))
                if self.early_exit and len(hits_now) >= self.min_tpls:
                    break
                continue
            if s > best:
                best, name = s, nm
                best_box = (int(x + loc[0]), int(y + loc[1]), int(tw), int(th))
                best_raw = (nm, s, float(lim))
        self.last_box, self.last_raw = best_box, best_raw
        self.last_ratio = best            # 兼容旧字段：现在就是原始分（0~1）
        self.last_score, self.last_tpl = best, name   # score() 单独调用时也可读
        self.hit_tpls = hits_now
        return best, name

    def update(self, frame) -> bool:
        """喂一帧；返回 True = 达到"连续命中"条件（可以触发接管）

        判定：原始置信度 >= 该模板阈值（掩码模板用 threshold_mask）。
        分数严格落在 [0,1]，日志里不会再出现 1.09x 这种值。
        """
        if self.cooling():
            return False
        s, nm = self.score(frame)
        raw_name, raw_score, raw_lim = self.last_raw
        self.last_score, self.last_tpl, self.last_limit = s, nm, raw_lim
        n_hit = len(self.hit_tpls)
        hit = (n_hit >= self.min_tpls) if self.min_tpls > 1 else (
            (raw_score >= raw_lim) if raw_lim else (s >= self.threshold))
        if hit:
            self.hits += 1
            if self.debug:
                box = self.last_box or (-1, -1, 0, 0)
                self.log(f"[trig] 命中 {n_hit} 张模板（需>={self.min_tpls}）："
                         f"{','.join(self.hit_tpls[:4])} 最高 {raw_name} raw={raw_score:.3f}"
                         f">={raw_lim:.3f} box=({box[0]},{box[1]},{box[2]}x{box[3]}) "
                         f"连续 {self.hits}/{self.want_hits}")
        else:
            self.hits = 0
            self._debug_miss(n_hit, raw_name, raw_score, raw_lim)
        return self.hits >= self.want_hits

    def _debug_miss(self, n_hit: int, tpl: str, score: float, lim: float) -> None:
        """未过闸时按节流打印原因（部分命中 / 差一点过线）"""
        if not self.debug:
            return
        partial = 0 < n_hit < self.min_tpls
        near = lim > 0 and score >= lim * 0.9
        if not (partial or near):
            return
        import time as _t
        now = _t.monotonic()
        if now - self._dbg_t < self.dbg_interval:
            return
        msg = (f"[trig] 未过闸 命中 {n_hit}/{self.min_tpls} 张："
               f"{tpl or '-'}({score:.3f} / 阈值 {lim:.3f})")
        self._dbg_t, self._dbg_prev = now, msg
        self.log(msg)

    def reset(self) -> None:
        self.hits = 0