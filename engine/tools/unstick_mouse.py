"""一键解卡：鼠标左键失效 / 疑似按键卡在按下状态时用

做的事（顺序执行，每步都有日志）：
  1) 排空 socket 残留应答（避免序号错位把后续命令带崩）
  2) unmask_all()：清掉盒子的屏蔽位（mask_left 会让左键彻底失效）
  3) 连发 4 次"左键抬起"（裸发送，不等 ACK）—— 清掉 Windows 侧"按下"状态
  4) 一次完整 down/up（让 HID 状态机对齐）
  5) 打印 isdown_left / isdown_right 最终状态

用法（分析机，engine 目录；先关掉 KINGSMAN，避免两个客户端抢同一个盒子）：
    .venv\\Scripts\\python.exe tools\\unstick_mouse.py
    .venv\\Scripts\\python.exe tools\\unstick_mouse.py --button right
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--button", default="left", choices=["left", "right", "middle"])
    a = ap.parse_args()

    from kmbox_universal import commands as cmd
    from core.injector import Injector

    inj = Injector()
    if not inj.connect():
        print("❌ KMBOX 连接失败（检查盒子电源/网线/IP；也确认没有第二个 KINGSMAN 在跑）")
        return 2
    c = inj.client
    code = {"left": cmd.CMD_MOUSE_LEFT,
            "right": cmd.CMD_MOUSE_RIGHT,
            "middle": cmd.CMD_MOUSE_MIDDLE}[a.button]
    mask = {"left": 0x01, "right": 0x02, "middle": 0x04}[a.button]

    print(f"  进入时: isdown_{a.button}="
          f"{getattr(c, f'isdown_{a.button}')()}  mask_flag={getattr(c, '_mask_flag', 'n/a')}")

    # 1) 排空
    try:
        inj._drain_sock()
        print("  [1] 已排空 socket 残留")
    except Exception as e:                         # noqa: BLE001
        print(f"  [1] 排空失败（忽略）: {e!r}")

    # 2) 解屏蔽
    try:
        c.unmask_all()
        print("  [2] unmask_all() 已发")
    except Exception as e:                         # noqa: BLE001
        print(f"  [2] unmask_all 失败: {e!r}")

    # 3) 裸发抬起 ×4
    def fire_up():
        head = c._next_head(code)
        c._mouse.buttons &= ~mask
        c._sock.sendto(head.to_bytes() + c._mouse.to_bytes(), c._server)

    for i in range(4):
        try:
            fire_up()
            print(f"  [3] 裸发抬起 #{i + 1} OK")
        except Exception as e:                     # noqa: BLE001
            print(f"  [3] 裸发抬起 #{i + 1} 失败: {e!r}")
        time.sleep(0.12)

    # 4) 完整 down/up
    try:
        inj._drain_sock()
        c.button(a.button, True)
        time.sleep(0.06)
        c.button(a.button, False)
        print("  [4] 一次完整 down/up 完成")
    except Exception as e:                         # noqa: BLE001
        print(f"  [4] down/up 失败: {e!r}")

    time.sleep(0.2)
    print(f"  结束时: isdown_{a.button}="
          f"{getattr(c, f'isdown_{a.button}')()}  mask_flag={getattr(c, '_mask_flag', 'n/a')}")
    try:
        inj.close()
    except Exception:                              # noqa: BLE001
        pass
    print("  完成。若系统里左键仍失效，下一步：游戏机上禁用/启用该 HID 鼠标设备强制重枚举")
    return 0


if __name__ == "__main__":
    sys.exit(main())