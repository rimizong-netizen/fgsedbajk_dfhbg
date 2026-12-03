"""KMBOX 绝对定位增益标定（30 秒，一次搞定）

原理:
  设备"发 600px 实际走 k*600px"，k 未知时绝对定位永远差一个比例。
  做法: 先撞到左上角(0,0)，再单独发一条 +600,+0，看光标落在屏幕哪里：
      gain = 光标最终 x / 600
  然后写回 config/device.yaml 的 kmbox.abs_gain，abs_snap 会自动 发送量=需要量/gain。

用法:
  python tools\\calibrate_kmbox.py            # 交互式（会真的动鼠标）
  python tools\\calibrate_kmbox.py --step 600 --write
"""
import argparse
import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=600, help="单条报文位移")
    ap.add_argument("--write", action="store_true", help="把结果写回 device.yaml")
    a = ap.parse_args()

    from core.injector import Injector
    inj = Injector()
    if getattr(inj, "dry", False):
        print("❌ KINGSMAN_DRY=1（演练模式），不会真的移动鼠标；去掉环境变量再跑")
        return 2
    if not inj.connect():
        print("❌ KMBOX 连接失败（检查 192.168.2.188 / 网卡）")
        return 2

    print("① 撞角（把光标推到左上角）…")
    inj.home_cursor()
    time.sleep(0.4)
    print("   现在光标应该在屏幕左上角 (0,0)")

    print(f"② 单发一条 +{a.step}px 向右…")
    inj.client.move(a.step, 0)
    time.sleep(0.4)

    print("\n请看着游戏机屏幕上的光标位置，告诉我它现在大约在 x = 多少像素 "
          f"（整屏宽度 {inj.screen_w}）")
    try:
        observed = float(input("  光标 x ≈ ").strip())
    except Exception:                              # noqa: BLE001
        print("  没读到输入，退出")
        return 2
    if observed <= 0:
        print("  ❌ 光标没动（0），说明这条报文被设备丢了；把 --step 降到 400/300 再试")
        return 1

    gain = round(observed / float(a.step), 3)
    print(f"\n③ 设备增益 gain = {observed:.0f} / {a.step} = **{gain}**")
    print(f"   → 发 1px 实际走 {gain}px；abs_snap 会按 需要量/{gain} 发送")

    if a.write:
        p = "config/device.yaml"
        s = io.open(p, encoding="utf-8").read()
        if "abs_gain:" in s:
            import re
            s = re.sub(r"^\s+abs_gain:.*$",
                       f"  abs_gain: {gain}                # 实测: 发 1px 实际走 {gain}px",
                       s, count=1, flags=re.M)
        else:
            s = s.replace("  abs_step_px:", f"  abs_gain: {gain}                # 实测增益（发1px走{gain}px）\n  abs_step_px:", 1)
        io.open(p, "w", encoding="utf-8", newline="\n").write(s)
        print(f"   已写入 {p} 的 kmbox.abs_gain = {gain}")
    else:
        print("   （加 --write 可自动写回 config/device.yaml）")

    # 验证: 撞角后直接定位到屏幕中心，再让用户看
    inj.home_cursor()
    time.sleep(0.3)
    cx, cy = inj.screen_w // 2, inj.screen_h // 2
    for _ in range(12):
        inj.abs_snap(cx, cy)
        time.sleep(0.16)
    print(f"\n④ 验证: 已尝试定位到屏幕中心 ({cx},{cy})；若光标恰好在中心 -> 校准成功")
    try:
        inj.close()
    except Exception:                              # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())