import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.test_abs_spec import make

fail = []
def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c: fail.append(m)

print("=== 兜底分块的节奏与单包上限（V323）===")
inj = make(auto=False, pace=250)
inj._abs_xy = (0, 0)
inj.abs_snap(900, 300)
mv = inj.client.moves
chk(len(mv) >= 2, f"分块条数 {len(mv)}：{mv}")
chk(all(abs(x) <= 300 and abs(y) <= 300 for x, y in mv), "单包 <=300px")
gaps = [inj.client._t[i] - inj.client._t[i-1] for i in range(1, len(inj.client._t))]
chk(all(g >= 0.19 for g in gaps), f"相邻间隔 >=200ms：{['%.0f' % (g*1000) for g in gaps]}ms")
chk(inj._abs_xy == (900, 300), f"记账到位 {inj._abs_xy}")

print()
print("节奏跟随验证 PASS" if not fail else f"节奏跟随验证 FAIL ({len(fail)} 项)")
sys.exit(0 if not fail else 1)
