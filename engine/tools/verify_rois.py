"""ROI 标定核验: 匹配窗口锚点 -> 按 rois.yaml 画框 -> frames/overlay.png

用法: python tools/verify_rois.py [校准帧=frames/calib_0.png]

人工(或读图)检查: 绿框=窗口外框, 红=HP, 蓝=MP, 亮绿=EXP, 黄=小地图, 白=HP数字
不贴合就改 config/rois.yaml 再跑, 直到全部对齐。
"""
import os
import sys

import cv2
import yaml


def main() -> None:
    frame_path = sys.argv[1] if len(sys.argv) > 1 else "frames/calib_0.png"
    with open("config/rois.yaml", encoding="utf-8") as f:
        rois = yaml.safe_load(f)
    win = rois["window"]

    frame = cv2.imread(frame_path)
    if frame is None:
        print("FAIL: 读帧失败", frame_path)
        sys.exit(2)

    # 锚点模板: 不存在则从本帧按 estimate_origin 裁剪生成
    tmpl_path = win["anchor_template"]
    if not os.path.exists(tmpl_path):
        os.makedirs(os.path.dirname(tmpl_path), exist_ok=True)
        ox, oy = win["estimate_origin"]
        cw, ch = win["estimate_crop"]
        cv2.imwrite(tmpl_path, frame[oy:oy + ch, ox:ox + cw])
        print(f"锚点模板已生成 -> {tmpl_path} ({cw}x{ch} from {ox},{oy})")

    tmpl = cv2.imread(tmpl_path)
    tstd = float(tmpl.std())
    if tstd < 8.0:
        print(f"FAIL: 模板方差过低 std={tstd:.1f} — 裁到了纯色区(窗口可能已移动), 需要重新估算 estimate_origin")
        sys.exit(3)
    res = cv2.matchTemplate(frame, tmpl, cv2.TM_CCOEFF_NORMED)
    _, conf, _, loc = cv2.minMaxLoc(res)
    mx, my = loc
    W, H = win["size"]
    print(f"anchor conf={conf:.3f} at ({mx},{my}) template_std={tstd:.1f}")

    vis = frame.copy()
    cv2.rectangle(vis, (mx, my), (mx + W, my + H), (0, 255, 0), 2)
    cv2.putText(vis, f"window conf={conf:.3f}", (mx, max(18, my - 8)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

    colors = {
        "hp_bar": (0, 0, 255), "mp_bar": (255, 0, 0), "exp_bar": (0, 255, 0),
        "hp_text": (255, 255, 255), "minimap": (0, 255, 255),
    }
    for name, r in rois["rois"].items():
        x = int(mx + r["x"] * W)
        y = int(my + r["y"] * H)
        rw = max(2, int(r["w"] * W))
        rh = max(2, int(r["h"] * H))
        c = colors.get(name, (255, 0, 255))
        cv2.rectangle(vis, (x, y), (x + rw, y + rh), c, 2)
        ly = y - 5 if y > 16 else y + rh + 14
        cv2.putText(vis, name, (x, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.5, c, 2)

    cv2.imwrite("frames/overlay.png", vis)
    print("-> frames/overlay.png")
    if conf < win["match_threshold"]:
        print(f"WARN: conf {conf:.3f} < 阈值 {win['match_threshold']}, 检查锚点模板/窗口是否被遮挡")


if __name__ == "__main__":
    main()
