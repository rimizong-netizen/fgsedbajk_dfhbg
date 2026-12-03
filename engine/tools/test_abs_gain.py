import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.devcfg import load

km = load("config/device.yaml")["kmbox"]
fail = []
def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c: fail.append(m)

print("=== abs_gain 配置与换算（V323）===")
chk("abs_gain" in km, "device.yaml 有 abs_gain")
chk(0.05 <= float(km["abs_gain"]) <= 5, f"abs_gain={km['abs_gain']} 在合理区间")

from tools.test_abs_spec import make
inj = make(gain=0.5)
inj.abs_snap(300, 0)
chk(inj.client.autos[0][1] == 0 and inj.client.autos[0][0] == 600, f"gain=0.5 -> 下发 600（{inj.client.autos[0]}）")
chk(inj._abs_xy == (300, 0), f"记账按真实位移 {inj._abs_xy}")

print()
print("abs_gain 验证 PASS" if not fail else f"abs_gain 验证 FAIL ({len(fail)} 项)")
sys.exit(0 if not fail else 1)
