# -*- coding: utf-8 -*-
"""回归: 金币解析 + 空间一致性 (P3)

对应枫记 `presets/mesos.ts` 的口径: 只认四种金额形状、币种只认完整词、
数字-标签-数字 夹心作废、被 OCR 拆开的相邻块要用几何 + 分隔符双重依据拼回。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from stats import mesos      # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


print("=== 1) 四种金额形状 ===")
for tok, want in (("1234", 1234), ("1,234", 1234), ("1.234", 1234),
                  ("1 234", 1234), ("12,34", None), ("1,23,456", None),
                  ("0", 0), ("O123", 123), ("I23", 123)):
    got = mesos.complete_amount(tok)
    chk(got == want, f"{tok!r} -> {got}")


print("=== 2) 纯文本金牌行 ===")
for text, want in (("12,345", 12345), ("金币 12,345", 12345),
                   ("12,345 金币", 12345), ("12,345金币", 12345),
                   ("12 345", 12345), ("abc", None), ("", None)):
    got = mesos.parse_mesos_text(text)
    chk(got == want, f"{text!r} -> {got}")


print("=== 3) 多行文本不是金币行 ===")
chk(mesos.parse_mesos_text("12,345\nEXP 100") is None, "含换行 -> None")


def box(text, x, h=20.0, bottom=100.0):
    return {"text": text, "x": float(x), "right": float(x + 10 * len(text)),
            "h": float(h), "top": float(bottom - h), "bottom": float(bottom)}


print("=== 4) 空间一致性: 千分位被拆成两块 -> 拼回 ===")
got = mesos.mesos_from_boxes([box("12,", 100), box("345", 130)])
chk(got == 12345, f"12, + 345 -> {got}")

print("=== 5) 高度差太大 / 不同基线 -> 不拼 ===")
chk(mesos.mesos_from_boxes([box("12,", 100, h=20), box("345", 130, h=10)]) is None,
    "高比 0.5 < 0.7 -> 不拼")
chk(mesos.mesos_from_boxes([box("12,", 100, bottom=100),
                            box("345", 130, bottom=140)]) is None,
    "底边差 40 > 0.25h -> 不拼")

print("=== 6) 间距过大 -> 不拼 ===")
chk(mesos.mesos_from_boxes([box("12,", 100), box("345", 400)]) is None,
    "间距 270 太大 -> 不拼")

print("=== 7) 空格分组是合法依据 (1-3 位 + 3 位) ===")
got = mesos.mesos_from_boxes([{"text": "12", "x": 100.0, "right": 120.0,
                               "h": 20.0, "top": 80.0, "bottom": 100.0},
                              {"text": "345", "x": 122.0, "right": 152.0,
                               "h": 20.0, "top": 80.0, "bottom": 100.0}])
chk(got == 12345, f"空格分组拼成 {got}")
got2 = mesos.mesos_from_boxes([{"text": "1234", "x": 100.0, "right": 140.0,
                                "h": 20.0, "top": 80.0, "bottom": 100.0},
                               {"text": "567", "x": 142.0, "right": 172.0,
                                "h": 20.0, "top": 80.0, "bottom": 100.0}])
chk(got2 is None, f"4 位 + 3 位不是空格分组 -> 不拼 ({got2})")

print("=== 8) 标签夹在数字中间 -> 作废 ===")
got = mesos.mesos_from_boxes([box("12,", 100), box("金币", 130), box("345", 170)])
chk(got is None, f"数字-标签-数字 -> {got}")

print("=== 9) 界面上有多个金额 -> 歧义 -> 不出值 ===")
got = mesos.mesos_from_boxes([box("12,", 100), box("345", 130),
                              {"text": "999", "x": 900.0, "right": 930.0,
                               "h": 20.0, "top": 80.0, "bottom": 100.0}])
chk(got is None, f"两组金额 -> {got} (宁可空)")

print("=== 10) 形近字 (O/I/l) 在金额里也还原 ===")
chk(mesos.complete_amount("I,23O") == 1230, "I->1, O->0 -> 1230")

print(f"\nMESOS TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)