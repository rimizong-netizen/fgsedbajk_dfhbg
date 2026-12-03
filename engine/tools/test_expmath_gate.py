# -*- coding: utf-8 -*-
"""回归: 经验解析 + 需求区间自学习 + 读数准入闸门

覆盖 P1（解析/需求数学）与 P2（8x 增速上限、断流、升级回绕、升级待定）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from stats import expmath                      # noqa: E402
from stats.gate import ReadingGate             # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


print("=== 1) 四种版式的经验解析 ===")
cases = [
    ("47395[51.45%]", 47395, 51.45, 2, "A"),
    ("EXP 47395 51.45%", 47395, 51.45, 2, "C"),
    ("47395|51.45%", None, 51.45, 2, "B"),
    ("51.45%", None, 51.45, 2, "D"),
    ("EXP 47395", 47395, None, 0, "E"),
    ("151365[51.45%]", 151365, 51.45, 2, "A"),
]
for text, want_v, want_p, want_prec, want_f in cases:
    r = expmath.parse_exp_text(text)
    chk(r["value"] == want_v and
        (r["pct"] is None if want_p is None else abs(r["pct"] - want_p) < 1e-6)
        and r["precision"] == want_prec and r["format"] == want_f,
        f"{text!r} -> 值 {r['value']} 百分比 {r['pct']} 精度 {r['precision']} 格式 {r['format']}")

print("=== 2) 尾闸: % 后面挂东西 -> 整条作废 ===")
r = expmath.parse_exp_text("47395[51.45%] XYZ")
chk(r["ambiguous"] and r["value"] is None and r["pct"] is None,
    f"作废 (format={r.get('format')}, reason={r.get('reason')})")

print("=== 3) 形近字还原 ===")
r = expmath.parse_exp_text("EXP 4O395[5I.45%]")
chk(r["value"] == 40395 and abs(r["pct"] - 51.45) < 1e-6,
    f"O->0, I->1 -> 值 {r['value']} 百分比 {r['pct']}")

print("=== 4) 缺小数点恢复 (必须在通用解析之前) ===")
for frag, want in (("041%", 0.41), ("51 45", 51.45), ("51.45", 51.45),
                   ("5145%", 51.45), ("5.1", 5.1)):
    got = expmath.recover_decimal(frag)
    chk(got is not None and abs(got[0] - want) < 1e-6,
        f"{frag!r} -> {got}")

print("=== 5) 等级解析 ===")
for text, want in (("LV. 42", 42), ("lv 100", 100), ("42", 42),
                   ("LV.20 2", None), ("LV.0", None), ("LV.201", None)):
    got = expmath.parse_level(text)
    chk(got == want, f"{text!r} -> {got}")

print("=== 6) 需求经验区间: 2 位小数百分比 -> 整数区间 ===")
rng = expmath.requirement_range(47395, 0.5145, 2)
chk(rng is not None, f"区间 {rng}")
chk(rng and rng[0] <= 47395 / 0.5145 <= rng[1], "真值落在区间内")
rng1 = expmath.requirement_range(47395, 0.5145, 1)
chk(rng1 and (rng1[1] - rng1[0]) > (rng[1] - rng[0]), "精度越低区间越宽")
chk(expmath.requirement_range(0, 0.0, 2) is None, "0/0 -> None (满级/特例)")

print("=== 7) 需求自学习: 3 个兼容样本才确认 ===")
est = expmath.RequirementEstimator()
seq = [(1000, 0.1000), (2000, 0.2000), (3000, 0.3000)]
states = []
for i, (v, r) in enumerate(seq):
    _req, st = est.observe(100, v, r, 1000 + i * 5, precision=2)
    states.append(st)
chk(states[0] == "pending" and states[1] == "pending",
    "前两次样本仍待确认 (%s)" % states[:2])
chk(states[2] == "confirmed", f"第三次确认 ({states[2]})")
req = est.requirement_for(100)
chk(req is not None and 9900 <= req <= 10100, f"需求经验 = {req} (理论 10000)")

print("=== 8) 闸门: 8 倍增速上限 ===")
g = ReadingGate()
r1 = g.observe(100, 1000, 0.10, at=1000.0, conf=0.9)
chk(r1["status"] == "accepted" and r1["reason"] == "baseline", "首个读数=基线")
r2 = g.observe(100, 1500, 0.15, at=1005.0, conf=0.9)
chk(r2["status"] == "accepted", f"正常增量被接受 ({r2['reason']})")
# 学到参考后, 一次暴增应被判 pending
r3 = g.observe(100, 1500 + 300000, 0.99, at=1010.0, conf=0.9)
chk(r3["status"] == "pending" and r3["reason"] == "growth-exceeded",
    f"暴增 -> {r3['status']} ({r3['reason']})")

print("=== 9) 闸门: 置信度/等级/经验非法一律拒 ===")
g2 = ReadingGate()
chk(g2.observe(100, 1000, 0.1, at=1.0, conf=0.5)["reason"] == "invalid-confidence",
    "置信度 0.5 被拒")
chk(g2.observe(None, 1000, 0.1, at=1.0, conf=0.9)["reason"] == "missing-level",
    "缺等级被拒")
chk(g2.observe(0, 1000, 0.1, at=1.0, conf=0.9)["reason"] == "invalid-level",
    "等级 0 被拒")
chk(g2.observe(201, 1000, 0.1, at=1.0, conf=0.9)["reason"] == "invalid-level",
    "等级 201 被拒")

print("=== 10) 闸门: 升级回绕 & 断流 ===")
g3 = ReadingGate()
g3.observe(100, 999999, 0.99, at=100.0, conf=0.9)
r = g3.observe(101, 120, 0.01, at=104.0, conf=0.9)
chk(r["status"] == "accepted" and r["reason"] == "level-up",
    f"升级回绕 -> {r['status']} ({r['reason']})")
g3.observe(101, 5000, 0.05, at=200.0, conf=0.9)
before = g3.stats["breaks"]
r = g3.observe(101, 5200, 0.06, at=400.0, conf=0.9)   # 间隔 200s > 120s
chk(g3.stats["breaks"] > before and r["reason"] == "baseline",
    f"断流后重新建基线 (breaks={g3.stats['breaks']})")

print("=== 11) 闸门: 经验倒退被拒 ===")
g4 = ReadingGate()
g4.observe(100, 5000, 0.5, at=10.0, conf=0.9)
r = g4.observe(100, 4000, 0.4, at=12.0, conf=0.9)
chk(r["status"] == "rejected" and r["reason"] == "exp-decreased",
    f"{r['status']} ({r['reason']})")

print("=== 12) 快照 ===")
snap = g4.snapshot()
chk(snap["status"] == "ready" and snap["value"] == 5000,
    f"沿用最后一次被接受的值 ({snap['value']})")

print(f"\nEXPMATH+GATE TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)