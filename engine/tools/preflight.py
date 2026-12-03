"""M4 预检: 离线校验配置/键位/决策层, 不碰采集卡与 kmbox 网络

检查项:
  1. farm.yaml 分段齐全 (potion/macro/safety/vision/route_point)
  2. keybinds 六键齐全且 HidKey 枚举合法 (含 hp_pot/mp_pot)
  3. Decision 在 frames/calib_0.png 上: 门禁去抖开、hp/mp/exp 读数合理
  4. 视觉单 tick 耗时 < 100ms (10Hz 可行性)
  5. FarmLoop 配置装配可完成 (含 M6c 黄点模块)

用法: python tools/preflight.py
"""
import os
import sys
import time

import cv2
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from farm.decision import Decision
from core.injector import Injector
from farm.loop import FarmLoop
from vision.anchor import WindowAnchor
from vision.extractor import Extractor


def main() -> None:
    with open("config/farm.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 1) 配置分段
    for k in ("potion", "macro", "safety", "vision", "mob", "minimap", "player",
              "route", "route_point"):
        assert k in cfg, f"farm.yaml 缺 [{k}] 段"
    print(f"[1] farm.yaml OK  hp_t={cfg['potion']['hp_threshold']} "
          f"mp_t={cfg['potion']['mp_threshold']} atk={cfg['macro']['attack_interval_ms']}ms "
          f"mob_map={cfg['mob'].get('map')} job={cfg['player'].get('job') or '-'} "
          f"route={(cfg['route'].get('file') or '-')}")

    # 2) 键位 + HidKey 枚举
    inj = Injector()
    for n in ("hp_pot", "mp_pot", "attack", "jump", "left", "right", "up", "down"):
        assert n in inj.keys, f"keybinds 缺 {n}"
    print(f"[2] keybinds OK  {sorted(inj.keys)}")

    # 3) Decision 离线回放 (calib 帧)
    frame = cv2.imread("frames/calib_0.png")
    assert frame is not None, "frames/calib_0.png 缺失, 先跑 tools/grab_frame.py"
    dec = Decision(WindowAnchor(), Extractor(), cfg)
    st = None
    t0 = time.perf_counter()
    for _ in range(10):
        st = dec.update(frame)
    tick_ms = (time.perf_counter() - t0) / 10 * 1000.0
    assert st["gate"] is True, f"10 tick 后注入门未开: state={st['state']} conf={st['conf']:.3f}"
    hp, mp, exp = st["hp"], st["mp"], st["exp"]
    assert hp is not None and hp > 0.9, f"hp 读数异常: {hp}"
    assert mp is not None and mp > 0.9, f"mp 读数异常: {mp}"
    assert exp is not None and 0.3 < exp < 0.55, f"exp 读数异常: {exp}"
    print(f"[3] Decision OK  state={st['state']} conf={st['conf']:.3f} "
          f"hp={hp:.3f} mp={mp:.3f} exp={exp:.3f}")

    # 4) 视觉 tick 耗时
    print(f"[4] vision tick = {tick_ms:.1f}ms (budget 100ms)")
    assert tick_ms < 100.0, "单tick超预算, 考虑降 anchor 搜索范围或提 update_ms"

    # 5) FarmLoop 装配
    class _StubCap:
        fps_ema = 50.0

        def latest(self):
            return frame, 1, time.monotonic()

    loop = FarmLoop(inj, _StubCap(), dec, cfg)
    assert loop.hp_t > 0 and loop.combat.atk_iv > 0 and loop.jump_every[0] < loop.jump_every[1]
    assert loop.ppoint is not None, "M6c 黄点模块未装配 (route_point.enabled?)"
    hit = loop.ppoint.locate(frame, dec)
    pos, ok = loop.ppoint.feed(hit) if hit else (None, False)
    print(f"[5] FarmLoop OK  summary={loop.summary}")
    print(f"    [M6c] dot={'%.0f,%.0f' % pos if pos else '-'} "
          f"confirmed={ok} candidates={hit.get('candidates') if hit else 0}")
    # 离线原因三分支锁 (rx=None 对齐失败曾会 {rx:.0f} TypeError 崩循环)
    assert "丢失" in loop._why_off_route(None, None, None, -1.0)
    assert "对齐失败" in loop._why_off_route((61, 91), None, None, 0.12)
    assert "(61,91)" in loop._why_off_route((61, 91), 61, 91, 0.9)
    print("    [M6c] off-route why 三分支 OK (无底图/对齐失败不崩)")

    print("PREFLIGHT PASS")


if __name__ == "__main__":
    main()
