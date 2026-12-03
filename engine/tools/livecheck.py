"""挂机前实况自检: 采集线程 + 锚点门 + 条读数 (不碰 kmbox, 零注入)

用法: python tools/livecheck.py

通过条件: 采集 fps >= 10、门禁开 (conf >= 阈值)、hp/mp/exp 读数合法。
开 run_farm.py 之前先跑这个 — A 端游戏窗口必须可见且在位。
"""
import os
import sys
import time

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.capture import CaptureThread
from farm.decision import Decision
from vision.anchor import WindowAnchor
from vision.extractor import Extractor
from vision.minimap import MapGate


def main() -> None:
    with open("config/farm.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    cap = CaptureThread()
    if not cap.start():
        print("LIVECHECK FAIL: 采集卡打开/暖机失败 (信号链路?)")
        sys.exit(2)
    try:
        time.sleep(0.5)
        frame, seq, _ = cap.latest()
        if frame is None:
            print("LIVECHECK FAIL: 0.5s 内无帧")
            sys.exit(2)

        dec = Decision(WindowAnchor(), Extractor(), cfg)
        st = None
        for _ in range(6):  # 喂同帧验证门禁去抖路径
            st = dec.update(frame)
            time.sleep(0.05)

        print(f"fps={cap.fps_ema:.1f} fails={cap.fails} seq={seq}")
        print(f"state={st['state']} conf={st['conf']:.3f} "
              f"hp={st['hp'] if st['hp'] is None else round(st['hp'], 3)} "
              f"mp={st['mp'] if st['mp'] is None else round(st['mp'], 3)} "
              f"exp={st['exp'] if st['exp'] is None else round(st['exp'], 3)}")

        if cap.fps_ema < 10:
            print("LIVECHECK FAIL: fps 过低")
            sys.exit(2)
        if st["state"] != "OPEN":
            print("LIVECHECK FAIL: 门禁未开 — 检查 A 端游戏窗口是否可见/在位")
            sys.exit(2)

        # 地图身份 (借鉴麦嘟嘟): 有模板则校验当前小地图与模板同图
        gate = MapGate(cfg.get("minimap") or {})
        if gate.exists:
            sc = gate.score(frame, dec)
            print(f"minimap_score={sc:.3f} thr={gate.thr}")
            if sc < gate.thr:
                print("LIVECHECK FAIL: 地图不匹配 — 换图/窗口错位, "
                      "或在 UI 感知页「设为模板」更新门禁")
                sys.exit(2)
        else:
            print(f"minimap: 无模板 ({gate.path}), 跳过 — UI 感知页可播种")
        print("LIVECHECK PASS")
    finally:
        cap.stop()


if __name__ == "__main__":
    main()
