"""从整张画面裁出【确认】按钮模板，并立刻自测匹配

用法：
    .venv\\Scripts\\python.exe tools\\crop_confirm.py --in logs/snap_xxx.png --box 900,770,170,56
    .venv\\Scripts\\python.exe tools\\crop_confirm.py --in logs/snap_xxx.png --box 900,770,170,56 --name confirm_hover
    .venv\\Scripts\\python.exe tools\\crop_confirm.py --in snap.png --box ... --scale 0.5   # 若模板基准分辨率与采集不同

输出：assets/confirm/<name>.png（默认 confirm_normal），并打印：
  · 裁出的尺寸
  · 在整帧里重新匹配的最高分与命中位置（应该 ≈ 你给的 box 中心）
"""
import argparse
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--box", required=True, help="x,y,w,h（整帧坐标）")
    ap.add_argument("--name", default="confirm_normal")
    ap.add_argument("--scale", type=float, default=0.0,
                    help=">0 时把裁出的模板缩放到该比例（一般不用）")
    ap.add_argument("--pad", type=int, default=0, help="四周各留几像素（默认 0）")
    a = ap.parse_args()

    img = cv2.imread(a.src)
    if img is None:
        print(f"❌ 读不到 {a.src}")
        return 2
    h, w = img.shape[:2]
    try:
        x, y, bw, bh = [int(v) for v in a.box.split(",")]
    except Exception:                              # noqa: BLE001
        print("❌ --box 格式应为 x,y,w,h")
        return 2
    x = max(0, x - a.pad)
    y = max(0, y - a.pad)
    bw = min(w - x, bw + 2 * a.pad)
    bh = min(h - y, bh + 2 * a.pad)
    tpl = img[y:y + bh, x:x + bw].copy()
    if tpl.size == 0:
        print("❌ 裁剪为空（坐标越界）")
        return 2
    if a.scale and 0.05 < a.scale < 4:
        nw, nh = max(8, int(bw * a.scale)), max(8, int(bh * a.scale))
        tpl = cv2.resize(tpl, (nw, nh), interpolation=cv2.INTER_AREA)

    outdir = os.path.join("assets", "confirm")
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, f"{a.name}.png")
    cv2.imwrite(out, tpl)
    th, tw = tpl.shape[:2]
    print(f"  已保存 {out}  ({tw}x{th})")

    # 自测：拿模板在整帧里再匹配一次
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    tg = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    if th > gray.shape[0] or tw > gray.shape[1]:
        print("  ⚠ 模板比画面还大，无法自测")
        return 0
    res = cv2.matchTemplate(gray, tg, cv2.TM_CCOEFF_NORMED)
    _, mx, _, mloc = cv2.minMaxLoc(res)
    cx, cy = mloc[0] + tw // 2, mloc[1] + th // 2
    print(f"  自测：最高分 {mx:.3f}，命中中心 ({cx},{cy})")
    if mx < 0.9:
        print("  ⚠ 分数偏低：模板里可能带了变化的背景/动画；建议只截按钮本体、不含周围特效")
    print("  下一步：把路径填进 config/farm.yaml 的 um_bridge.confirm_templates")
    return 0


if __name__ == "__main__":
    sys.exit(main())