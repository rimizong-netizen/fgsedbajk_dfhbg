# -*- coding: utf-8 -*-
"""回归: 自适应 ROI 状态机 (P2)

对应枫记 `core/adaptive-roi.ts` 的口径: 固定框失败 2 次才进候选, 两次候选
IoU >= 0.65 且 (等级这类字段) 值一致才锁定, 锁定后失败 3 次退回。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.adaptive_roi import (AdaptiveRoi, TEXT_CONFIRMATION_IOU)  # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


BASE = (0.10, 0.95, 0.05, 0.02)      # 固定框
NEAR = (0.100, 0.951, 0.050, 0.020)  # 几乎同一个框 (IoU ~1)
FAR = (0.60, 0.40, 0.20, 0.10)       # 完全不同的框

print("=== 1) 固定框能用时不动 ===")
a = AdaptiveRoi("level", BASE)
chk(a.mode == "legacy" and a.rect() == BASE, f"初始 legacy ({a.mode})")
a.observe(NEAR, 100, 0.9, at=1000)
chk(a.text_rect is None, "固定框没失败过 -> 不锁新框")

print("=== 2) 固定框连续失败 2 次 -> 进候选 ===")
a.mark_legacy_failure(1001)
chk(a.mode == "candidate", f"失败 1 次 ({a.mode})")
a.mark_legacy_failure(1002)
chk(a.mode == "candidate" and a.legacy_failures == 2, "失败 2 次")
chk(a.observe(FAR, 100, 0.9, at=2000) is False, "只有 1 个候选时不锁")
chk(a.observe(FAR, 100, 0.9, at=3000) is True, "两次一致 -> 锁定")
chk(a.text_rect is not None and a.mode == "adaptive", f"进入 adaptive ({a.mode})")
chk(abs(a.text_rect[0] - FAR[0]) < 1e-9, f"锁定框 = {a.text_rect}")
chk(a.rect() == a.text_rect, "之后裁图用锁定框")

print("=== 3) IoU 不够 -> 不锁 ===")
b = AdaptiveRoi("level", BASE)
b.mark_legacy_failure(1)
b.mark_legacy_failure(2)
b.observe(FAR, 100, 0.9, at=10)
chk(b.observe(BASE, 100, 0.9, at=20) is False,
    f"两框 IoU {TEXT_CONFIRMATION_IOU} 不够 -> 不锁")

print("=== 4) 等级这类字段: 值必须相同 ===")
c = AdaptiveRoi("level", BASE)
c.mark_legacy_failure(1)
c.mark_legacy_failure(2)
c.observe(NEAR, 100, 0.9, at=10)
chk(c.observe(NEAR, 101, 0.9, at=20) is False, "值不同 (100 vs 101) -> 不锁")
chk(c.observe(NEAR, 100, 0.9, at=30) is True, "值相同 -> 锁定")

print("=== 5) 时间窗过期 ===")
d = AdaptiveRoi("level", BASE, window_ms=6000)
d.mark_legacy_failure(1)
d.mark_legacy_failure(2)
d.observe(NEAR, 100, 0.9, at=0)
chk(d.observe(NEAR, 100, 0.9, at=7000) is False, "超过确认窗口 -> 旧候选作废")

print("=== 6) 锁定后失败 3 次 -> 退回 legacy ===")
e = AdaptiveRoi("exp", BASE)
e.mark_legacy_failure(1)
e.mark_legacy_failure(2)
e.observe(FAR, 1, 0.9, at=10)
e.observe(FAR, 1, 0.9, at=20)
chk(e.text_rect is not None, "已锁定")
chk(e.mark_adaptive_failure(30) is False, "失败 1 次不退回")
chk(e.mark_adaptive_failure(31) is False, "失败 2 次不退回")
chk(e.mark_adaptive_failure(32) is True, "失败 3 次 -> 退回")
chk(e.mode == "legacy" and e.text_rect is None, f"回到 legacy ({e.mode})")
chk(e.legacy_failures == 0, "退回时清零失败计数 (重新开始)")

print("=== 7) 固定框又成功了 -> 清空自适应 ===")
f = AdaptiveRoi("level", BASE)
f.mark_legacy_failure(1)
f.mark_legacy_failure(2)
f.observe(FAR, 1, 0.9, at=10)
f.observe(FAR, 1, 0.9, at=20)
f.mark_legacy_success(30)
chk(f.text_rect is None and f.mode == "legacy", "解锁回到固定框")
chk(f.last_reason == "legacy-success", f"原因 {f.last_reason}")

print("=== 8) status 快照字段齐全 ===")
st = f.status()
for k in ("metric", "mode", "rect", "search", "locked", "legacy_failures",
          "adaptive_failures", "candidates", "reason", "locked_at"):
    chk(k in st, f"有字段 {k}")

print(f"\nADAPTIVE ROI TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)