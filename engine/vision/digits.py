# -*- coding: utf-8 -*-
"""数字 OCR —— 用**你自己的游戏截图**学出来的模板读数字

为什么不用现成 OCR: 游戏字体固定、背景深、文字白, 而且换个分辨率的通用 OCR
识别率立刻掉。这里沿用项目一贯做法 —— 模板全部来自本机画面, 灰度 CCOEFF。

用法(三步):
  1. 在画面上框一块**只含数字**的区域 (等级 / 经验值)
  2. 把当下看到的数字原样敲进去 (例如 "101" 或 "1234")
  3. `learn()` 自动按连通域切分 -> 每个字块贴上对应数字 -> 存成模板

之后 `read()` 就能把这块区域的数字读出来; 读不出/置信度低一律返回 None,
宁可空着也不乱报 (与怪物识别同一条原则)。
"""
from __future__ import annotations

import io
import json
import os

import cv2
import numpy as np

TPL_W, TPL_H = 20, 28          # 归一化后的模板尺寸
MIN_CONF = 0.62                # 单字匹配置信度下限
MIN_SEP = 0.014               # 单字分高差 (前二名差距小于它 -> 判"看不清")


def _to_gray(img):
    if img is None:
        return None
    if img.ndim == 2:
        return img
    if img.shape[2] == 4:
        return cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


V_MIN = 150          # 白字: 亮度下限 (留出抗锯齿边缘, 否则笔画断成虚线)
S_MAX = 140          # 白字: 饱和度上限 (橙色面板 S≈200 -> 排除)


def _white_mask(bgr):
    """亮 + 低饱和 = 白字 -> 掩膜 (彩色输入用; 灰图请用 _mask_from)"""
    if bgr is None or bgr.size == 0:
        return None
    if bgr.ndim == 2:
        return _mask_from(bgr)
    hsv = cv2.cvtColor(bgr[:, :, :3], cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2]
    sat = hsv[:, :, 1]
    _vthr = V_MIN              # 固定阈值: 面板再亮也压不过 S<=140
    m = ((v >= _vthr) & (sat <= S_MAX)).astype(np.uint8) * 255
    if m.shape[0] >= 12:
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return _strip_border_lines(m)


def _strip_border_lines(m):
    """去掉**连续长直线** (面板边框/分割线), 保留字形笔画

    以前用"某列墨量>60%就清零" -> 会把数字的竖直笔画一起擦掉(实测把 '4' 擦碎)。
    现在用形态学开运算找"长度 > 70% 尺度的直线", 再从掩膜里减掉:
    笔画是短的/弯的, 不会被识别成直线。
    """
    if m is None or m.size == 0:
        return None
    H, W = m.shape[:2]
    if H < 8 or W < 8:
        return m
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(6, int(H * 0.7))))
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, int(W * 0.7)), 1))
    lines = cv2.bitwise_or(cv2.morphologyEx(m, cv2.MORPH_OPEN, vk),
                           cv2.morphologyEx(m, cv2.MORPH_OPEN, hk))
    if int((lines > 0).sum()) == 0:
        return m
    # 只减"远离字高中心"的直线? 简化: 直接减, 但保留与直线重叠的粗块
    out = cv2.subtract(m, lines)
    if int((out > 0).sum()) < 0.25 * int((m > 0).sum()):
        return m                 # 减太狠就放弃(说明那条"线"其实是字)
    return out


def _scale_of(h):
    """ROI 高度 -> 放大倍数 (归一化到 48px, 最大 8 倍)"""
    return min(8, max(1, int(round(48.0 / max(1, int(h))))))


def _prep(roi):
    """ROI -> (掩膜, 放大倍数)。掩膜坐标 = 放大后的坐标, 全流程统一用它。

    顺序很关键: **先在原始分辨率取白字**, 再裁墨迹外框, 最后整数倍放大掩膜。
    """
    if roi is None or roi.size == 0:
        return None, 1
    m = _white_mask(roi) if roi.ndim == 3 else _mask_from(roi)
    if m is None:
        return None, 1
    ys, xs = np.where(m > 0)
    if len(xs) == 0:
        return m, 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    m = m[y0:y1, x0:x1]
    gh = m.shape[0]
    f = min(8, max(1, int(round(40.0 / max(1, gh)))))
    if f > 1:
        m = cv2.resize(m, (m.shape[1] * f, m.shape[0] * f),
                       interpolation=cv2.INTER_NEAREST)
        if m.shape[0] >= 16:
            m = cv2.morphologyEx(m, cv2.MORPH_OPEN,
                                 np.ones((2, 2), np.uint8))
    m = _strip_border_lines(m)
    return m, f


def _mask_from(gray):
    """白字 -> 二值 (不用 Otsu: 小图上会被面板灰度带偏)

    thr = max(160, mean + 0.5*(p98-mean)) —— 白字(240+)过, 面板(120~150)不过。
    """
    if gray is None or gray.size == 0:
        return None
    _mu = float(gray.mean())
    _hi = float(np.percentile(gray, 98))
    _t = max(160.0, _mu + 0.5 * (_hi - _mu))
    _x, m = cv2.threshold(gray, int(min(250, _t)), 255, cv2.THRESH_BINARY)
    if gray.shape[0] >= 12:          # 太小的字不能开运算 (细笔画会被腐蚀掉)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return _strip_border_lines(m)


def _prepare(roi):
    """HUD 小字 -> 放大到可识别尺寸 (高度 < 24px 时放大 3 倍)"""
    g = _to_gray(roi)
    if g is None or g.size == 0:
        return None
    # 归一化到 48px 高 (7px 的小字放大 7 倍; 正常 14px 放大 3.4 倍)
    _f = max(1, int(round(48.0 / max(1, g.shape[0]))))
    _f = min(_f, 8)
    if _f > 1:
        g = cv2.resize(g, (max(8, g.shape[1] * _f), max(8, g.shape[0] * _f)),
                       interpolation=cv2.INTER_CUBIC)
    return g


PITCH_FILE = "_pitch.json"


def _load_pitch(root):
    try:
        p = os.path.join(root, PITCH_FILE)
        d = json.load(io.open(p, encoding="utf-8"))
        return {str(k): float(v) for k, v in (d or {}).items() if float(v) > 1}
    except Exception:  # noqa: BLE001
        return {}


def windows_by_pitch(roi, pitch, n_max=12):
    """按等宽步进从左切片 -> [(x, y, w, h)] (原始尺度)"""
    if roi is None or roi.size == 0:
        return []
    W = roi.shape[1]
    m, _f = _prep(roi)
    if m is None:
        return []
    out, x = [], 0.0
    while x < W and len(out) < n_max:
        x0, x1 = int(round(x)), int(round(x + pitch))
        if x1 > W or x0 >= x1:
            break
        sub = m[:, x0:x1]
        if float((sub > 0).sum()) / float(max(1, sub.size)) < 0.01:
            break
        rows = np.where((sub > 0).any(axis=1))[0]
        if rows.size == 0:
            break
        out.append((x0, int(rows.min()), x1 - x0,
                    int(rows.max() - rows.min() + 1)))
        x += pitch
    return out


def segment_float(roi):
    """小数/百分比用: 保留小块 (小数点), 但不保留贴边的宽扁块"""
    return segment(roi, keep_ratio=0.08)


def segment(roi, keep_ratio=0.5):
    """切成单字块 -> [(x, y, w, h)]  (按 x 从左到右)

    用**列投影**而不是连通域: 游戏字体 7px 高时, '4' 这类字会被拆成两块笔画,
    连通域法会把一个数字数成两个; 列投影按"有墨的列"切, 天然对齐字符格。
    返回的坐标是**放大后**图里的坐标 (调用方用同一个 _prepare 结果即可)。
    """
    m, _f = _prep(roi)
    if m is None or m.size == 0:
        return []
    if m is None:
        return []
    H, W = m.shape[:2]
    cols = (m > 0).sum(axis=0)
    ink = cols > 0
    runs = []
    x = 0
    while x < W:
        if not ink[x]:
            x += 1
            continue
        x0 = x
        while x < W and ink[x]:
            x += 1
        runs.append((x0, x - 1))
    if not runs:
        return []
    # 间隙 <=1 像素的相邻 run 合并 (细笔画被分开的情况)
    merged = [runs[0]]
    for a, b in runs[1:]:
        if a - merged[-1][1] <= 1:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    # 收集候选 (先不按高度筛; 高度基准要用这一块里最高的字来定)
    raw = []
    for a, b in merged:
        sub = m[:, a:b + 1]
        rows = np.where((sub > 0).any(axis=1))[0]
        if rows.size == 0:
            continue
        y0, y1 = int(rows.min()), int(rows.max())
        w = b - a + 1
        h = y1 - y0 + 1
        if h < 3 or w < 2:
            continue
        raw.append((a, y0, w, h))
    if not raw:
        return []
    # 用最高字做基准: >= 最高 * keep_ratio 才算数字
    # (ROI 上下有留白时, 用整图高度做基准会把字全过滤掉 —— 实测 7px 字被筛成 0)
    hmax = max(b[3] for b in raw)
    boxes = [b for b in raw
             if b[3] >= hmax * keep_ratio and b[2] <= hmax * 1.6]
    # 太宽的 run 多半是两个数字粘在一起 -> 按中位数宽度拆
    if len(boxes) >= 2:
        widths = sorted(b[2] for b in boxes)
        med = widths[len(widths) // 2]
        out = []
        for (x0, y0, w, h) in boxes:
            if med > 2 and w > med * 2.2:
                n = int(round(w / float(med)))
                step = w / float(max(1, n))
                for k in range(n):
                    out.append((int(x0 + k * step), y0,
                                max(2, int(step)), h))
            else:
                out.append((x0, y0, w, h))
        boxes = out
    boxes.sort(key=lambda b: b[0])
    return boxes


def _norm_mask(m):
    """二值块 -> 固定尺寸模板 (与 _norm 相同, 但不重复求阈值)"""
    if m is None or m.size == 0:
        return None
    ys, xs = np.where(m > 0)
    if len(xs) == 0:
        return None
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    glyph = m[y0:y1, x0:x1]
    h, w = glyph.shape[:2]
    s = min((TPL_W - 4) / float(w), (TPL_H - 4) / float(h))
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    glyph = cv2.resize(glyph, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((TPL_H, TPL_W), np.uint8)
    ox, oy = (TPL_W - nw) // 2, (TPL_H - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = glyph
    return canvas


def _norm(gray_patch):
    """单字块 -> 固定尺寸灰度 (背景置黑, 笔画置白)"""
    g = _to_gray(gray_patch)
    m = _mask_from(g) if g is not None else None
    if m is None:
        return None
    ys, xs = np.where(m > 0)
    if len(xs) == 0:
        return None
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    glyph = m[y0:y1, x0:x1]
    # 等比缩放 + 居中贴到 TPL_W x TPL_H
    h, w = glyph.shape[:2]
    s = min((TPL_W - 4) / float(w), (TPL_H - 4) / float(h))
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    glyph = cv2.resize(glyph, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((TPL_H, TPL_W), np.uint8)
    ox, oy = (TPL_W - nw) // 2, (TPL_H - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = glyph
    return canvas


def _default_root():
    """模板目录: 固定在本模块旁边 (与 CWD 无关, exe/源码都一致)"""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "digits")


class DigitOCR:
    """0-9 模板集 + 读数字"""

    def __init__(self, root=None, min_conf=MIN_CONF):
        self.root = root or _default_root()
        self.min_conf = float(min_conf)
        self.tpl = {}                 # {"0": [img,...], ...}
        self.pitch = {}               # {ROI名: 等宽步进(原始像素)}
        self.load()

    # ------------------------------------------------------------ 存取
    def load(self):
        self.tpl = {}
        if not os.path.isdir(self.root):
            return 0
        for d in sorted(os.listdir(self.root)):
            p = os.path.join(self.root, d)
            if not os.path.isdir(p) or not d.isdigit():
                continue
            lst = []
            for f in sorted(os.listdir(p)):
                if not f.lower().endswith((".png", ".bmp")):
                    continue
                im = cv2.imdecode(np.fromfile(os.path.join(p, f),
                                              dtype=np.uint8),
                                  cv2.IMREAD_GRAYSCALE)
                if im is None:
                    continue
                if im.shape != (TPL_H, TPL_W):
                    im = cv2.resize(im, (TPL_W, TPL_H),
                                    interpolation=cv2.INTER_AREA)
                lst.append(im)
            if lst:
                self.tpl[d] = lst
        self.pitch = _load_pitch(self.root)
        try:
            meta = os.path.join(self.root, "_meta.json")
            if os.path.isfile(meta):
                with open(meta, encoding="utf-8") as f:
                    self.min_conf = float(json.load(f).get("min_conf",
                                                           self.min_conf))
        except Exception:  # noqa: BLE001
            pass
        return len(self.tpl)

    def save(self):
        os.makedirs(self.root, exist_ok=True)
        for d, lst in self.tpl.items():
            pd = os.path.join(self.root, d)
            os.makedirs(pd, exist_ok=True)
            for i, im in enumerate(lst):
                ok, enc = cv2.imencode(".png", im)
                if ok:
                    enc.tofile(os.path.join(pd, f"t{i:02d}.png"))
        try:
            with open(os.path.join(self.root, "_meta.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"min_conf": self.min_conf}, f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ 学
    def learn(self, roi, value, name=None):
        """用"这块区域的数字就是 value"来学模板。

        返回 (学到的字符数, 段数); 段数与数字位数对不上就不学 (防止框偏了污染模板)。
        """
        txt = str(value).strip().replace(",", "").replace(" ", "")
        if not txt:
            return 0, 0
        _pitch_used = False
        boxes = segment(roi)
        # 投影切不准 (边框/贴字/字太小) -> 等宽切窗兜底: 游戏 HUD 数字是等宽的
        if len(boxes) != len(txt):
            _m0, _f0 = _prep(roi)
            if _m0 is not None:
                _cols = np.where((_m0 > 0).any(axis=0))[0]
                if _cols.size >= 2:
                    _span = (_cols.max() - _cols.min() + 1) / float(_f0)
                    _pitch = max(2.0, _span / float(len(txt)))
                    _wb = windows_by_pitch(roi, _pitch, n_max=len(txt))
                    if len(_wb) == len(txt):
                        boxes = _wb
                        _pitch_used = True
                        if name:
                            self.pitch[str(name)] = float(_pitch)
        # 仍然对不上 -> 不学 (防止把错位的字教进模板)
        if len(boxes) != len(txt):
            return 0, len(boxes)
        _m, _f = _prep(roi)
        if _pitch_used:
            # 等宽切窗给的是**原始尺度** -> 换算到放大尺度 (只换算一次!)
            boxes = [(x * _f, y * _f, w * _f, h * _f) for (x, y, w, h) in boxes]
        got = 0
        for (x, y, w, h), ch in zip(boxes, txt):
            if not ch.isdigit():
                continue
            patch = _norm_mask(_m[y:y + h, x:x + w]) if _m is not None else None
            if patch is None:
                continue
            lst = self.tpl.setdefault(ch, [])
            # 去重: 与已有模板几乎一样就不重复存
            if any(float(cv2.matchTemplate(patch, t, cv2.TM_CCOEFF_NORMED)[0][0])
                   > 0.985 for t in lst):
                continue
            if len(lst) < 6:
                lst.append(patch)
                got += 1
        self.save()
        if name and name in self.pitch:
            try:
                with open(os.path.join(self.root, PITCH_FILE), "w",
                          encoding="utf-8") as _pf:
                    json.dump(self.pitch, _pf, ensure_ascii=False, indent=1)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._last_selfcheck = self.read(roi, name=name)
        except Exception:  # noqa: BLE001
            self._last_selfcheck = None
        return got, len(boxes)

    # ------------------------------------------------------------ 读
    def read(self, roi, name=None):
        """-> (数值, 置信度) ; 读不出返回 (None, 0.0)

        有该 ROI 的等宽步进 -> 用等宽切窗 (边框/贴字时更稳); 否则列投影。
        """
        if not self.tpl:
            return None, 0.0
        boxes = []
        _f = 1
        _g0 = _to_gray(roi)
        if _g0 is not None:
            _f = max(1, int(round(48.0 / max(1, _g0.shape[0]))))
        if name and self.pitch.get(str(name)):
            boxes = windows_by_pitch(roi, float(self.pitch[str(name)]))
            if boxes and _f > 1:
                boxes = [(x * _f, y * _f, w * _f, h * _f)
                         for (x, y, w, h) in boxes]   # 原始 -> 放大 (仅此处一次)
        if not boxes:
            boxes = segment(roi)
        if not boxes:
            return None, 0.0
        _mm, _f = _prep(roi)
        out, confs = [], []
        for (x, y, w, h) in boxes:
            patch = _norm_mask(_mm[y:y + h, x:x + w]) if _mm is not None else None
            if patch is None:
                break
            best, best_d, second = 0.0, None, 0.0
            for d, lst in self.tpl.items():
                for t in lst:
                    sc = float(cv2.matchTemplate(patch, t,
                                                 cv2.TM_CCOEFF_NORMED)[0][0])
                    if sc > best:
                        second = best
                        best, best_d = sc, d
                    elif sc > second:
                        second = sc
            # 只认开头连续的那一串数字: 碰到不像数字的块(比如 EXP 后面的 [16.11%])
            # 就停下 —— 与人的读法一致, 也避免把百分比读进经验值。
            if best_d is None or best < self.min_conf:
                break
            if best - second < MIN_SEP:      # 前二名几乎一样像 -> 不敢认, 停
                break
            out.append(best_d)
            confs.append(best)
        if not out:
            return None, 0.0
        return int("".join(out)), float(min(confs))

    def read_float(self, roi):
        """读带小数的数 (例如经验百分比 16.11)

        规则: 正常数字块照常匹配; **又矮又窄、贴底部**的块判为小数点 '.'。
        遇到既不像数字也不像小数点的块 (如 '['、'%') 就跳过继续,
        最后按"数字串 + 小数点"重组 -> float。
        """
        boxes = segment_float(roi)
        if not boxes or not self.tpl:
            return None, 0.0
        _m, _f = _prep(roi)
        if _m is None:
            return None, 0.0
        hmax = max(b[3] for b in boxes)
        # 细长块 = 括号/竖线 ('[' ']' '|'), 不是数字也不是小数点 -> 丢掉
        boxes = [b for b in boxes if b[2] >= max(2, b[3] * 0.28)]
        chars, confs = [], []
        for (x, y, w, h) in boxes:
            # **先判小数点**: 又矮又窄的块直接当 '.', 不参与数字匹配
            # (否则 '.' 常被认成 '0' —— 实测 16.11 读成 16011)
            if h <= hmax * 0.45 and w <= hmax * 0.55:
                chars.append(".")
                continue
            patch = _norm_mask(_m[y:y + h, x:x + w])
            if patch is None:
                continue
            best, best_d, second = 0.0, None, 0.0
            for d, lst in self.tpl.items():
                for tpl in lst:
                    sc = float(cv2.matchTemplate(patch, tpl,
                                                 cv2.TM_CCOEFF_NORMED)[0][0])
                    if sc > best:
                        second = best
                        best, best_d = sc, d
                    elif sc > second:
                        second = sc
            if best_d is not None and best >= self.min_conf:
                chars.append(best_d)
                confs.append(best)
                continue
            # 到这里说明是分隔符 ('[' '%' ']') -> 跳过
        if not chars:
            return None, 0.0
        txt = "".join(chars)
        if txt.count(".") > 1:
            return None, float(min(confs) if confs else 0.0)
        try:
            return float(txt), float(min(confs) if confs else 0.0)
        except ValueError:
            return None, 0.0

    def learn_float(self, roi, value):
        """学带小数的数: 逐位对齐, '.' 也学 (小数点没有模板, 靠几何判定)"""
        txt = str(value).strip().replace(",", "")
        digits_only = "".join(ch for ch in txt if ch.isdigit())
        got, segs = self.learn(
            roi, digits_only if len(digits_only) == len(
                [b for b in segment(roi) if b[3] >= 0.55 * max(
                    [q[3] for q in segment(roi)] or [1])]) else digits_only)
        return got, segs

    # ------------------------------------------------------------ 一框读两值
    @staticmethod
    def _split_groups(boxes, mask):
        """按形状把字块分组: 细长块 ( '[' ']' ) 当分隔; 返回 [[box,...], ...]

        只有一组的图 (纯经验值) 也照常返回一组。
        """
        groups, cur = [], []
        for b in boxes:
            x, y, w, h = b
            tall_narrow = (h > 0 and w / float(h) < 0.35)
            if tall_narrow:
                if cur:
                    groups.append(cur)
                    cur = []
                continue
            cur.append(b)
        if cur:
            groups.append(cur)
        return groups

    def _read_group(self, mask, boxes):
        """一组字块 -> (字符串, 最低置信度, 认出块数, 总块数)"""
        if not boxes:
            return "", 0.0, 0, 0
        hmax = max(b[3] for b in boxes)
        txt, confs, n_ok = [], [], 0
        for (x, y, w, h) in boxes:
            if h <= hmax * 0.45 and w <= hmax * 0.55:
                txt.append(".")
                continue
            patch = _norm_mask(mask[y:y + h, x:x + w])
            if patch is None:
                continue
            best, best_d, second = 0.0, None, 0.0
            for d, lst in self.tpl.items():
                for tpl in lst:
                    sc = float(cv2.matchTemplate(patch, tpl,
                                                 cv2.TM_CCOEFF_NORMED)[0][0])
                    if sc > best:
                        second = best
                        best, best_d = sc, d
                    elif sc > second:
                        second = sc
            if best_d is None or best < self.min_conf:
                continue
            txt.append(best_d)
            confs.append(best)
            n_ok += 1
        return ("".join(txt), (float(min(confs)) if confs else 0.0),
                n_ok, len(boxes))

    def read_pair(self, roi):
        """一个框同时读 经验值 + 经验百分比

        -> (值:int|None, 百分比:float|None, 置信度)
        例: "47395[16.11%]" -> (47395, 16.11)
        """
        boxes = segment_float(roi)
        if not boxes or not self.tpl:
            return None, None, 0.0
        m, _f = _prep(roi)
        if m is None:
            return None, None, 0.0
        groups = self._split_groups(boxes, m)
        texts = [self._read_group(m, g) for g in groups]
        texts = [(t, c, ok, tot) for (t, c, ok, tot) in texts if t or tot]
        if not texts:
            return None, None, 0.0
        # 第 1 组(经验值): 必须**全部**认出, 否则整次判失败 (缺模板时宁可不报)
        if texts and texts[0][3] > 0 and texts[0][2] != texts[0][3]:
            return None, None, texts[0][1]
        val = pct = None
        conf_all = min(t[1] for t in texts)
        # 经验值: 第一段里"没有小数点"的那个整数
        for t, _c, _ok, _tot in texts:
            if "." not in t and t.isdigit():
                val = int(t)
                break
        # 百分比: 带小数点的那段 (没有小数点就取第二段整体)
        for t, _c, _ok, _tot in texts:
            if "." in t:
                try:
                    pct = float(t)
                except ValueError:
                    pct = None
                break
        if pct is None and len(texts) >= 2:
            t = texts[1][0]
            if t.replace(".", "", 1).isdigit():
                try:
                    pct = float(t)
                except ValueError:
                    pct = None
        if val is None and len(texts) == 1:
            t = texts[0][0]
            if t.isdigit():                      # 只有经验值
                val = int(t)
        return val, pct, conf_all

    def learn_pair(self, roi, value, pct=None):
        """同一个框里分别学 经验值 / 百分比 两段, 返回 (学到数, 段数列表)

        value: 经验值 (只填数字, 如 47395)
        pct:   百分比 (如 16.11 或 6.11; 允许带小数)
        """
        got = 0
        segs = []
        boxes = segment_float(roi)
        if not boxes:
            return 0, []
        m, _f = _prep(roi)
        if m is None:
            return 0, []
        groups = self._split_groups(boxes, m)
        specs = []
        if value is not None and str(value).strip():
            specs.append((0, "".join(ch for ch in str(value) if ch.isdigit())))
        if pct is not None and str(pct).strip():
            specs.append((1, "".join(ch for ch in str(pct)
                                     if ch.isdigit())))
        for gi, digits_only in specs:
            if gi >= len(groups):
                continue
            g = groups[gi]
            hmax = max(b[3] for b in g)
            # 只取"数字形状"的块 (排除小数点: 小数点不用学)
            dg = [b for b in g
                  if not (b[3] <= hmax * 0.45 and b[2] <= hmax * 0.55)]
            segs.append(len(dg))
            # **从左取前 N 位**: 右边跟着的 '%' 等符号自然被丢掉
            if len(dg) < len(digits_only):
                continue
            dg = dg[:len(digits_only)]
            for (x, y, w, h), ch in zip(dg, digits_only):
                patch = _norm_mask(m[y:y + h, x:x + w])
                if patch is None:
                    continue
                lst = self.tpl.setdefault(ch, [])
                if any(float(cv2.matchTemplate(patch, t,
                                               cv2.TM_CCOEFF_NORMED)[0][0]) > 0.985
                       for t in lst):
                    continue
                if len(lst) < 6:
                    lst.append(patch)
                    got += 1
        if got:
            self.save()
            try:
                self._last_selfcheck = (self.read_pair(roi)[0:2])
            except Exception:  # noqa: BLE001
                self._last_selfcheck = None
        return got, segs

    def coverage(self):
        """已学到的数字个数 (0-9 里学了几个)"""
        return len(self.tpl)

    def missing_digits(self):
        """还缺哪些数字 ('0'..'9' 里没学到的)"""
        return [d for d in "0123456789" if d not in self.tpl]


# ---------------------------------------------------------------- 便捷入口
_OCR = None


def get_ocr(root=None):
    global _OCR
    if _OCR is None:
        _OCR = DigitOCR(root)
    return _OCR


def reload_ocr(root=None):
    """**原地**重载模板: 所有持有该对象的模块(LiveReader/Decision)都立刻看到新模板

    以前是新建对象, 结果"标定完还是读不到" —— 因为其它模块握的是旧实例。
    """
    global _OCR
    if _OCR is None:
        _OCR = DigitOCR(root)
    else:
        _OCR.load()
    return _OCR