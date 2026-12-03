# -*- coding: utf-8 -*-
"""统计核心回归: 等级/经验 · 金币 · 消耗 (对齐枫记口径)

验证点:
 1) 经验按百分比累计, 每小时换算正确
 2) 经验比例从高位掉下来 = 升级 (level+1, 跨级补 1-旧值)
 3) 药水/拾取按计数增量累计 (计数器重启归零也不会算成负数)
 4) 覆盖率只算门禁 OPEN 的时间; 状态 warming/ready/partial/paused
 5) 金币估算 = 拾取 × 单价; 净收益 = 金币/h - 消耗/h
 6) 落盘 logs/stats_sessions.jsonl 至少一行
"""
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from stats.tracker import StatsTracker, fmt_hms     # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


print("=== 1) 经验%/小时 + 升级检测 ===")
tr = StatsTracker({"stats": {"level": 100, "meso_per_pickup": 120,
                            "hp_pot_price": 300, "mp_pot_price": 250}})
t = 1000.0
st = {"exp": 0.10, "hp_pot": 0, "mp_pot": 0, "attack": 0, "pick": 0, "gate": True}
tr.tick(st, "图A", now=t)
# 60 秒: 0.10 -> 0.50
for i in range(60):
    t += 1.0
    st = dict(st, exp=0.10 + 0.40 * (i + 1) / 60.0)
    tr.tick(st, "图A", now=t)
sn = tr.snapshot()
chk(abs(sn["exp_ratio"] - 0.50) < 1e-6, f"经验比例 0.50 (实际 {sn['exp_ratio']:.3f})")
chk(abs(sn["exp_per_hour"] - 0.40 / 60.0 * 3600.0) < 1e-6,
    f"经验/h = {sn['exp_per_hour']:.2f} 级/h")
chk(sn["eta_s"] is not None and sn["eta_s"] > 0,
    f"预计升级 = {fmt_hms(sn['eta_s'])}")

# 升级: 0.50 -> 0.02 (掉一大截)
t += 1.0
tr.tick(dict(st, exp=0.02), "图A", now=t)
sn2 = tr.snapshot()
chk(sn2["level"] == 101, f"升级后等级 {sn2['level']}")
chk(sn2["level_ups"] == 1, f"升级次数 {sn2['level_ups']}")
chk(sn2["exp_ratio"] == 0.02, "新等级的经验比例已重置")

print("=== 2) 药水 / 拾取 增量 ===")
t0 = t
for i in range(60):
    t += 1.0
    tr.tick({"exp": 0.02, "hp_pot": 6 + i // 12, "mp_pot": 3 + i // 30,
             "attack": 100 + i, "pick": 500 + i * 2, "gate": True}, "图A", now=t)
sn3 = tr.snapshot()
chk(sn3["pot_hp"] >= 5, f"红药统计 {sn3['pot_hp']} 瓶")
chk(sn3["pot_mp"] >= 2, f"蓝药统计 {sn3['pot_mp']} 瓶")
chk(sn3["pick"] >= 100, f"拾取统计 {sn3['pick']} 次")
chk(sn3["meso_est"] == sn3["pick"] * 120,
    f"金币估算 = 拾取×单价 = {sn3['meso_est']:.0f}")
_c_exp = sn3["cost_per_hour"]
chk(_c_exp is not None and _c_exp > 0, f"消耗/h = {_c_exp:.0f}")
chk(sn3["net_per_hour"] is not None,
    f"净收益/h = {sn3['net_per_hour']:.0f}")

print("=== 3) 覆盖率 / 状态 ===")
tr2 = StatsTracker({"stats": {"level": 1}})
tt = 2000.0
tr2.tick({"exp": 0.1, "gate": True}, "图B", now=tt)
for i in range(100):
    tt += 1.0
    # 前 70 秒门禁 OPEN, 后 30 秒暂停
    tr2.tick({"exp": 0.1 + i * 0.001, "gate": i < 70}, "图B", now=tt)
s2 = tr2.snapshot()
chk(s2["coverage"] is None or 0.0 <= s2["coverage"] <= 1.0,
    f"覆盖率 = {s2['coverage']}")
chk(s2["status"] in ("ready", "partial", "paused", "warming"),
    f"状态 = {s2['status']}")
chk(tr2.per_map["图B"]["observed_s"] < tr2.total_s,
    "暂停时间没有计入有效观测")

print("=== 4) 计数器归零不会算成负数 ===")
tr3 = StatsTracker({"stats": {"level": 1}})
tr3.tick({"pick": 50, "exp": 0.1}, "图C", now=10.0)
tr3.tick({"pick": 0, "exp": 0.1}, "图C", now=11.0)     # 计数器被重置
sn4 = tr3.snapshot()
chk(sn4["pick"] <= 50, f"拾取不会暴涨 (实际 {sn4['pick']})")

print("=== 5) 落盘 ===")
tmp = tempfile.mkdtemp()
try:
    p = tr3.save(tmp, tag="test")
    chk(bool(p) and os.path.isfile(p), f"写日志 {p}")
    with io.open(p, encoding="utf-8") as f:
        line = f.readline().strip()
    rec = json.loads(line)
    chk("exp_per_hour" in rec and "status" in rec, "记录含 exp_per_hour/status")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nSTATS TRACKER TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)