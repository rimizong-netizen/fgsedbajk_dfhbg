import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.devcfg import load

km = load("config/device.yaml")["kmbox"]
fail = []
def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c: fail.append(m)

print("=== 跟随参数合理性（V323）===")
chk(bool(km.get("abs_auto_move")), f"abs_auto_move={km.get('abs_auto_move')}（短时长 move_auto 优先）")
chk(30 <= int(km.get("abs_auto_dur_ms", 60)) <= 120, f"abs_auto_dur_ms={km.get('abs_auto_dur_ms')} 在 [30,120]")
chk(int(km.get("abs_pace_ms", 250)) >= 200, f"abs_pace_ms={km.get('abs_pace_ms')} >= 200（兜底不丢包）")
chk(int(km.get("abs_step_px", 300)) <= 300, f"abs_step_px={km.get('abs_step_px')} <= 300（单包上限）")
chk(2 <= int(km.get("abs_deadband_px", 2)) <= 4, f"abs_deadband_px={km.get('abs_deadband_px')} 在 [2,4]")
chk(float(km.get("abs_sync_window_s", 4)) >= 3, f"abs_sync_window_s={km.get('abs_sync_window_s')} >= 3（1s 会误触发重撞角）")

from tools.test_abs_spec import make
inj = make()
durs = []
for tgt in ((300, 200), (1200, 800), (1900, 1070)):
    inj._abs_xy = (0, 0)
    inj.abs_snap(*tgt)
    durs.append(inj.client.autos[-1][2])
# V372：跟踪档改用短动画（abs_track_dur_ms 默认 18，范围 [6,60]），
# 首跳/ glide 档仍是 [60,400]。这里按新语义校验。
chk(all(6 <= d <= 60 for d in durs), f"跟踪档三档时长均在 [6,60]：{durs}")
chk(durs[0] <= durs[-1], f"距离越大时长不缩短：{durs}")
chk(int(km.get("abs_track_dur_ms", 18)) <= 30,
    f"abs_track_dur_ms={km.get('abs_track_dur_ms')} <= 30（跟踪档要短）")
chk(bool(km.get("abs_wait_anim", True)),
    f"abs_wait_anim={km.get('abs_wait_anim')}（必须等动画结束再记账，否则累积漂移）")

print()
print("跟随参数验证 PASS" if not fail else f"跟随参数验证 FAIL ({len(fail)} 项)")
sys.exit(0 if not fail else 1)
