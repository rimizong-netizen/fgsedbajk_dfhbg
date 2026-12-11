# -*- coding: utf-8 -*-
"""地图诊断页冒烟：建窗 -> 构建新诊断页 -> 断言画布真的画出了平台/绳索/巡逻/信息
不碰采集卡与注入（KINGSMAN_DRY / NO_CAPTURE）。
用法: python tools/mapdiag_smoke.py
"""
import os
import sys
import tkinter as tk

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import queue                          # noqa: E402
from ui.app import KingsmanUI        # noqa: E402


def main() -> int:
    app = KingsmanUI(queue.Queue())
    app.root.update()
    fr = tk.Frame(app.root)
    fr.pack(fill="both", expand=True)
    app._tab_mapview_cards(fr)
    app.root.update()
    app.root.update_idletasks()

    cv = app.mv_cv
    items = len(cv.find_all())
    txt = app.mv_txt.get("1.0", "end").strip()
    print(f"[mapdiag-smoke] 画布元素 {items} 个")
    print("[mapdiag-smoke] 信息面板前 12 行:")
    for ln in txt.splitlines()[:12]:
        print("   " + ln)

    # 断言
    assert items > 100, f"画布元素太少({items})，疑似没画平台/绳索"
    assert "平台" in txt and "绳索" in txt, "信息面板缺平台/绳索统计"
    assert "巡逻" in txt or "闭环" in txt, "信息面板缺巡逻信息"

    # 再走一次强制重绘，确认幂等不炸
    app._md2_draw()
    app.root.update()
    print("[mapdiag-smoke] 重绘 OK")
    print("[mapdiag-smoke] PASS")
    app.root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())