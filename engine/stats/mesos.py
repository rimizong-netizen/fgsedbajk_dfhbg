# -*- coding: utf-8 -*-
"""金币文本解析 + 空间一致性（P3）

移植自枫记 `presets/mesos.ts`（2026-11-23 精读）:
  · 金额形状只认四种: 纯数字 / 千分位逗号 / 千分位点 / 空格分组
  · 币种中文后缀只认**完整词**（金币/金幣），绝不删掉一个坏掉的数字
  · 数字-标签-数字 这种"夹心"结构直接作废
  · OCR 会把长数字在千分位处**拆成多个框**: 相邻框必须满足
      无 prefix/suffix 标签、高比 >= 0.7、底边差 <= 0.25*h、
      间距 <= 0.65*h、且必须有分隔符(或空格分组)做依据
"""
from __future__ import annotations

import re

from stats.expmath import normalize_lookalike

_CURRENCY = re.compile(r"([\dOoIl|,.])(金[币幣])(?=\s|$)")
_DIGITS_TOKEN = re.compile(r"^[\dOoIl|,.]+$")
_LABEL_TOKEN = re.compile(r"^[\u3400-\u9fffA-Za-z]+:?$")
_AMOUNT_SHAPES = (
    re.compile(r"^\d+$"),
    re.compile(r"^\d{1,3}(?:,\d{3})+$"),
    re.compile(r"^\d{1,3}(?:\.\d{3})+$"),
    re.compile(r"^\d{1,3}(?:\s+\d{3})+$"),
)


def complete_amount(token):
    """一个"看起来像金额"的 token -> int | None"""
    if not token:
        return None
    t = normalize_lookalike(str(token)).strip()
    if not any(p.match(t) for p in _AMOUNT_SHAPES):
        return None
    digits = re.sub(r"[^\d]", "", t)
    if not digits:
        return None
    try:
        v = int(digits)
    except ValueError:
        return None
    return v if v >= 0 else None


def amount_text(text):
    """OCR 文本 -> [(token, kind)]  kind ∈ digits/prefix/suffix/other

    含换行 -> None（多行说明这不是金币行）
    """
    if text is None:
        return None
    t = str(text).replace("\u3000", " ").strip()
    if "\n" in t or "\r" in t:
        return None
    # "123金币" -> "123 金币"（只认完整币种词）
    t = _CURRENCY.sub(r"\1 \2", t)
    out = []
    seen_digits = False
    for raw in t.split():
        tok = raw.strip().strip(":")
        if not tok:
            continue
        if _DIGITS_TOKEN.match(tok):
            out.append((tok, "digits"))
            seen_digits = True
            continue
        if _LABEL_TOKEN.match(tok):
            out.append((tok, "suffix" if seen_digits else "prefix"))
            continue
        return None
    if not out:
        return None
    # 数字之后再出现数字 token 且已有 suffix -> 中断（夹心结构）
    kinds = [k for _t, k in out]
    if kinds.count("digits") > 1 and "suffix" in kinds:
        first = kinds.index("digits")
        if "suffix" in kinds[first:]:
            idx = max(i for i, k in enumerate(kinds) if k == "digits")
            if idx > kinds.index("suffix"):
                return None
    return out


def parse_mesos_text(text):
    """纯文本金币 -> int | None

    先整串（"12 345" 这种空格分组只有整串才认得出），再退化到逐 token。
    """
    if text is not None:
        whole = complete_amount(str(text).replace("　", " ").strip()
                                .replace("金币", "").replace("金幣", ""))
        if whole is not None:
            return whole
    toks = amount_text(text)
    if not toks:
        return None
    digits = [t for t, k in toks if k == "digits"]
    if not digits:
        return None
    vals = [complete_amount(t) for t in digits]
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return max(vals)


def mesos_from_boxes(boxes):
    """多个 OCR 框 -> int | None（空间一致性校验）

    boxes: [{"text": str, "x": float, "right": float, "h": float,
             "bottom": float, "top": float}]  或带 "rect" 元组
    """
    if not boxes:
        return None
    items = []
    for b in boxes:
        try:
            x = float(b["x"])
            right = float(b["right"])
            h = float(b["h"])
            bottom = float(b["bottom"])
            top = float(b.get("top", bottom - h))
        except (KeyError, TypeError, ValueError):
            continue
        text = str(b.get("text") or "")
        toks = amount_text(text)
        if toks is None:
            continue
        if len(toks) != 1:
            continue
        tok, kind = toks[0]
        items.append({"text": tok, "kind": kind, "x": x, "right": right,
                      "h": h, "bottom": bottom, "top": top})
    if not items:
        return None
    kinds = [i["kind"] for i in items]
    if kinds.count("digits") > 1 and "suffix" in kinds:
        first_d = kinds.index("digits")
        last_d = max(i for i, k in enumerate(kinds) if k == "digits")
        s = kinds.index("suffix")
        if first_d < s < last_d:
            return None                       # 标签夹在数字中间
    items.sort(key=lambda i: i["x"])
    groups, cur = [], []
    for it in items:
        if it["kind"] != "digits":
            if cur:
                groups.append(cur)
                cur = []
            continue
        if not cur:
            cur = [it]
            continue
        a = cur[-1]
        hmax = max(a["h"], it["h"])
        hmin = min(a["h"], it["h"])
        ok = (hmin / hmax >= 0.7
              and abs(a["bottom"] - it["bottom"]) <= hmax * 0.25
              and it["x"] >= a["right"] - hmin * 0.1
              and it["x"] - a["right"] <= hmin * 0.65)
        a_tail = a["text"][-1:] in (",", ".")
        b_head = it["text"][:1] in (",", ".")
        space_grouped = bool(re.match(r"^\d{1,3}$", a["text"])
                             and re.match(r"^\d{3}$", it["text"]))
        if ok and (a_tail or b_head or space_grouped):
            cur.append(it)
        else:
            groups.append(cur)
            cur = [it]
    if cur:
        groups.append(cur)
    # **多于一组数字 = 歧义** -> 不出值 (宁可空, 不许猜)
    # 注意: 这里按"组数"判, 不按"能解析出几个值"判 —— '12,' 解析失败,
    # 但它仍是一组, 说明那块被切坏了, 不能拿另一组当金币。
    if len(groups) > 1:
        return None
    values = []
    for g in groups:
        joined = "".join(i["text"] for i in g)
        v = complete_amount(joined)
        if v is not None:
            values.append(v)
    return values[0] if values else None


def boxes_from_items(items):
    """把 hudread 的分类结果转成 mesos_from_boxes 需要的形状

    items: [{"char"/"text", "box": (x, y, w, h), "conf"}]
    """
    out = []
    for it in items or []:
        box = it.get("box") or (0, 0, 0, 0)
        x, y, w, h = box
        txt = it.get("text")
        if txt is None:
            txt = it.get("char") or ""
        out.append({"text": str(txt), "x": float(x), "right": float(x + w),
                    "h": float(h), "top": float(y), "bottom": float(y + h)})
    return out