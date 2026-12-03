import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.test_abs_spec import make

fail = []
def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c: fail.append(m)

print("=== 首条 move 先撞角，再定位（V323）===")
inj = make()
inj._abs_ok = False          # 模拟本次接管还没归零
inj._abs_xy = (777, 333)
ok = inj.abs_snap(960, 540)
autos = list(inj.client.autos)
chk(ok, "abs_snap 成功")
chk(len(autos) >= 3, f"先撞角两段 + 首跳一条 = {len(autos)} 条 auto：{autos}")
chk(autos[0][1] == 0 and autos[0][0] < 0, "第一条是撞角 X 段（只负向 X）")
chk(autos[1][0] == 0 and autos[1][1] < 0, "第二条是撞角 Y 段（只负向 Y）")
chk(autos[-1][0] > 0 and autos[-1][1] > 0, f"最后一条是首跳到目标：{autos[-1]}")
chk(inj._abs_xy == (960, 540), f"记帐到位 {inj._abs_xy}")

print()
print("首条move撞角验证 PASS" if not fail else f"首条move撞角验证 FAIL ({len(fail)} 项)")
sys.exit(0 if not fail else 1)
