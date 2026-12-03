"""M4 挂机主循环入口 (CLI)

用法: python tools/run_farm.py [--minutes N] [--hp-t 0.55] [--mp-t 0.35]

前置 (A 端):
  1. 游戏窗口获得焦点, 手离开键鼠
  2. 快捷栏 1=HP红药 2=MP蓝药 (药备足; 强力攻击耗蓝快)
  3. 角色处于练级图安全站位

Ctrl+C 优雅停止: 抬键保底 + 统计汇总
UI 版入口: python kingsman_main.py (共享 tools/farm_runner.Session)
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from farm.runner import Session, load_config


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=None, help="运行时长(默认无限, Ctrl+C 停)")
    ap.add_argument("--hp-t", type=float, default=None, help="HP喝药阈值覆盖")
    ap.add_argument("--mp-t", type=float, default=None, help="MP喝药阈值覆盖")
    args = ap.parse_args()

    cfg = load_config("config/farm.yaml")
    if args.hp_t is not None:
        cfg["potion"]["hp_threshold"] = args.hp_t
    if args.mp_t is not None:
        cfg["potion"]["mp_threshold"] = args.mp_t

    session = Session(cfg, minutes=args.minutes)
    session.run()
    sys.exit(session.rc)


if __name__ == "__main__":
    main()
