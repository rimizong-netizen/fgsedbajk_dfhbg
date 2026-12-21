# -*- coding: utf-8 -*-
"""V4/02 名字牌多部件定位（并行试验版）

在现有 `vision/name.py::NameTagDetector`（整块灰度模板）之外再跑一条更鲁棒的链：
  1. 颜色指纹：HSV 过滤黑阴影/白文字后取中位数 -> H±18 / S>=max(25,S-75) / V>=max(35,V-75)
  2. 名字牌切分：整块 + 左右/中间段 + 6 个上下重叠分区（各自带相对整牌的偏移）
  3. 子部件响应点投射回整牌中心，按 6px 聚类投票；整牌被遮一半时剩余部件仍可投票
  4. 多人候选：模板分 + 颜色指纹匹配 + 离画面中心距离的联合代价选自身名字牌

默认只做并行观测（不改变现有双锚点定位），供实机对比召回率后再决定切换。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class PlayerTagHit:
    found: bool = False
    bbox: tuple | None = None          # (x, y, w, h) 整块名字牌
    center: tuple | None = None        # (cx, cy)
    score: float = 0.0
    color_score: float = 0.0
    color_frac: float = 0.0
    color_med: float = 0.0
    votes: int = 0
    source: str = ""
    cost: float = 0.0
    candidates: int = 0
    names: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"found": bool(self.found), "bbox": self.bbox,
                "center": self.center, "score": round(float(self.score), 3),
                "color_score": round(float(self.color_score), 3),
                "color_frac": round(float(self.color_frac), 3),
                "color_med": round(float(self.color_med), 3),
                "votes": int(self.votes), "source": self.source,
                "cost": round(float(self.cost), 4),
                "candidates": int(self.candidates),
                "names": list(self.names)}


def _imread_color(path: str):
    try:
        with open(path, "rb") as f:
            buf = np.frombuffer(f.read(), np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception:  # noqa: BLE001
        return None


class PlayerTagLocator:
    def __init__(self, player_cfg=None):
        pl = player_cfg or {}
        self.enabled = False
        self.tw = self.th = 0
        self.parts = []
        self.color_enabled = False
        self.total_scans = 0
        self.total_hits = 0
        try:
            path = str(pl.get("name_template") or
                       "vision/templates/player/name.png")
            bgr = _imread_color(path)
            if bgr is None or min(bgr.shape[:2]) < 6:
                return
            self.bgr = bgr
            self.gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            self.th, self.tw = self.gray.shape[:2]
            self.conf = float(pl.get("conf", 0.75) or 0.75)
            self.part_conf = float(pl.get("multipart_part_conf",
                                          max(0.50, self.conf - 0.15)))
            self.full_lo_conf = float(pl.get("multipart_full_lo_conf",
                                             max(0.45, self.conf - 0.20)))
            self.vote_r = max(1.0, float(pl.get("multipart_vote_radius_px", 6.0)))
            self.min_votes = max(1, int(pl.get("multipart_min_votes", 2) or 2))
            self.select_min_votes = max(
                1, int(pl.get("multipart_select_min_votes", 2) or 2))
            self.parts_color_min = float(
                pl.get("multipart_parts_color_min", 0.30) or 0.30)
            self.search_pad = max(16, int(pl.get("multipart_search_pad_px", 120)))
            self.topk = max(1, int(pl.get("multipart_topk", 3) or 3))
            self.w_score = float(pl.get("multipart_w_score", 1.0))
            self.w_color = float(pl.get("multipart_w_color", 0.7))
            self.w_center = float(pl.get("multipart_w_center", 0.35))
            self.h_tol = float(pl.get("multipart_hue_tol", 18.0))
            self.s_tol = float(pl.get("multipart_sat_tol", 75.0))
            self.v_tol = float(pl.get("multipart_val_tol", 75.0))
            self._build_parts()
            self._build_color_profile()
            self.enabled = True
        except Exception:  # noqa: BLE001
            self.enabled = False

    # ------------------------------------------------------------ 模板构建
    def _build_parts(self):
        g = self.gray
        th, tw = g.shape[:2]
        parts = []

        def add(name, x0, x1, y0, y1):
            x0, x1 = max(0, int(x0)), min(tw, int(x1))
            y0, y1 = max(0, int(y0)), min(th, int(y1))
            if x1 - x0 < 6 or y1 - y0 < 6:
                return
            t = g[y0:y1, x0:x1].copy()
            parts.append({"name": name, "tpl": t, "dx": x0, "dy": y0})

        ymid = th // 2
        for yn, y0, y1 in (("top", 0, ymid), ("bottom", ymid, th)):
            add(yn + "_left", 0, int(tw * 0.40), y0, y1)
            add(yn + "_mid", int(tw * 0.30), int(tw * 0.70), y0, y1)
            add(yn + "_right", int(tw * 0.55), tw, y0, y1)
        self.parts = parts

    def _build_color_profile(self):
        hsv = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        bg = (V >= 35) & ~((S < 30) & (V > 200))
        if int(bg.sum()) < 10:
            self.color_enabled = False
            return
        med = np.median(hsv[bg].reshape(-1, 3), axis=0)
        self.hdom, self.sdom, self.vdom = [float(x) for x in med]
        self.s_min = max(25.0, self.sdom - self.s_tol)
        self.v_min = max(35.0, self.vdom - self.v_tol)
        self.color_enabled = True

    # ------------------------------------------------------------ 打分辅助
    @staticmethod
    def _peaks(res, thr, topk, min_dist=4):
        if res is None or res.size == 0:
            return []
        flat = res.ravel()
        k = min(flat.size, max(32, topk * 10))
        idx = np.argpartition(flat, -k)[-k:]
        idx = idx[np.argsort(flat[idx])[::-1]]
        out = []
        rw = res.shape[1]
        for ii in idx:
            v = float(flat[ii])
            if v < thr:
                break
            y, x = int(ii // rw), int(ii % rw)
            if any(abs(x - ox) < min_dist and abs(y - oy) < min_dist
                   for ox, oy, _ in out):
                continue
            out.append((x, y, v))
            if len(out) >= topk:
                break
        return out

    def _color_score_bgr(self, frame, x, y):
        if not self.color_enabled:
            return 0.0, 0.0, 0.0
        x, y = int(x), int(y)
        if x < 0 or y < 0 or y + self.th > frame.shape[0] or x + self.tw > frame.shape[1]:
            return 0.0, 0.0, 0.0
        crop = frame[y:y + self.th, x:x + self.tw]
        if crop.ndim != 3:
            return 0.0, 0.0, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        bg = (V >= 35) & ~((S < 30) & (V > 200))
        n = int(bg.sum())
        if n < 5:
            return 0.0, 0.0, 0.0
        hd = np.abs(H.astype(np.int16) - int(self.hdom))
        hd = np.minimum(hd, 180 - hd)
        ok = bg & (hd <= self.h_tol) & (S >= self.s_min) & (V >= self.v_min)
        frac = float(int(ok.sum())) / float(n)
        # 中位色通道：名字牌半透明叠在场景上时逐像素命中率会被拉低，但中位色
        # 通常稳定。加权合成，既保留颜色指纹的甄别力，又不会把正确的牌判死。
        med = np.median(hsv[bg].reshape(-1, 3), axis=0)
        mh = abs(float(med[0]) - self.hdom)
        mh = min(mh, 180.0 - mh)
        ms, mv = float(med[1]), float(med[2])
        dp = mh / max(1.0, self.h_tol)
        if ms < self.s_min:
            dp = max(dp, min(1.0, (self.s_min - ms) / max(1.0, self.s_tol)))
        if mv < self.v_min:
            dp = max(dp, min(1.0, (self.v_min - mv) / max(1.0, self.v_tol)))
        med_score = max(0.0, 1.0 - dp)
        return 0.5 * frac + 0.5 * med_score, frac, med_score

    # ------------------------------------------------------------ 主定位
    def locate(self, frame, prev=None) -> PlayerTagHit:
        if not self.enabled or frame is None:
            return PlayerTagHit()
        H, W = frame.shape[:2]
        if H < self.th or W < self.tw:
            return PlayerTagHit()
        self.total_scans += 1
        # 有上次位置 -> 局部窗口（8 个部件模板匹配也快）；无 -> 只做一次整牌全图匹配
        local = False
        if prev is not None:
            try:
                px, py = int(prev[0]), int(prev[1])
                sx0 = max(0, px - self.search_pad)
                sy0 = max(0, py - self.search_pad)
                sx1 = min(W, px + self.tw + self.search_pad)
                sy1 = min(H, py + self.th + self.search_pad)
                if sx1 - sx0 >= self.tw and sy1 - sy0 >= self.th:
                    local = True
            except Exception:  # noqa: BLE001
                local = False
        if not local:
            sx0, sy0, sx1, sy1 = 0, 0, W, H
        roi = frame[sy0:sy1, sx0:sx1]
        try:
            groi = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        except Exception:  # noqa: BLE001
            return PlayerTagHit()
        cands = []
        # (a) 整牌候选
        if groi.shape[0] >= self.th and groi.shape[1] >= self.tw:
            res = cv2.matchTemplate(groi, self.gray, cv2.TM_CCOEFF_NORMED)
            for x, y, v in self._peaks(res, self.full_lo_conf, 5,
                                       min_dist=max(4, self.tw // 2)):
                fx, fy = sx0 + x, sy0 + y
                if fx < 0 or fy < 0 or fx + self.tw > W or fy + self.th > H:
                    continue
                cs, cf, cm = self._color_score_bgr(frame, fx, fy)
                cands.append({"x": fx, "y": fy, "score": float(v),
                              "color": cs, "color_frac": cf,
                              "color_med": cm, "votes": 0, "source": "full",
                              "names": ["full"]})
        # (b) 子部件候选（仅局部窗口；无 prior 时避免全图 10 份模板的 CPU 成本）
        if local:
            preds = []
            for p in self.parts:
                t = p["tpl"]
                if groi.shape[0] < t.shape[0] or groi.shape[1] < t.shape[1]:
                    continue
                try:
                    pr = cv2.matchTemplate(groi, t, cv2.TM_CCOEFF_NORMED)
                except Exception:  # noqa: BLE001
                    continue
                for x, y, v in self._peaks(pr, self.part_conf, 2, min_dist=4):
                    fx = sx0 + x - p["dx"]
                    fy = sy0 + y - p["dy"]
                    preds.append((fx + self.tw / 2.0, fy + self.th / 2.0,
                                  p["name"], float(v)))
            clusters = []
            for cx, cy, nm, v in preds:
                hit = None
                for cl in clusters:
                    if abs(cx - cl["cx"]) <= self.vote_r and abs(cy - cl["cy"]) <= self.vote_r:
                        hit = cl
                        break
                if hit is None:
                    clusters.append({"cx": cx, "cy": cy, "sx": cx, "sy": cy,
                                     "n": 1, "scores": [v], "names": {nm}})
                else:
                    hit["sx"] += cx
                    hit["sy"] += cy
                    hit["n"] += 1
                    hit["cx"] = hit["sx"] / hit["n"]
                    hit["cy"] = hit["sy"] / hit["n"]
                    hit["scores"].append(v)
                    hit["names"].add(nm)
            for cl in clusters:
                if len(cl["names"]) < self.min_votes:
                    continue
                fx = int(round(cl["cx"] - self.tw / 2.0))
                fy = int(round(cl["cy"] - self.th / 2.0))
                if fx < 0 or fy < 0 or fx + self.tw > W or fy + self.th > H:
                    continue
                full_corr = 0.0
                crop_g = cv2.cvtColor(frame[fy:fy + self.th, fx:fx + self.tw],
                                      cv2.COLOR_BGR2GRAY)
                try:
                    full_corr = float(cv2.matchTemplate(
                        crop_g, self.gray, cv2.TM_CCOEFF_NORMED)[0, 0])
                except Exception:  # noqa: BLE001
                    pass
                sc = max(float(np.mean(cl["scores"])), full_corr)
                cs, cf, cm = self._color_score_bgr(frame, fx, fy)
                cands.append({"x": fx, "y": fy, "score": sc, "color": cs,
                              "color_frac": cf, "color_med": cm,
                              "votes": len(cl["names"]), "source": "parts",
                              "names": sorted(cl["names"])})
        if not cands:
            return PlayerTagHit(found=False)
        # 精度过滤：子部件簇需要足够投票 + 颜色指纹不能太差才参与选优；
        # 低色分的 2~3 票簇大多是文字局部/背景误配（实机 DIFF 日志里集中出现）。
        cands = [c for c in cands
                 if c["source"] == "full"
                 or (c["votes"] >= self.select_min_votes
                     and (not self.color_enabled
                          or c["color"] >= self.parts_color_min))]
        if not cands:
            return PlayerTagHit(found=False)
        # 联合代价：模板分 + 颜色指纹 + 离画面中心距离（多人同屏时排除别人）
        diag = max(1.0, (W * W + H * H) ** 0.5)
        best = None
        for c in cands:
            ccx, ccy = c["x"] + self.tw / 2.0, c["y"] + self.th / 2.0
            dcen = (((ccx - W / 2.0) ** 2 + (ccy - H / 2.0) ** 2) ** 0.5) / diag
            cost = (self.w_score * (1.0 - float(c["score"]))
                    + (self.w_color * (1.0 - float(c["color"]))
                       if self.color_enabled else 0.0)
                    + self.w_center * float(dcen))
            c["cost"] = float(cost)
            c["center"] = (ccx, ccy)
            if best is None or cost < best[0]:
                best = (cost, c)
        cost, c = best
        self.total_hits += 1
        return PlayerTagHit(
            found=True, bbox=(int(c["x"]), int(c["y"]), self.tw, self.th),
            center=(float(c["center"][0]), float(c["center"][1])),
            score=float(c["score"]), color_score=float(c["color"]),
            color_frac=float(c.get("color_frac", 0.0)),
            color_med=float(c.get("color_med", 0.0)),
            votes=int(c["votes"]), source=str(c["source"]), cost=float(cost),
            candidates=len(cands), names=list(c["names"]))

    def snapshot(self) -> dict:
        return {"enabled": bool(self.enabled), "scans": int(self.total_scans),
                "hits": int(self.total_hits),
                "hit_rate": round(self.total_hits / max(1, self.total_scans), 3),
                "parts": len(self.parts), "color_enabled": bool(self.color_enabled),
                "template": [self.tw, self.th], "source": "multipart"}
