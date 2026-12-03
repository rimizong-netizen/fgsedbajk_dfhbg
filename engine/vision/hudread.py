# -*- coding: utf-8 -*-
"""HUD 数字读数器: 白底黑字掩膜 + 连通域分段 + 多配方投票

设计来源: 枫记 fj.need.run（2026-11-23 源码精读, 见 docs/枫记-源码逐份精读.md）

关键点:
  1. 输入永远是 `vision.hudmask.prepare()` 产出的**白底黑字**图, 不对彩图做阈值
  2. **分段在原始尺度掩膜上做** (放大后的插值会把笔画粘起来), 再把框映射到放大图
  3. 粘连的数字用"列墨量局部极小值"切开; 贴边贯穿线/长横线先清掉
  4. 每帧跑**一对**预配方, 两个配方读数**逐位相等**才出值 (枫记 exp-recovery 口径)
  5. 读不出来就返回 None + 原因, 绝不猜

模板存 `<root>/_hud2/<name>/<char>/NN.png`, 归一化 32x32 灰度。
"""
from __future__ import annotations

import json
import os

import cv2
import numpy as np

from vision import hudmask

GLYPH = 32
MIN_CONF = 0.65   # 实测: 0.65 既能读对真实截图, 又能挡住缺模板时的瞎猜
MIN_MARGIN = 0.02


# ---------------------------------------------------------------- 配方
RECIPES = {
    "A": dict(target=96, padding=3, contrast=1.0, sharpen=0.0,
              interpolation="smooth"),
    "B": dict(target=96, padding=3, contrast=1.8, sharpen=0.0,
              interpolation="smooth", gray=True),
    "C": dict(target=160, padding=3, contrast=1.0, sharpen=0.0,
              interpolation="smooth", max_scale=12),
    "D": dict(target=96, padding=3, contrast=1.0, sharpen=0.0,
              interpolation="pixelated"),
    "L": dict(target=120, padding=3, contrast=1.0, sharpen=0.0,
              interpolation="smooth"),
}
PAIRS = [("A", "B"), ("B", "C"), ("A", "C"), ("A", "D"), ("C", "D")]


def _ink(mask):
    """白底黑字 -> 墨迹布尔图"""
    return mask < 128


def _clean(ink):
    """去掉**贴边**的贯穿线 (面板边/进度条边)

    只清贴边 3 行/列: 长字符串的中间行墨量也可能很高, 不能误删字身。
    """
    if ink is None or ink.size == 0:
        return ink
    m = ink.copy()
    H, W = m.shape[:2]
    if H < 4 or W < 4:
        return m
    row_ratio = m.sum(axis=1) / float(W)
    col_ratio = m.sum(axis=0) / float(H)
    edge = 3
    for y in list(range(0, min(edge, H))) + list(range(max(0, H - edge), H)):
        if row_ratio[y] > 0.75:
            m[y, :] = False
    for x in list(range(0, min(edge, W))) + list(range(max(0, W - edge), W)):
        if col_ratio[x] > 0.90:
            m[:, x] = False
    return m


def segment(ink, gap_ratio=0.15, min_h_ratio=0.5, split_ratio=1.8,
            dilate=True):
    """列投影分段 (连通域失败时的兜底)"""
    if ink is None or ink.size == 0:
        return []
    ink = _clean(ink)
    m = (ink.astype(np.uint8) * 255)
    if dilate:
        m = cv2.dilate(m, np.ones((2, 2), np.uint8), iterations=1)
    rows_any = np.where((m > 0).any(axis=1))[0]
    if rows_any.size == 0:
        return []
    H = int(rows_any.max() - rows_any.min() + 1)
    cols = (m > 0).sum(axis=0)
    limit = max(1, int(round(H * 0.02)))
    max_gap = max(1, int(round(H * gap_ratio)))
    runs, x, W, gap, start = [], 0, m.shape[1], 0, None
    while x < W:
        if cols[x] >= limit:
            if start is None:
                start = x
            gap = 0
        elif start is not None:
            gap += 1
            if gap > max_gap:
                runs.append((start, x - gap))
                start, gap = None, 0
        x += 1
    if start is not None:
        runs.append((start, W - 1))
    boxes = []
    for (a, b) in runs:
        sub = m[:, a:b + 1]
        rows = np.where((sub > 0).any(axis=1))[0]
        if rows.size == 0:
            continue
        boxes.append([a, int(rows.min()), b - a + 1,
                      int(rows.max() - rows.min() + 1)])
    if not boxes:
        return []
    hmax = max(b[3] for b in boxes)
    boxes = [b for b in boxes if b[3] >= hmax * min_h_ratio]
    if not boxes:
        return []
    widths = sorted(b[2] for b in boxes)
    med = widths[len(widths) // 2]
    out = []
    for (a, y, w, h) in boxes:
        if med > 2 and w > med * split_ratio:
            n = max(2, min(int(round(w / float(med))), 6))
            step = w / float(n)
            for i in range(n):
                ax = a + int(round(i * step))
                bx = a + int(round((i + 1) * step)) - 1
                if bx - ax < 1:
                    continue
                sub = m[:, ax:bx + 1]
                rows = np.where((sub > 0).any(axis=1))[0]
                if rows.size == 0:
                    continue
                out.append((ax, int(rows.min()), bx - ax + 1,
                            int(rows.max() - rows.min() + 1)))
        else:
            out.append((a, y, w, h))
    out.sort(key=lambda t: t[0])
    return [(int(x), int(y), int(w), int(h)) for (x, y, w, h) in out]


def segment_cc(ink, min_h_ratio=0.10):
    """连通域分段 (首选): 每个数字一块; 粘连的块用极小值再切"""
    if ink is None or ink.size == 0:
        return []
    ink = _clean(ink)
    m = ink.astype(np.uint8)
    n, _lab, stats, _cent = cv2.connectedComponentsWithStats(m, connectivity=8)
    parts = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if w < 1 or h < 1:
            continue
        parts.append([int(x), int(y), int(w), int(h), int(area)])
    if not parts:
        return []
    heights = sorted(p[3] for p in parts)
    hmed = heights[len(heights) // 2]
    area_max = max(p[4] for p in parts)
    W = ink.shape[1]
    big = []
    for p in parts:
        if p[3] < hmed * min_h_ratio or p[4] < area_max * 0.01:
            continue
        # 长横线 (面板边/进度条边): 很宽的扁块, 不丢掉的话所有字会被粘成一块
        if p[2] > W * 0.6 and p[3] < hmed * 0.5:
            continue
        big.append(p)
    if not big:
        return []
    # 横向重叠的块合并 (例如 '%' 的三个部分)
    big.sort(key=lambda p: p[0])
    merged = []
    for p in big:
        placed = False
        for q in merged:
            ox = min(p[0] + p[2], q[0] + q[2]) - max(p[0], q[0])
            if ox > min(p[2], q[2]) * 0.5:
                x0 = min(p[0], q[0])
                y0 = min(p[1], q[1])
                x1 = max(p[0] + p[2], q[0] + q[2])
                y1 = max(p[1] + p[3], q[1] + q[3])
                q[0], q[1], q[2], q[3] = x0, y0, x1 - x0, y1 - y0
                q[4] += p[4]
                placed = True
                break
        if not placed:
            merged.append(list(p))
    merged.sort(key=lambda p: p[0])

    # **粘连的多个数字**: 宽 > 1.25*高 -> 用"列墨量局部极小值"切开
    out = []
    for (x, y, w, h, _a) in merged:
        if h > 0 and float(w) / float(h) > 1.25 and w >= 8:
            cols = (m[y:y + h, x:x + w] > 0).sum(axis=0)
            expect = max(2, int(round(w / max(1.0, 0.78 * h))))
            mins = []
            for i in range(1, len(cols) - 1):
                if cols[i] <= cols[i - 1] and cols[i] <= cols[i + 1]:
                    mins.append((int(cols[i]), i))
            mins.sort()
            cuts = sorted(i for (_v, i) in mins[:max(0, expect - 1)])
            if expect >= 2 and len(cuts) == expect - 1:
                pieces, prev = [], 0
                for c in cuts + [len(cols)]:
                    if c > prev:
                        pieces.append((prev, c - 1))
                    prev = c + 1
                okp = []
                for (a, b) in pieces:
                    if (b - a + 1) < max(2, int(0.20 * h)):
                        okp = []
                        break
                    okp.append((a, b))
                if okp:
                    for (a, b) in okp:
                        out.append((int(x + a), int(y), int(b - a + 1),
                                    int(h)))
                    continue
        out.append((int(x), int(y), int(w), int(h)))
    return out


def _norm_glyph(mask, box):
    """字形 -> 32x32 归一化 (高度对齐, 水平居中)"""
    x, y, w, h = [int(v) for v in box]
    patch = mask[max(0, y):y + h, max(0, x):x + w]
    if patch is None or patch.size == 0:
        return None
    patch = 255 - patch                      # 黑字 -> 白字
    scale = (GLYPH - 4) / float(max(1, h))
    nw = max(1, min(GLYPH - 2, int(round(w * scale))))
    nh = max(1, min(GLYPH - 2, int(round(h * scale))))
    resized = cv2.resize(patch, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((GLYPH, GLYPH), np.uint8)
    canvas[(GLYPH - nh) // 2:(GLYPH - nh) // 2 + nh,
           (GLYPH - nw) // 2:(GLYPH - nw) // 2 + nw] = resized
    f = canvas.astype(np.float32)
    f -= f.mean()
    sd = f.std()
    if sd > 1e-3:
        f /= sd
    return f.astype(np.float32)


def _norm_arr(img):
    if img is None:
        return None
    if img.shape != (GLYPH, GLYPH):
        img = cv2.resize(img, (GLYPH, GLYPH), interpolation=cv2.INTER_AREA)
    a = img.astype(np.float32)
    a -= a.mean()
    sd = a.std()
    if sd > 1e-3:
        a /= sd
    return a


def _safe(ch):
    return {".": "dot", ",": "comma"}.get(ch, ch)


class HudReader:
    """等级/经验/金币这类 HUD 数字: 学一次, 之后多配方投票读"""

    def __init__(self, root):
        self.root = root
        self.tpl = {}
        self.meta_p = os.path.join(root, "_hud2.json")
        self.meta = {}
        self._load()

    # ---------------------------------------------------------- 存取
    def _dir(self, name):
        return os.path.join(self.root, "_hud2", name)

    def _load(self):
        try:
            with open(self.meta_p, encoding="utf-8") as f:
                self.meta = json.load(f) or {}
        except Exception:  # noqa: BLE001
            self.meta = {}
        self.tpl = {}
        for name in list(self.meta.keys()):
            d = self._dir(name)
            if not os.path.isdir(d):
                continue
            per = {}
            for ch in sorted(os.listdir(d)):
                p = os.path.join(d, ch)
                if not os.path.isdir(p):
                    continue
                lst = []
                for f in sorted(os.listdir(p)):
                    if not f.lower().endswith(".png"):
                        continue
                    im = cv2.imdecode(np.fromfile(os.path.join(p, f),
                                                  dtype=np.uint8),
                                      cv2.IMREAD_GRAYSCALE)
                    a = _norm_arr(im)
                    if a is not None:
                        lst.append(a)
                if lst:
                    per[ch] = lst
            if per:
                self.tpl[name] = per

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.meta_p) or self.root, exist_ok=True)
            with open(self.meta_p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.meta, f, ensure_ascii=False, indent=1)
            os.replace(self.meta_p + ".tmp", self.meta_p)
        except Exception:  # noqa: BLE001
            pass
        for name, per in self.tpl.items():
            d = self._dir(name)
            for ch, lst in per.items():
                pd = os.path.join(d, _safe(ch))
                os.makedirs(pd, exist_ok=True)
                for i, a in enumerate(lst):
                    img = np.clip(a * 40.0 + 128.0, 0, 255).astype(np.uint8)
                    ok, enc = cv2.imencode(".png", img)
                    if ok:
                        enc.tofile(os.path.join(pd, "t%02d.png" % i))

    def coverage(self, name):
        return len(self.tpl.get(str(name)) or {})

    def missing(self, name):
        per = self.tpl.get(str(name)) or {}
        return [d for d in "0123456789" if d not in per]

    # ---------------------------------------------------------- 预处理
    def _prep(self, roi, recipe, kind="auto", strict_edge=False):
        mask, info = hudmask.prepare(roi, kind=kind, strict_edge=strict_edge)
        if mask is None and kind != "auto":
            # 指定极性不成立 (彩底判据失败等) -> 退回 auto, 学/读都能用
            mask, info = hudmask.prepare(roi, kind="auto",
                                         strict_edge=strict_edge)
        if mask is None:
            return None, info
        r = RECIPES.get(recipe) or RECIPES["A"]
        scale = hudmask.resolve_scale(mask.shape[0], target=r["target"],
                                      max_scale=r.get("max_scale",
                                                      hudmask.MAX_SCALE))
        enh = hudmask.enhance(mask, scale=None, padding=r["padding"],
                              contrast=r["contrast"], sharpen=r["sharpen"],
                              gray=r.get("gray", False),
                              interpolation=r["interpolation"],
                              target=r["target"],
                              max_scale=r.get("max_scale", hudmask.MAX_SCALE))
        if enh is None:
            return None, {"reason": "enhance-failed"}
        info = dict(info)
        info["recipe"] = recipe
        info["scale"] = float(scale)
        info["pad"] = int(round(r["padding"] * scale))
        info["mask_native"] = mask
        info["enh_size"] = (int(enh.shape[1]), int(enh.shape[0]))
        return enh, info

    def _boxes(self, enh, info=None):
        """分段在**原始尺度掩膜**上做, 再映射到放大图坐标"""
        native = (info or {}).get("mask_native")
        scale = float((info or {}).get("scale") or 1.0)
        pad = int((info or {}).get("pad") or 0)
        src = native if native is not None else enh
        boxes = segment_cc(_ink(src))
        if not boxes:
            boxes = segment(_ink(src))
        if native is None or (abs(scale - 1.0) < 1e-9 and not pad):
            return boxes
        return [(int(round(x * scale)) + pad, int(round(y * scale)) + pad,
                 max(1, int(round(w * scale))), max(1, int(round(h * scale))))
                for (x, y, w, h) in boxes]

    @staticmethod
    def _digit_boxes(boxes, expect=None):
        """只留数字块: 排除小数点(太矮/太方)/括号(太瘦)/百分号(太宽)

        expect 给了位数时取**最左的 expect 个** (数值段永远在最左边)。
        """
        if not boxes:
            return []
        hs = sorted(b[3] for b in boxes)
        hmed = hs[len(hs) // 2]
        cand = []
        for b in boxes:
            w, h = b[2], b[3]
            if h < hmed * 0.65 or h > hmed * 1.35:
                continue
            ar = float(w) / float(max(1, h))
            if ar < 0.20 or ar > 1.10:
                continue
            cand.append(b)
        if not cand:
            return []
        cand.sort(key=lambda b: b[0])
        if expect is None or len(cand) <= expect:
            return cand
        return sorted(cand[:expect], key=lambda b: b[0])

    def _classify(self, enh, per, info=None):
        boxes = self._boxes(enh, info)
        out = []
        for b in boxes:
            g = _norm_glyph(enh, b)
            if g is None:
                continue
            per_char = {}
            for ch, lst in per.items():
                per_char[ch] = max((float((g * t).mean()) for t in lst),
                                   default=-2.0)
            ranked = sorted(per_char.items(), key=lambda kv: -kv[1])
            best, best_c = (ranked[0][1], ranked[0][0]) if ranked else (-2.0, None)
            second = ranked[1][1] if len(ranked) > 1 else -2.0
            out.append({"box": b, "conf": best, "char": best_c,
                        "margin": best - second, "h": b[3]})
        return out

    # ---------------------------------------------------------- 学
    def learn(self, roi, value, name, kind="auto", recipe="L"):
        """教一块数字区域 (段数与位数不符就换配方重试)"""
        txt = str(value).strip().replace(",", "")
        if not txt.isdigit() or not txt:
            return 0, 0
        best = None
        for rec in (recipe, "A", "C", "D"):
            enh, info = self._prep(roi, rec, kind=kind, strict_edge=False)
            if enh is None:
                best = best or (0, 0)
                continue
            boxes = self._digit_boxes(self._boxes(enh, info), len(txt))
            if len(boxes) != len(txt):
                if best is None or best[0] == 0:
                    best = (0, len(boxes))
                continue
            per = self.tpl.setdefault(name, {})
            got = 0
            for b, ch in zip(boxes, txt):
                g = _norm_glyph(enh, b)
                if g is None:
                    continue
                lst = per.setdefault(ch, [])
                if any(float((g * t).mean()) > 0.985 for t in lst):
                    continue
                if len(lst) < 6:
                    lst.append(g)
                    got += 1
            self.meta[str(name)] = {"recipe": rec, "n": len(txt),
                                    "kind": kind}
            self.save()
            return got, len(boxes)
        return best if best else (0, 0)

    def learn_pair(self, roi, value, pct, name, kind="auto", recipe="A"):
        """同一个框里分别学 经验值 / 百分比 (小数点靠几何判定)"""
        vtxt = str(value).strip().replace(",", "")
        ptxt = str(pct).strip().replace(",", "") if pct not in (None, "") else ""
        if not vtxt.isdigit() or not vtxt:
            return 0, [0, 0]
        best = None
        for rec in (recipe, "A", "B", "C"):
            enh, info = self._prep(roi, rec, kind=kind, strict_edge=False)
            if enh is None:
                best = best or (0, [0, 0])
                continue
            boxes = self._boxes(enh, info)
            if not boxes:
                continue
            hs = sorted(b[3] for b in boxes)
            hmed = hs[len(hs) // 2]

            def is_sep(b):
                ar = float(b[2]) / float(max(1, b[3]))
                return b[3] > hmed * 1.15 or ar < 0.26

            segs, cur = [], []
            for b in boxes:
                if is_sep(b):
                    if cur:
                        segs.append(cur)
                        cur = []
                    continue
                cur.append(b)
            if cur:
                segs.append(cur)
            if not segs:
                continue
            per = self.tpl.setdefault(name, {})
            got = 0
            counts = [0, 0]
            d1 = [b for b in segs[0]
                  if b[3] >= hmed * 0.65
                  and float(b[2]) / max(1, b[3]) >= 0.20]
            d1.sort(key=lambda b: b[0])
            if len(d1) >= len(vtxt):
                for b, ch in zip(d1[:len(vtxt)], vtxt):
                    g = _norm_glyph(enh, b)
                    if g is None:
                        continue
                    lst = per.setdefault(ch, [])
                    if any(float((g * t).mean()) > 0.985 for t in lst):
                        continue
                    if len(lst) < 6:
                        lst.append(g)
                        got += 1
                counts[0] = len(vtxt)
            pd = "".join(c for c in ptxt if c.isdigit())
            if pd and len(segs) >= 2:
                d2 = []
                for b in segs[1]:
                    ar = float(b[2]) / float(max(1, b[3]))
                    if b[3] <= hmed * 0.45 and b[2] <= hmed * 0.55:
                        continue          # 小数点
                    if ar < 0.20:
                        continue
                    d2.append(b)
                d2.sort(key=lambda b: b[0])
                if len(d2) >= len(pd):
                    for b, ch in zip(d2[:len(pd)], pd):
                        g = _norm_glyph(enh, b)
                        if g is None:
                            continue
                        lst = per.setdefault(ch, [])
                        if any(float((g * t).mean()) > 0.985 for t in lst):
                            continue
                        if len(lst) < 6:
                            lst.append(g)
                            got += 1
                    counts[1] = len(pd)
            if got:
                self.meta[str(name)] = {"recipe": rec, "n": len(vtxt),
                                        "kind": kind}
                self.save()
                return got, counts
            best = (0, counts)
        return best if best else (0, [0, 0])

    # ---------------------------------------------------------- 读
    def read(self, roi, name, kind="auto", recipes=None, min_conf=MIN_CONF,
             votes=True):
        """-> (int|None, conf, info)

        votes=True: 至少两个配方读数**逐位相等**才出值
        """
        per = self.tpl.get(str(name))
        if not per:
            return None, 0.0, {"reason": "no-template"}
        m = self.meta.get(str(name)) or {}
        order = recipes or ([m.get("recipe")] if m.get("recipe") else []) + list("ABCD")
        order = [r for r in dict.fromkeys(order) if r in RECIPES]
        results = []
        for rec in order[:3 if votes else 1]:
            enh, info = self._prep(roi, rec, kind=kind)
            if enh is None:
                results.append((None, 0.0, rec, info))
                continue
            cls = self._classify(enh, per, info)
            val, conf, err = _join_int(cls, min_conf)
            info = dict(info)
            info["boxes"] = len(cls)
            if err:
                info["reason"] = err
            results.append((val, conf, rec, info))
        if not votes:
            val, conf, _rec, info = results[0]
            return val, conf, info
        ok = [r for r in results if r[0] is not None]
        if len(ok) >= 2 and ok[0][0] == ok[1][0]:
            return ok[0][0], min(ok[0][1], ok[1][1]), \
                {**ok[0][3], "agreed": [ok[0][2], ok[1][2]]}
        if len(ok) == 1:
            return None, 0.0, {**ok[0][3], "reason": "incomplete",
                               "single": ok[0][2]}
        if ok:
            return None, 0.0, {**ok[0][3], "reason": "conflict",
                               "values": [(r[2], r[0]) for r in ok]}
        return None, 0.0, results[0][3] if results else {"reason": "no-result"}

    def read_pair(self, roi, name, kind="auto", min_conf=MIN_CONF):
        """经验区: 一个框读 值 + 百分比 -> (val, pct, conf, info)"""
        per = self.tpl.get(str(name))
        if not per:
            return None, None, 0.0, {"reason": "no-template"}
        val_vote, pct_vote = [], []
        last = {}
        for rec in ("A", "B", "C"):
            enh, info = self._prep(roi, rec, kind=kind)
            if enh is None:
                last = info
                continue
            cls = self._classify(enh, per, info)
            v, p, c, i2 = _split_pair(cls, min_conf)
            i2 = dict(i2 or {})
            i2["recipe"] = rec
            last = i2
            if v is not None:
                val_vote.append((v, c, rec))
            if p is not None:
                pct_vote.append((p, c, rec))
            if v is not None and p is not None:
                break
        val = pct = None
        if val_vote:
            v0 = val_vote[0][0]
            if len(val_vote) >= 2 and val_vote[1][0] != v0:
                return None, None, 0.0, {**last, "reason": "conflict",
                                         "values": [(r[2], r[0])
                                                    for r in val_vote]}
            val = v0
        if pct_vote:
            p0 = pct_vote[0][0]
            if len(pct_vote) >= 2 and abs(pct_vote[1][0] - p0) > 1e-9:
                pct = None
            else:
                pct = p0
        conf = min([c for _v, c, _r in val_vote] or [0.0])
        return val, pct, conf, last


def _join_int(cls, min_conf):
    """连续一串可信数字 -> int

    停止条件: 置信度不足 / 与次优太近 / **高度明显超出数字带** (括号比数字高)
    """
    chars, confs = [], []
    h_ref = 0
    for c in cls:
        if c["char"] is None or c["conf"] < min_conf:
            break
        if c["margin"] < MIN_MARGIN:
            break
        h = c["h"]
        if h_ref and (h > h_ref * 1.15 or h < h_ref * 0.72):
            break
        if not h_ref:
            h_ref = h
        chars.append(c["char"])
        confs.append(c["conf"])
    if not chars:
        return None, 0.0, "no-digits"
    try:
        return int("".join(chars)), float(min(confs)), None
    except ValueError:
        return None, 0.0, "bad-digits"


def _split_pair(cls, min_conf):
    """字块序列 -> (经验值, 百分比, 置信度, info)

    分组: 不可信/不像数字/比数字更高 -> 分隔符 ('[', ']', '%')
    小数点: 又矮又窄的块
    """
    groups, cur = [], []
    hmed = 0
    hs = sorted(x["h"] for x in cls)
    if hs:
        hmed = hs[len(hs) // 2]
    for c in cls:
        h = c["h"]
        is_dot = hmed and h <= hmed * 0.45 and c["box"][2] <= hmed * 0.55
        if is_dot:
            cur.append({**c, "char": ".", "conf": 1.0})
            continue
        too_tall = hmed and h > hmed * 1.15
        bad = (c["char"] is None or c["conf"] < min_conf
               or c["margin"] < MIN_MARGIN or too_tall)
        if bad:
            if cur:
                groups.append(cur)
                cur = []
            continue
        cur.append(c)
    if cur:
        groups.append(cur)
    texts = []
    for g in groups:
        s = "".join(x["char"] for x in g)
        texts.append((s, min(x["conf"] for x in g)))
    val = pct = None
    for s, _c in texts:
        if "." not in s and s.isdigit():
            val = int(s)
            break
    for s, _c in texts:
        if "." in s:
            try:
                pct = float(s)
            except ValueError:
                pct = None
            break
    if pct is None:
        for s, _c in texts:
            if s.isdigit() and len(s) <= 2 and val is not None and s != str(val):
                try:
                    pct = float(s)
                except ValueError:
                    pct = None
                break
    conf = min([c for _s, c in texts] or [0.0])
    return val, pct, conf, {"groups": [t[0] for t in texts],
                            "boxes": len(cls)}