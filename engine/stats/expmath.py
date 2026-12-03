# -*- coding: utf-8 -*-
"""经验文本解析 + 需求经验区间数学 (P1)

移植自枫记 fj.need.run（2026-11-23 精读）:
  · `presets/mxdc/parsers.ts`       -> parse_exp_text / parse_level
  · `presets/mxdc/exp-recovery.ts`  -> recover_decimal（缺小数点的三条恢复路）
  · `core/exp-requirement-estimator.ts` -> requirement_range / RequirementEstimator

原则: 宁可 ambiguous=True 让上层拒收, 也不给出"看起来对"的错值。
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- 形近字
_LOOKALIKE = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1",
                            "S": "5", "s": "5", "Z": "2", "z": "2"})

EXP_REQUIREMENT_SAMPLE_COUNT = 3
EXP_REQUIREMENT_RELATIVE_TOLERANCE = 0.005
EXP_RATIO_MATCH_TOLERANCE = 0.0002


def normalize_lookalike(text):
    """OCR 形近字还原 + 去千分位 (不做字符删除)"""
    if text is None:
        return ""
    return str(text).translate(_LOOKALIKE)


def digits_only(text, keep_sign=False):
    """-> int | None"""
    t = normalize_lookalike(text or "")
    t = re.sub(r"[^0-9\-]" if keep_sign else r"[^0-9]", "", t)
    if not t or t == "-":
        return None
    try:
        v = int(t)
    except ValueError:
        return None
    return v if abs(v) <= 2 ** 53 - 1 else None


# ---------------------------------------------------------------- 空白/分隔
_PCT_BODY = re.compile(
    r"^\s*([\dOoIl|SsZz]{1,3})"
    r"(?:(?:\s*[.,．。·•:：;；'’/\\_–—-]\s*|\s+)([\dOoIl|SsZz]{1,2}))?\s*$")
_ABS_TOKEN = re.compile(r"^(?:[\dOoIl|SsZz]+|[\dOoIl|SsZz]{1,3}(?:,[\dOoIl|SsZz]{3})+)$")
_PCT_TAIL = re.compile(r"^%\s*[\])】]?\s*$")


def parse_percentage(body):
    """'51.45' / '51 45' / '[51.45%]' 片段 -> (pct, precision) | None"""
    m = _PCT_BODY.match(body or "")
    if not m:
        return None
    ip = re.sub(r"\D", "", normalize_lookalike(m.group(1) or ""))
    fp = re.sub(r"\D", "", normalize_lookalike(m.group(2) or ""))
    if not ip:
        return None
    try:
        val = float("%s.%s" % (ip, fp)) if fp else float(ip)
    except ValueError:
        return None
    if not (0.0 <= val <= 100.0):
        return None
    return val, len(fp)


def parse_exp_text(text):
    """四种版式一起解 -> dict(value, pct, precision, ambiguous, format)

      47395[51.45%]    格式 A (括号)
      47395|51.45%     格式 B (竖线)
      EXP 47395 51.45% 格式 C (空格 + EXP)
      51.45%           格式 D (只有百分比)
      EXP 47395        格式 E (只有绝对值)
    """
    out = {"value": None, "pct": None, "precision": 0, "ambiguous": True,
           "format": None}
    if not text:
        return out
    raw = str(text).replace("\u3000", " ").strip()
    marker = bool(re.match(r"^EXP\s*", raw, re.I))
    body = re.sub(r"^EXP\s*\.?\s*", "", raw, flags=re.I)
    pct_at = body.find("%")
    before = body if pct_at < 0 else body[:pct_at]

    def abs_of(part):
        tok = part.strip()
        return digits_only(tok) if _ABS_TOKEN.match(tok) else None

    val = pct = None
    prec = 0
    fmt = None
    amb = False
    bracket_at = -1
    for ch in "[（(【":
        k = before.find(ch)
        if k >= 0 and (bracket_at < 0 or k < bracket_at):
            bracket_at = k
    if bracket_at >= 0:
        fmt = "A"
        prefix = before[:bracket_at]
        val = abs_of(prefix)
        if pct_at >= 0:
            got = parse_percentage(before[bracket_at + 1:])
            if got:
                pct, prec = got
        amb = bool(prefix.strip()) and val is None
    elif pct_at >= 0:
        stroke = before.find("|")
        if stroke >= 0:
            fmt = "B"
            got = parse_percentage(before[stroke + 1:])
            if got:
                pct, prec = got
            amb = True                       # 竖线可能是坏掉的左括号
        elif marker:
            m = re.match(r"^([\dOoIl|SsZz,]+)\s+(.+)$", before)
            if m:
                fmt = "C"
                val = abs_of(m.group(1))
                got = parse_percentage(m.group(2))
                if got:
                    pct, prec = got
                amb = val is None or pct is None
                if amb:
                    val = None
            else:
                fmt = "D"
                got = parse_percentage(before)
                if got:
                    pct, prec = got
                amb = False
        else:
            fmt = "D"
            got = parse_percentage(before)
            if got:
                pct, prec = got
            amb = False
    elif marker:
        fmt = "E"
        val = abs_of(body)
        amb = val is None
    else:
        return out

    # 尾闸: % 之后只允许右括号与空白, 否则整条作废
    if pct_at >= 0 and not _PCT_TAIL.match(body[pct_at:]):
        return {**out, "format": fmt, "ambiguous": True,
                "reason": "percent-tail"}

    if val is None and pct is None:
        return {**out, "format": fmt, "ambiguous": True}
    return {"value": val, "pct": pct, "precision": prec,
            "ambiguous": amb, "format": fmt}


# ---------------------------------------------------------------- 缺小数点恢复
_DOTTED = re.compile(r"^([\dSsZzOoIl|]{1,3})\s*\.\s*([\dSsZzOoIl|]{1,2})\s*([^\s\[\]]?)$")
_SPACED = re.compile(r"^([\dSsZzOoIl|]{1,3})\s+([\dSsZzOoIl|]{2})\s*([×xX*])$")
_SPACED_PLAIN = re.compile(r"^([\dSsZzOoIl|]{1,3})\s+([\dSsZzOoIl|]{1,2})$")
_UNDOTTED = re.compile(r"^([\dSsZzOoIl|]{3,5})\s*%$")


def recover_decimal(fragment):
    """把"小数点被 OCR 吃掉/读成别的"的百分比片段救回来 -> (pct, precision) | None

    必须在通用解析**之前**调用: 否则 '041%' 会被直接读成 41%。
    """
    if not fragment:
        return None
    s = str(fragment).strip()
    m = _DOTTED.match(s)
    if m:
        got = parse_percentage("%s.%s" % (m.group(1), m.group(2)))
        return got
    m = _SPACED.match(s)
    if m:
        return parse_percentage("%s.%s" % (m.group(1), m.group(2)))
    m = _SPACED_PLAIN.match(s)
    if m:
        return parse_percentage("%s.%s" % (m.group(1), m.group(2)))
    m = _UNDOTTED.match(s)
    if m:
        token = re.sub(r"\D", "", normalize_lookalike(m.group(1)))
        if len(token) < 3:
            return None
        return parse_percentage("%s.%s" % (token[:-2], token[-2:]))
    return None


# ---------------------------------------------------------------- 等级
_LV = re.compile(r"L\s*V\s*\.?\s*((?:[\dOoIl|]\s*){1,3})", re.I)
_ISOLATED = re.compile(r"^(?:[\dOoIl|]\s*){1,3}$")


def parse_level(text):
    """-> int|None ; 多 LV 标记 / 标记外还有数字 -> None"""
    if not text:
        return None
    t = str(text).strip()
    marks = list(_LV.finditer(t))
    if len(marks) > 1:
        return None
    if marks:
        m = marks[0]
        v = digits_only(m.group(1))
        if v is None or not (1 <= v <= 200):
            return None
        outside = t[:m.start()] + " " + t[m.end():]
        if re.search(r"\d", outside):
            return None
        return v
    if _ISOLATED.match(t):
        v = digits_only(t)
        return v if v is not None and 1 <= v <= 200 else None
    m = re.search(r"\d{1,3}", t)
    v = digits_only(m.group(0)) if m else digits_only(t)
    return v if v is not None and 1 <= v <= 200 else None


# ---------------------------------------------------------------- 需求经验区间
def requirement_range(absolute, ratio, precision=2, rounding="round"):
    """(经验值, 百分比) -> 本级升级需求的整数区间 (minimum, maximum)

    百分比四舍五入到 precision 位 => 真值落在 [ratio-half, ratio+half]
      R = absolute / ratio_true  =>  R ∈ [abs/(ratio+half), abs/(ratio-half)]
    """
    try:
        absolute = int(absolute)
        ratio = float(ratio)
        precision = int(precision)
    except (TypeError, ValueError):
        return None
    if absolute == 0 and ratio == 0:
        return None
    if absolute < 0 or not (0.0 <= ratio <= 1.0) or not (0 <= precision <= 4):
        return None
    if rounding == "floor":
        step = 10 ** (-precision) / 100.0
        if absolute > 0:
            lower = absolute / min(1.0, ratio + step)
            minimum = absolute if ratio == 1 else max(absolute, int(lower) + 1)
            maximum = (2 ** 53 - 1) if ratio == 0 else int(absolute / ratio)
            return (minimum, maximum) if minimum <= maximum else None
        return None
    half = 0.5 * 10 ** (-precision) / 100.0
    min_ratio = max(1e-12, ratio - half)
    max_ratio = min(1.0, ratio + half)
    if absolute <= 0 or max_ratio <= 0:
        return None
    lower = absolute / max_ratio
    upper = absolute / min_ratio
    minimum = max(absolute, int(lower) + (0 if abs(lower - round(lower)) < 1e-9
                                         else 1))
    maximum = int(upper)
    return (minimum, maximum) if minimum <= maximum else None


def intersect_ranges(ranges):
    rs = [r for r in ranges if r]
    if not rs:
        return None
    lo = max(r[0] for r in rs)
    hi = min(r[1] for r in rs)
    return (lo, hi) if lo <= hi else None


def range_contains(rng, value):
    return bool(rng) and rng[0] <= value <= rng[1]


def representative_requirement(rng, absolute=0, preferred=None):
    if rng is None:
        return None
    if preferred is not None:
        p = int(round(preferred))
        if range_contains(rng, p):
            return max(absolute, p)
    return max(absolute, int(round((rng[0] + rng[1]) / 2.0)))


class RequirementEstimator:
    """按级维护"升级所需经验": 3 个兼容样本的区间有交集才确认"""

    def __init__(self):
        self._levels = {}      # level -> {confirmed, samples, zero, zero_ok}

    def reset(self, seed=None):
        self._levels.clear()
        if seed:
            self.seed(seed[0], seed[1], seed[2] if len(seed) > 2 else 2)

    def seed(self, level, absolute, ratio, precision=2):
        rng = requirement_range(absolute, ratio, precision)
        if absolute == 0 and ratio == 0:
            self._levels[int(level)] = {"confirmed": None, "samples": [],
                                        "zero": [], "zero_ok": True}
            return
        if rng is None:
            return
        pref = (absolute / ratio) if ratio else None
        self._levels[int(level)] = {
            "confirmed": representative_requirement(rng, absolute, pref),
            "samples": [], "zero": [], "zero_ok": False}

    def requirement_for(self, level):
        st = self._levels.get(int(level))
        if not st:
            return None
        return st.get("confirmed")

    def observe(self, level, absolute, ratio, at, precision=2,
                independent=False):
        """-> (required|None, state)  state ∈ confirmed/pending/unavailable"""
        level = int(level)
        if not (1 <= level <= 200) or absolute is None or ratio is None:
            return None, "unavailable"
        st = self._levels.setdefault(
            level, {"confirmed": None, "samples": [], "zero": [],
                    "zero_ok": False})
        if absolute == 0 and ratio == 0:
            if st.get("confirmed"):
                return st["confirmed"], "confirmed"
            if st.get("zero_ok"):
                return None, "confirmed"
            st["zero"] = (st["zero"] + [at])[-2:]
            if independent or len(st["zero"]) >= EXP_REQUIREMENT_SAMPLE_COUNT:
                st["zero_ok"] = True
                return None, "confirmed"
            return None, "pending"
        rng = requirement_range(absolute, ratio, precision)
        if rng is None:
            return st.get("confirmed"), "unavailable"
        if st.get("confirmed") and range_contains(rng, st["confirmed"]):
            st["samples"] = []
            return st["confirmed"], "confirmed"
        samples = st.get("samples") or []
        prev = samples[-1] if samples else None
        compatible = (prev is not None
                      and at > prev["at"]
                      and absolute >= prev["absolute"]
                      and ratio >= prev["ratio"] - EXP_RATIO_MATCH_TOLERANCE
                      and intersect_ranges([prev["range"], rng]) is not None)
        samples = samples[-2:] + [{"absolute": absolute, "ratio": ratio,
                                   "range": rng, "at": at}] if compatible \
            else [{"absolute": absolute, "ratio": ratio, "range": rng, "at": at}]
        st["samples"] = samples
        need = 1 if independent else EXP_REQUIREMENT_SAMPLE_COUNT
        if len(samples) < need:
            return st.get("confirmed"), "pending"
        inter = intersect_ranges([s["range"] for s in samples])
        if inter is None:
            st["samples"] = samples[-1:]
            return st.get("confirmed"), "pending"
        pref = (absolute / ratio) if ratio else None
        req = representative_requirement(inter, absolute, pref)
        st["confirmed"] = req
        st["samples"] = []
        return req, "confirmed"

    def per_hour_pct(self, level, absolute, ratio, precision=2):
        """把 (经验值, 百分比) 换算成"百分点/小时"所需的每级需求"""
        return self.requirement_for(level)