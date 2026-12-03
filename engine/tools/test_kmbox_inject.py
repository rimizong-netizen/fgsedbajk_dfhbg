"""M1-⑦b kmbox 键鼠注入测试 (需要 A 端已准备安全落点!)

用法: python tools/test_kmbox_inject.py

前置条件 (缺一不可):
  1. A 笔记本上打开 [记事本] 并点击文本区
  2. 焦点在记事本上 (别停在游戏里!)
  3. 输入法切英文 (或中文直接可上屏)

测试内容:
  1. type_text 打一行 ASCII (延迟80ms/键)
  2. HidKey 枚举探查 (后续 M3 游戏键位要用)
  3. 鼠标相对移动 (60,30) -> (-60,-30) 净零微移
"""
import sys
import time

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import yaml


def main() -> None:
    from core.devcfg import load as _load_dev
    cfg = _load_dev("config/device.yaml")["kmbox"]
    uuid = cfg.get("uuid") or cfg["mac"]

    from kmbox_universal import HidKey, KMBoxClient

    c = KMBoxClient(cfg["ip"], int(cfg["port"]), uuid, timeout=2.0)
    print(f"connected: ip={cfg['ip']}:{cfg['port']}")

    members = sorted(n for n in dir(HidKey) if not n.startswith("_"))
    print(f"HidKey 成员数={len(members)} 样例: {members[:12]}")

    msg = "engine B->A inject test 2026-10-07"
    t0 = time.perf_counter()
    ok1 = c.type_text(msg, delay_ms=80)
    dt = (time.perf_counter() - t0) * 1000
    print(f"type_text: {ok1} ({dt:.0f}ms, {len(msg)}字符)")

    time.sleep(0.3)
    ok2 = c.move(60, 30)
    time.sleep(0.25)
    ok3 = c.move(-60, -30)
    print(f"mouse jiggle: down={ok2} back={ok3} (净零)")

    c.close()
    if ok1 and ok2 and ok3:
        print("PASS: 注入通路全通 (记事本里应该已经出现那行字)")
        sys.exit(0)
    print(f"FAIL: type={ok1} move={ok2}/{ok3}")
    sys.exit(1)


if __name__ == "__main__":
    main()
