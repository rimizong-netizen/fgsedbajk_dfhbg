# -*- coding: utf-8 -*-
"""按当前 farm.yaml 打印掉线重连的**实际动作序列** (dry-run, 不点任何东西)

用途: 掉线前先确认"程序会点哪里" —— 序号/坐标/确认按钮是否都按预期解析。
用法: python tools/reconnect_plan.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from farm.runner import load_config  # noqa: E402


def main():
    rc = load_config().get("reconnect") or {}
    print(f"自动重连: {'开' if rc.get('auto_login') else '关'}"
          f"  掉线模板={rc.get('template')} conf={rc.get('conf')}"
          f"  冻住{rc.get('freeze_s')}s")

    def _clicks(key):
        out = []
        for it in (rc.get(key) or []):
            try:
                out.append((int(it[0]), int(it[1])))
            except (TypeError, ValueError, IndexError):
                pass
        return out

    def _one(key):
        v = rc.get(key) or None
        try:
            return (int(v[0]), int(v[1])) if v and (int(v[0]) or int(v[1])) else None
        except (TypeError, ValueError, IndexError):
            return None

    clicks = {"大区": _clicks("server_click"), "频道": _clicks("channel_click"),
              "角色": _clicks("char_click")}
    confs = {"大区": _one("server_confirm_click"), "频道": _one("channel_confirm_click"),
             "角色": _one("char_confirm_click")}
    idxs = {"大区": int(rc.get("server_idx") or 0), "频道": int(rc.get("channel_idx") or 0),
            "角色": int(rc.get("char_idx") or 0)}

    print("\n流程: 确定 -> 点【连接】 -> " + " -> ".join(
        (f"【{n}】第{i}个" if i else f"(跳过{n})") for n, i in idxs.items()) + " -> 等 HP 回来")
    cc = rc.get("connect_click") or [0, 0]
    print(f"  【连接】: 坐标 ({int(cc[0])},{int(cc[1])})  "
          f"最多点 {rc.get('connect_tries', 3)} 次 (有模板时按按钮消失判定)")

    for name, i in idxs.items():
        if i <= 0:
            print(f"  {name}: 跳过 (序号 0)")
            continue
        pos = clicks[name][i - 1] if 1 <= i <= len(clicks[name]) else None
        cf = confs[name]
        if pos:
            step = f"点 @{pos}"
        else:
            step = f"键盘 {rc.get({'大区': 'server_key', '频道': 'channel_key', '角色': 'char_key'}[name], 'down')}×{i - 1} + 回车"
        print(f"  {name}: 第 {i} 个 -> {step}" + (f" -> 再点【进入】@{cf}" if cf else ""))
        if pos is None and not clicks[name]:
            print(f"     ⚠ {name} 没标定坐标 -> 退回键盘方式")

    print(f"\n回来判定: HP > {rc.get('hp_back_min', 0.005)} 连续 3 帧; "
          f"超时 {rc.get('login_timeout_s')}s 交还给人")


if __name__ == "__main__":
    main()
