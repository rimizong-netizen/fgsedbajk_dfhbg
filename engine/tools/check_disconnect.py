# -*- coding: utf-8 -*-
"""掉线模板自检: 拿一张帧测「掉线对话框」模板匹配分数 (不套阈值, 便于判断模板截得对不对)

用法:
  python tools/check_disconnect.py                 # 测 frames/now.png
  python tools/check_disconnect.py 某张帧.png       # 测指定帧
  python tools/check_disconnect.py 帧.png --cut 300,200,620,420
        # 顺手把框 (x0,y0,x1,y1) 裁成新模板 vision/templates/disconnect.png 再复测

输出: 模板尺寸 / 阈值 / 最佳分数+位置 / 是否过阈值; 并把命中位置画到临时图便于肉眼复核。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import cv2  # noqa: E402

from farm.runner import load_config  # noqa: E402
from vision.disconnect import DisconnectDetector  # noqa: E402

TPL = os.path.join("vision", "templates", "disconnect.png")


def main():
    args = [a for a in sys.argv[1:]]
    cut = None
    if "--cut" in args:
        i = args.index("--cut")
        cut = tuple(int(v) for v in args[i + 1].split(","))
        del args[i:i + 2]
    frame_path = args[0] if args else os.path.join("frames", "now.png")

    frame = cv2.imread(frame_path)
    if frame is None:
        print(f"FAIL: 读不到帧 {frame_path}")
        return 1

    if cut:
        x0, y0, x1, y1 = cut
        crop = frame[y0:y1, x0:x1]
        os.makedirs(os.path.dirname(TPL), exist_ok=True)
        cv2.imwrite(TPL, crop)
        print(f"已裁新模板 {TPL} = {x1 - x0}x{y1 - y0} @({x0},{y0})")

    rc = (load_config().get("reconnect") or {})
    dd = DisconnectDetector(rc)
    if not dd.exists:
        print(f"FAIL: 没有模板 {dd.path} -> 先在 UI「> 截取掉线对话框」播种")
        return 1

    print(f"帧: {frame_path} {frame.shape[1]}x{frame.shape[0]}")
    print(f"模板: {dd.path} {dd._tpl.shape[1]}x{dd._tpl.shape[0]}  "
          f"阈值={dd.conf:.2f}  downscale={dd.downscale:g}")

    b = dd.best(frame)
    if b is None:
        print("FAIL: 帧不可用 (尺寸小于模板?)")
        return 1
    ok = b["conf"] >= dd.conf
    print(f"最佳匹配: conf={b['conf']:.4f} @({b['x']},{b['y']}) "
          f"{b['w']}x{b['h']}  -> {'过阈值 ✓' if ok else '不过阈值 ✗'}")
    if not ok:
        print("  模板截错/画面不符: 重截「掉线对话框」(或把 --cut 框对)")

    vis = frame.copy()
    cv2.rectangle(vis, (b["x"], b["y"]), (b["x"] + b["w"], b["y"] + b["h"]),
                  (0, 0, 255), 3)
    cv2.putText(vis, f"conf={b['conf']:.3f}", (b["x"], max(20, b["y"] - 8)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
    out = os.path.join(os.environ.get("TEMP", "."), "disconnect_check.png")
    cv2.imwrite(out, vis)
    print(f"命中位置已画 -> {out}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
