"""从一张整帧截图里裁触发模板（比用游戏 UI 原图更可靠：带真实渲染/缩放/抗锯齿）

用法：
    # 裁一个
    .venv\\Scripts\\python.exe tools\\crop_trigger_template.py --frame logs/trigger_probe_frame.png \
        --box 668,252,200,34 --name live_title

    # 裁完立刻用同一帧自测（应≈1.000），并给出"把弹窗区域涂黑后"的分数（越接近0越不会误触）
    .venv\\Scripts\\python.exe tools\\crop_trigger_template.py --frame ... --box ... --name ... --verify

    # 追加进 config/farm.yaml 的 lie.trigger_templates
    .venv\\Scripts\\python.exe tools\\crop_trigger_template.py --frame ... --box ... --name ... --register
"""
import argparse
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.imgio import imread_u, imwrite_u  # noqa: E402

DEST = os.path.join("assets", "trigger")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frame", required=True)
    ap.add_argument("--box", required=True, help="x,y,w,h（整帧坐标）")
    ap.add_argument("--name", required=True)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--verify-blank", default="",
                    help="可选：验证时把这些区域涂黑，格式 x,y,w,h;x,y,w,h")
    ap.add_argument("--register", action="store_true")
    a = ap.parse_args()

    frame = imread_u(a.frame, cv2.IMREAD_COLOR)
    if frame is None:
        print(f"❌ 读不到 {a.frame}")
        return 2
    h, w = frame.shape[:2]
    x, y, bw, bh = [int(v) for v in a.box.split(",")]
    x = max(0, min(x, w - 1))
    y = max(0, min(y, h - 1))
    bw = max(8, min(bw, w - x))
    bh = max(8, min(bh, h - y))
    tpl = frame[y:y + bh, x:x + bw].copy()
    os.makedirs(DEST, exist_ok=True)
    name = a.name if a.name.startswith("tm_") else "tm_" + a.name
    out = os.path.join(DEST, f"{name}.png")
    imwrite_u(out, tpl)
    print(f"  已保存 {out}  {bw}x{bh}")

    if a.verify:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        tg = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
        s = float(cv2.minMaxLoc(cv2.matchTemplate(g, tg, cv2.TM_CCOEFF_NORMED))[1])
        print(f"  自测（同帧）：{s:.3f}")
        if a.verify_blank:
            g2 = g.copy()
            for part in a.verify_blank.split(";"):
                bx, by, bw2, bh2 = [int(v) for v in part.split(",")]
                g2[max(0, by):by + bh2, max(0, bx):bx + bw2] = 0
            s2 = float(cv2.minMaxLoc(cv2.matchTemplate(g2, tg, cv2.TM_CCOEFF_NORMED))[1])
            print(f"  自测（弹窗涂黑后）：{s2:.3f}")

    if a.register:
        try:
            import io
            import yaml
            p = os.path.join("config", "farm.yaml")
            with io.open(p, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            lie = doc.setdefault("lie", {})
            lst = list(lie.get("trigger_templates") or [])
            rel = out.replace("\\", "/")
            if rel not in lst:
                lst.append(rel)
                lie["trigger_templates"] = lst
                with io.open(p, "w", encoding="utf-8", newline="\n") as f:
                    yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
                print(f"  已追加到 farm.yaml（共 {len(lst)} 项）")
            else:
                print("  farm.yaml 里已存在")
        except Exception as e:                     # noqa: BLE001
            print(f"⚠ 写配置失败: {e!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())