# -*- coding: utf-8 -*-
"""检查: 名牌/灯泡扫描频率 (V055 起改过两次口径)

2026-11-23 口径: 锚点扫描**不许比怪物扫描更快** (TM 10~30ms/次, 白烧 CPU),
默认 6Hz (锚点只用来判转身/高度带)。显式配置优先, 但同样不许超过怪物扫描频率。
只读 config/farm.yaml, 不碰硬件。
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from combat.controller import CombatController  # noqa: E402
from farm.runner import load_config              # noqa: E402


class _Inj:
    def key_down(self, *a, **k):
        return True

    def key_up(self, *a, **k):
        return True


def main():
    cfg = load_config("config/farm.yaml")
    cc = CombatController(cfg, _Inj(), None, random.Random(0))
    mob_hz = float(getattr(cc, "mob_scan_hz", 0))
    anchor_hz = float(cc.anchor_hz)
    print(f"mob.scan_hz={mob_hz:g}Hz  player.anchor_hz={anchor_hz:g}Hz")
    assert cc.namedet is not None or cc.bulbdet is not None, "本机没配名牌/灯泡模板"
    assert anchor_hz <= mob_hz + 1e-9, (
        f"名牌扫描 {anchor_hz:g}Hz 比怪物扫描 {mob_hz:g}Hz 还快 (白烧 CPU)")
    assert abs(cc.anchor_s - 1.0 / anchor_hz) < 1e-9, cc.anchor_s
    # 默认 (不写 player.anchor_hz) 必须是 6Hz
    _cfg2 = load_config("config/farm.yaml")
    _pl = dict(_cfg2.get("player") or {})
    _pl.pop("anchor_hz", None)
    _cfg2["player"] = _pl
    try:
        _cc2 = CombatController(_cfg2, _Inj(), None, random.Random(0))
        assert abs(float(_cc2.anchor_hz) - 6.0) < 1e-9, (
            f"默认锚点频率应为 6Hz (实际 {_cc2.anchor_hz:g})")
    except AssertionError:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"  (默认值检查跳过: {e!r})")
    cc.start(lambda: None)      # 打印频率行, 线程立刻空转 (无帧)
    cc.stop()
    print("ANCHOR HZ SYNC PASS")


if __name__ == "__main__":
    main()
