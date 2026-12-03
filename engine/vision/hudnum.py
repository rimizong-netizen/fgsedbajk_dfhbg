# -*- coding: utf-8 -*-
"""HUD 数字读数: 等宽切片 + 1:1 灰度模板 (不做二值化/不放大)

用户真实截图实测结论:
  · 等级区 33x22, 数字只有 ~7~10px 高、笔画 1~3px、白字压在橙色面板上
  · 现有流程(二值化+放大+投影分段)在这个尺寸上会把字切成竖条, 判不出来

新做法 (HudNumber):
  1. 用"亮+低饱和"大体找到墨迹左右边界 -> 得到 span
  2. 等宽字体: pitch = span / 位数, phase = 左边界
  3. 按 pitch/phase 切出 N 个**灰度小窗**直接当模板 (1:1, 不放大不变形)
  4. 读数: 用同样的 pitch/phase 切窗, 每个窗与模板做 TM_CCOEFF_NORMED
     -> 单调而且对压色/抗锯齿都稳; 遇到空白窗就停
  · pitch/phase 落到 <root>/_hud.json, 每张图一次, 永久生效
"""
from __future__ import annotations

import json
import os

import cv2
import numpy as np

TPL = 24          # 模板归一化边长
MIN_SCORE = 0.55  # 单字匹配下限
MIN_MARGIN = 0.02


def _load_json(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _save_json(p, d):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass


def ink_span(roi, v_min=140, s_max=150):
    """白字墨迹的左右边界 (None 表示没有墨)"""
    if roi is None or roi.size == 0:
        return None
    if roi.ndim == 3:
        hsv = cv2.cvtColor(roi[:, :, :3], cv2.COLOR_BGR2HSV)
        m = ((hsv[:, :, 2] >= v_min) & (hsv[:, :, 1] <= s_max))
    else:
        g = roi
        t = max(120, int(np.percentile(g, 85)))
        m = g >= t
    if not m.any():
        return None
    cols = np.where(m.any(axis=0))[0]
    rows = np.where(m.any(axis=1))[0]
    return int(cols.min()), int(cols.max()), int(rows.min()), int(rows.max())


def value_span(roi, v_min=140, s_max=150):
    """数值段的左右边界: 遇到"比数字更高"的括号列就截断

    实测经验区: '151365[51.45%]' 里 '[' ']' 是**贯穿整高**的,
    而数字只占中间 ~11px -> 用"列高 > 1.2 x 数字列高中位数"找括号。
    """
    if roi is None or roi.size == 0:
        return None
    if roi.ndim == 3:
        hsv = cv2.cvtColor(roi[:, :, :3], cv2.COLOR_BGR2HSV)
        m = ((hsv[:, :, 2] >= v_min) & (hsv[:, :, 1] <= s_max))
    else:
        t = max(120, int(np.percentile(roi, 85)))
        m = roi >= t
    if not m.any():
        return None
    cols = np.where(m.any(axis=0))[0]
    x0, x1 = int(cols.min()), int(cols.max())
    rows = np.where(m.any(axis=1))[0]
    y0, y1 = int(rows.min()), int(rows.max())
    # 括号 = **又高又细**的列 (贯穿整高, 宽度 1~2px)
    H = y1 - y0 + 1
    for x in range(x0 + 1, x1 + 1):
        col = m[y0:y1 + 1, x]
        # 括号是**贯穿满高**的细竖线; 数字有字身高度, 到不了满高
        if float(col.sum()) >= H * 0.92:
            return x0, max(x0 + 2, x - 1), y0, y1
    return x0, x1, y0, y1


def _ink_mask(roi, v_min=140, s_max=150):
    if roi is None or roi.size == 0:
        return None
    if roi.ndim == 3:
        hsv = cv2.cvtColor(roi[:, :, :3], cv2.COLOR_BGR2HSV)
        return ((hsv[:, :, 2] >= v_min) & (hsv[:, :, 1] <= s_max))
    t = max(120, int(np.percentile(roi, 85)))
    return roi >= t


def pitch_from_runs(roi, v_min=140, s_max=150):
    """估计等宽步进: 列游程宽度的中位数 + 间隙

    游戏 HUD 数字等宽: 每个数字就是一段有墨的列游程; 括号/百分号也是各自游程,
    但**中位数**只会取到数字的宽度(数字数量最多) -> 步进稳。
    """
    if roi is None or roi.size == 0:
        return None
    if roi.ndim == 3:
        hsv = cv2.cvtColor(roi[:, :, :3], cv2.COLOR_BGR2HSV)
        m = ((hsv[:, :, 2] >= v_min) & (hsv[:, :, 1] <= s_max))
    else:
        t = max(120, int(np.percentile(roi, 85)))
        m = roi >= t
    if not m.any():
        return None
    ink = m.any(axis=0)
    runs, x = [], 0
    W = len(ink)
    while x < W:
        if not ink[x]:
            x += 1
            continue
        a = x
        while x < W and ink[x]:
            x += 1
        runs.append(x - a)
    if not runs:
        return None
    widths = sorted(runs)
    med = float(widths[len(widths) // 2])
    if med < 2:
        med = float(max(runs))
    # 间隙通常是 1px; 太宽的游程(粘连)按中位数算
    return max(3.0, med + 1.0)


def _norm(gray_patch):
    if gray_patch is None or gray_patch.size == 0:
        return None
    g = cv2.resize(gray_patch, (TPL, TPL), interpolation=cv2.INTER_AREA)
    g = g.astype(np.float32)
    g -= g.mean()
    sd = g.std()
    if sd > 1e-3:
        g /= sd
    return g.astype(np.float32)


def best_pitch(gray, x0, y0, y1, txt, span_x1):
    """用"同一个数字在不同位置必须长得像"来反推等宽步进

    txt 里出现两次以上的字符 -> 它们的小窗应高度相似; 取相似度最高的 pitch。
    没有重复字符时退回 (span / 位数)。
    """
    n = len(txt)
    from collections import Counter
    rep = [c for c, k in Counter(txt).items() if k >= 2]
    lo = max(3.0, (span_x1 - x0 + 1) / (n * 1.6))
    hi = max(4.0, (span_x1 - x0 + 1) / max(1.0, n - 1))
    best_p, best_s = None, -2.0
    if rep:
        p = lo
        while p <= hi + 1e-6:
            wins = []
            ok = True
            for i in range(n):
                a = int(round(x0 + i * p))
                b = int(round(x0 + (i + 1) * p))
                if b > gray.shape[1]:
                    ok = False
                    break
                w = _norm(gray[max(0, y0):y1 + 1, a:b])
                if w is None:
                    ok = False
                    break
                wins.append(w)
            if ok:
                scs = []
                for c in rep:
                    idx = [i for i, ch in enumerate(txt) if ch == c]
                    for i in range(len(idx)):
                        for j in range(i + 1, len(idx)):
                            scs.append(float((wins[idx[i]] * wins[idx[j]]).mean()))
                if scs:
                    sc = float(sum(scs) / len(scs))
                    if sc > best_s:
                        best_s, best_p = sc, p
            p += 0.5
        if best_p is not None and best_s > 0.5:
            return float(best_p)
    return float((span_x1 - x0 + 1) / float(n))


class HudNumber:
    """等级/经验这类"等宽 HUD 数字"的专用读数器"""

    def __init__(self, root):
        self.root = root
        self.meta_p = os.path.join(root, "_hud.json")
        self.meta = _load_json(self.meta_p)       # {name: {pitch, phase, n}}
        self.tpl = {}                             # {name: {char: [np.ndarray]}}
        self._load_tpl()

    # ------------------------------------------------------------ 存取
    def _tpl_dir(self, name):
        return os.path.join(self.root, "_hud", name)

    def _load_tpl(self):
        self.tpl = {}
        for name in list(self.meta.keys()):
            d = self._tpl_dir(name)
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
                    if im is None:
                        continue
                    if im.shape != (TPL, TPL):
                        im = cv2.resize(im, (TPL, TPL),
                                        interpolation=cv2.INTER_AREA)
                    a = im.astype(np.float32)
                    a -= a.mean()
                    sd = a.std()
                    if sd > 1e-3:
                        a /= sd
                    lst.append(a)
                if lst:
                    per[ch] = lst
            if per:
                self.tpl[name] = per

    def save(self):
        _save_json(self.meta_p, self.meta)
        for name, per in self.tpl.items():
            d = self._tpl_dir(name)
            os.makedirs(d, exist_ok=True)
            for ch, lst in per.items():
                pd = os.path.join(d, ch)
                os.makedirs(pd, exist_ok=True)
                for i, a in enumerate(lst):
                    img = a * 40.0 + 128.0
                    img = np.clip(img, 0, 255).astype(np.uint8)
                    ok, enc = cv2.imencode(".png", img)
                    if ok:
                        enc.tofile(os.path.join(pd, "t%02d.png" % i))

    # ------------------------------------------------------------ 学
    def _learn_with(self, roi, txt, pitch, name, phase=None):
        """按给定步进学一遍 (返回 学到数, 且把模板写进 self.tpl[name])"""
        sp = ink_span(roi)
        if sp is None:
            return 0, 0
        x0, x1, y0, y1 = sp
        if phase is not None:
            x0 = int(round(phase))
        gray = roi if roi.ndim == 2 else cv2.cvtColor(roi[:, :, :3],
                                                      cv2.COLOR_BGR2GRAY)
        per = self.tpl.setdefault(name, {})
        got = 0
        for i, ch in enumerate(txt):
            a = int(round(x0 + i * pitch))
            b = int(round(x0 + (i + 1) * pitch))
            if b > gray.shape[1]:
                break
            t = _norm(gray[max(0, y0):y1 + 1, a:b])
            if t is None:
                continue
            lst = per.setdefault(ch, [])
            if any(float((t * o).mean()) > 0.98 for o in lst):
                continue
            if len(lst) < 6:
                lst.append(t)
                got += 1
        self.meta[str(name)] = {"pitch": float(pitch), "phase": float(x0),
                                "n": len(txt), "y0": int(y0), "y1": int(y1)}
        return got, len(txt)

    def _score(self, roi, txt, name):
        """回读并与 txt 比对 -> 分数 (完全一致 2, 前缀 1, 否则 0)"""
        v, c = self.read(roi, name)
        if v is None:
            return 0.0
        if str(v) == str(txt):
            return 2.0 + min(0.5, float(c))
        if str(txt).startswith(str(v)) and len(str(v)) >= max(1, len(str(txt)) - 2):
            return 1.0
        return 0.0

    def learn(self, roi, value, name, pitch=None):
        """学一块 HUD 数字区域 (会自动搜出最合适的等宽步进)

        value: 你看到的数字 (如 "151365")
        pitch: 手填步进(px); None=自动搜索
        """
        txt = str(value).strip().replace(",", "")
        if not txt.isdigit() or not txt:
            return 0, 0
        sp = ink_span(roi)
        if sp is None:
            return 0, 0
        x0, x1, y0, y1 = sp
        n = len(txt)
        span = x1 - x0 + 1
        cands = []
        if pitch:
            cands = [float(pitch)]
        else:
            base = span / float(n)
            cands.append(base)
            pr = pitch_from_runs(roi)
            if pr:
                for g in (-1.0, 0.0, 0.5, 1.0, 1.5, 2.0):
                    cands.append(max(2.0, pr + g))
            for k in (0.5, 1.0):
                cands.append(max(2.0, span / (n + k)))
                cands.append(max(2.0, span / max(1.0, n - k)))
            # 组合框 (数值[百分比%]): 逐个"满高细列"当候选截断点, 用它算步进
            try:
                _m = _ink_mask(roi)
                if _m is not None:
                    Hh = y1 - y0 + 1
                    for _x in range(x0 + 2, x1 + 1):
                        if float(_m[y0:y1 + 1, _x].sum()) >= Hh * 0.92:
                            cands.append(max(2.0, (_x - x0) / float(n)))
            except Exception:  # noqa: BLE001
                pass
        best = None
        _phases = [None]
        if not pitch:
            _phases = [None] + [x0 + d for d in (0.5, 1.0, 1.5, 2.0, 3.0)]
        for _ph in _phases:
            for p in sorted({round(c, 2) for c in cands if c >= 2}):
                save_tpl = {kk: {c: list(v) for c, v in vv.items()}
                            for kk, vv in self.tpl.items()}
                save_meta = dict(self.meta)
                self.tpl.pop(name, None)
                got, segs = self._learn_with(roi, txt, p, name, phase=_ph)
                sc = self._score(roi, txt, name) if got else 0.0
                if best is None or sc > best[0]:
                    best = (sc, p, got, segs, self.tpl.get(name),
                            self.meta.get(name), _ph)
                # 回滚, 只保留最优
                self.tpl = save_tpl
                self.meta = save_meta
        if best is None:
            return 0, n
        sc, p, got, segs, per, meta, _ph = best
        if per:
            self.tpl[name] = per
        if meta:
            if _ph is not None:
                meta["phase"] = float(_ph)
            self.meta[name] = meta
        if got:
            self.save()
        try:
            self.dump_slices(roi, name, txt)
        except Exception:  # noqa: BLE001
            pass
        return got, segs

    def dump_slices(self, roi, name, txt=""):
        """把"按当前步进切出来的窗"画成一张图, 便于人眼核对 (logs/)"""
        sp = ink_span(roi)
        m = self.meta.get(name) or {}
        pitch = float(m.get("pitch") or 0)
        if sp is None or pitch < 2:
            return ""
        x0, x1, y0, y1 = sp
        gray = roi if roi.ndim == 2 else cv2.cvtColor(roi[:, :, :3],
                                                      cv2.COLOR_BGR2GRAY)
        vis = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        vis = cv2.resize(vis, (vis.shape[1] * 4, vis.shape[0] * 4),
                         interpolation=cv2.INTER_NEAREST)
        i = 0
        x = x0
        while x < x1 + 1 and i < 20:
            a, b = int(round(x * 4)), int(round((x + pitch) * 4))
            cv2.line(vis, (a, 0), (a, vis.shape[0]), (0, 0, 255), 1)
            x += pitch
            i += 1
        cv2.line(vis, (int(round((x) * 4)), 0),
                 (int(round((x) * 4)), vis.shape[0]), (0, 0, 255), 1)
        d = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "logs")
        try:
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, f"ocr_slices_{name}.png")
            ok, enc = cv2.imencode(".png", vis)
            if ok:
                enc.tofile(p)
                print(f"[ocr] 切片预览: {p}  (期望 {txt}, 步进 {pitch:.1f}px)")
                return p
        except Exception:  # noqa: BLE001
            pass
        return ""

    # ------------------------------------------------------------ 读
    def read(self, roi, name):
        """-> (数值, 置信度)"""
        per = self.tpl.get(str(name))
        if not per:
            return None, 0.0
        gray = roi if roi.ndim == 2 else cv2.cvtColor(roi[:, :, :3],
                                                      cv2.COLOR_BGR2GRAY)
        # 读数与学习必须用**同一个**起点: 都用 ink_span
        # (以前读数走 value_span 会按"满高细列"截断, 两位数时把起点截丢 -> 只读出第一位)
        sp = ink_span(roi)
        if sp is None:
            return None, 0.0
        x0, x1, y0, y1 = sp
        m = self.meta.get(str(name)) or {}
        pitch = float(m.get("pitch") or 0)
        if pitch < 3:
            return None, 0.0
        out, confs = [], []
        h_ref = 0
        x = float(x0)
        guard = 0
        _cap = int(m.get("n") or 0) + 2
        while x < x1 + 1 and guard < max(3, _cap):
            guard += 1
            a = int(round(x))
            b = int(round(x + pitch))
            if b > gray.shape[1]:
                break
            patch = gray[max(0, y0):y1 + 1, a:b]
            if patch.size == 0 or float(patch.std()) < 3.0:
                break                      # 空白窗 -> 数字结束
            t = _norm(patch)
            if t is None:
                break
            best, best_c, second = -2.0, None, -2.0
            for ch, lst in per.items():
                for o in lst:
                    sc = float((t * o).mean())
                    if sc > best:
                        second = best
                        best, best_c = sc, ch
                    elif sc > second:
                        second = sc
            if best_c is None or best < MIN_SCORE:
                break
            if best - second < MIN_MARGIN:
                break
            out.append(best_c)
            confs.append(best)
            x += pitch
        if not out:
            return None, 0.0
        try:
            return int("".join(out)), float(min(confs))
        except ValueError:
            return None, 0.0

    # ------------------------------------------------------------ 小数 (百分比)
    def learn_float(self, roi, value, name):
        """学"带小数的 HUD 数字" (如 51.45): 点号不建模板, 靠几何判定"""
        txt = str(value).strip().replace(",", "")
        if not txt or not any(ch.isdigit() for ch in txt):
            return 0, 0
        n = len([ch for ch in txt if ch.isdigit()])
        # 只学数字, 用 value 的数字序列 + 自己的跨度
        digits_only = "".join(ch for ch in txt if ch.isdigit())
        # 百分比区里既有数字又有点; 用整体 ink_span 与数字个数估步进
        sp = ink_span(roi)
        if sp is None:
            return 0, 0
        x0, x1, y0, y1 = sp
        pitch = (x1 - x0 + 1) / float(max(1, n + (1 if "." in txt else 0)))
        got, segs = self._learn_with(roi, digits_only, pitch, name)
        self.meta[str(name)].update({"kind": "float", "n": n})
        self.save()
        try:
            self.dump_slices(roi, name, txt)
        except Exception:  # noqa: BLE001
            pass
        return got, segs

    def read_float(self, roi, name):
        """-> (float, 置信度); 点号按"又矮又窄的窗"判定"""
        m = self.meta.get(str(name)) or {}
        per = self.tpl.get(str(name))
        if not per:
            return None, 0.0
        pitch = float(m.get("pitch") or 0)
        if pitch < 2:
            return None, 0.0
        gray = roi if roi.ndim == 2 else cv2.cvtColor(roi[:, :, :3],
                                                      cv2.COLOR_BGR2GRAY)
        sp = ink_span(roi)
        if sp is None:
            return None, 0.0
        x0, x1, y0, y1 = sp
        H = y1 - y0 + 1
        chars, confs = [], []
        h_ref = 0
        x = float(x0)
        guard = 0
        cap = int(m.get("n") or 0) + 3
        while x < x1 + 1 and guard < max(3, cap):
            guard += 1
            a = int(round(x))
            b = int(round(x + pitch))
            if b > gray.shape[1]:
                break
            sub = gray[max(0, y0):y1 + 1, a:b]
            if sub.size == 0 or float(sub.std()) < 3.0:
                break
            # 点号: 只占下半部
            rows = np.where((sub > max(120, int(np.percentile(sub, 85)))).any(axis=1))[0]
            if rows.size and (rows.max() - rows.min() + 1) <= H * 0.45:
                chars.append(".")
                x += pitch
                continue
            # 括号比数字高: 窗内墨迹高度明显超过前面数字的高度 -> 数值到此结束
            _thr = max(120, int(np.percentile(sub, 85)))
            _r = np.where((sub >= _thr).any(axis=1))[0]
            _hh = int(_r.max() - _r.min() + 1) if _r.size else 0
            if _hh and h_ref and _hh > h_ref * 1.35:
                break
            if _hh and not h_ref:
                h_ref = _hh
            t = _norm(sub)
            if t is None:
                break
            best, best_c, second = -2.0, None, -2.0
            for ch, lst in per.items():
                for o in lst:
                    sc = float((t * o).mean())
                    if sc > best:
                        second = best
                        best, best_c = sc, ch
                    elif sc > second:
                        second = sc
            if best_c is None or best < MIN_SCORE or best - second < MIN_MARGIN:
                break
            chars.append(best_c)
            confs.append(best)
            x += pitch
        if not chars:
            return None, 0.0
        try:
            return float("".join(chars)), float(min(confs) if confs else 0.0)
        except ValueError:
            return None, 0.0

    def coverage(self, name):
        return len(self.tpl.get(str(name)) or {})

    def missing(self, name):
        per = self.tpl.get(str(name)) or {}
        return [d for d in "0123456789" if d not in per]