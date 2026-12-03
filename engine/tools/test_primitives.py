"""M3 原语实机测试: 倒计时 -> 右走 -> 左走 -> 跳 -> 攻击x3

用法: python tools/test_primitives.py

前置 (A 端):
  1. 点击游戏画面让游戏窗口获得焦点, 手离开键盘鼠标
  2. 角色处于安全位置 (村庄/无怪图, 平坦地面)
  3. 输入法随意 (方向键/Alt/Ctrl 不受 IME 影响)

安全:
  - 每个动作注入前重新抓帧核验锚点 conf>=阈值, 门禁失败自动跳过
  - Ctrl+C 中止 -> try/finally 保证抬键, 不吞键
  - 序列总时长 < 10s; 序列内不同时按组合键 (不触发 Windows 快捷键)
"""
import os
import sys
import time

import cv2
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.injector import Injector
from core.primitives import Primitives
from vision.anchor import WindowAnchor
from vision.extractor import Extractor


def open_cap():
    with open("config/device.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)["capture"]
    cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg["size"][0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg["size"][1])
    cap.set(cv2.CAP_PROP_FPS, cfg.get("fps", 60))
    time.sleep(0.5)
    s, tries = float("inf"), 0
    while tries < 60 and s >= 5.0:
        ret, fr = cap.read()
        if not ret:
            break
        s = float(cv2.cvtColor(fr[58:80, 300:1200], cv2.COLOR_BGR2GRAY).std())
        tries += 1
        if s >= 5.0:
            time.sleep(0.1)
    print(f"warmup: {tries} frames, title_std={s:.2f}")
    return cap


def main() -> None:
    anchor = WindowAnchor()
    ext = Extractor()
    cap = open_cap()
    if not cap.isOpened():
        print("FAIL: 采集卡打开失败")
        sys.exit(2)

    inj = Injector()
    if not inj.connect():
        print("FAIL: kmbox 连接失败")
        sys.exit(2)
    print("kmbox connected; keybinds:",
          {k: v.name for k, v in inj.keys.items()})

    def gate():
        ret, frame = cap.read()
        if not ret:
            return False, 0.0
        _, _, _, _, conf = anchor.locate(frame)
        return conf >= anchor.threshold, conf

    pre = Primitives(inj, gate)
    rc = 1
    print("A 端就绪后序列自动开始 (3s 倒计时, Ctrl+C 中止) ...")
    try:
        for i in (3, 2, 1):
            print(f"  {i}...")
            time.sleep(1)
        ok1 = pre.walk("right", 800)
        time.sleep(0.7)
        ok2 = pre.walk("left", 800)
        time.sleep(0.7)
        ok3 = pre.jump()
        time.sleep(0.6)
        ok4 = pre.attack(3, 450)
        time.sleep(0.3)

        ret, frame = cap.read()
        if ret:
            x, y, _, _, conf = anchor.locate(frame)
            print(f"final: conf={conf:.3f}"
                  f" hp={ext.bar_fill(frame, 'hp_bar', x, y):.3f}"
                  f" mp={ext.bar_fill(frame, 'mp_bar', x, y):.3f}"
                  f" exp={ext.bar_fill(frame, 'exp_bar', x, y):.3f}")
        print(f"ops_ok={pre.ops_ok} skipped={pre.ops_skipped}")
        if all([ok1, ok2, ok3, ok4]) and pre.ops_skipped == 0:
            print("PASS: 原语序列执行完毕 -> 请核对 A 端角色表现")
            rc = 0
        else:
            print("FAIL: 有动作被门禁跳过或 ACK 失败")
    except KeyboardInterrupt:
        print("\nABORT: 用户中止 (抬键已保底)")
        rc = 3
    finally:
        inj.close()
        cap.release()
    sys.exit(rc)


if __name__ == "__main__":
    main()
