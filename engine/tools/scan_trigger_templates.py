"""触发模板 体检 / 导入 / 实拍验证（Unicode 路径安全，递归扫描）

用法（engine 目录）：
    # 1) 只看模板（尺寸/通道/最小边/是否可用）
    .venv\\Scripts\\python.exe tools\\scan_trigger_templates.py --dir "C:\\Users\\Administrator\\Desktop\\触发模板"

    # 2) 导入 assets/trigger/ 并写入 config/farm.yaml 的 lie.trigger_templates
    .venv\\Scripts\\python.exe tools\\scan_trigger_templates.py --dir "...\\触发模板" --import --min-side 60

    # 3) 用实时采集帧看各模板匹配分（没有弹窗时应偏低）
    .venv\\Scripts\\python.exe tools\\scan_trigger_templates.py --dir "...\\触发模板" --live
"""
import argparse
import os
import sys

import cv2

import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from core.imgio import imread_u, imwrite_u  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join("assets", "trigger")
EXTS = (".png", ".jpg", ".jpeg", ".bmp")


def collect(src):
    files = []
    for root, _dirs, names in os.walk(src):
        for f in sorted(names):
            if f.lower().endswith(EXTS):
                files.append(os.path.join(root, f))
    return sorted(files)


def to_bgr_alpha_composited(img):
    """BGRA -> 裁紧不透明区 -> 黑底合成 BGR；返回 (bgr, note)"""
    if img.ndim != 3 or img.shape[2] != 4:
        bgr = img if img.ndim == 3 else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        return bgr, "原样"
    bgr = img[:, :, :3].astype("float32")
    al = img[:, :, 3].astype("float32") / 255.0
    comp = (bgr * al[:, :, None]).astype("uint8")
    ys, xs = (al > 0.12).nonzero()
    if len(xs) == 0:
        return None, "alpha 全透明"
    comp = comp[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return comp, f"alpha裁紧 {comp.shape[1]}x{comp.shape[0]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--import", dest="do_import", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--min-side", type=int, default=60)
    a = ap.parse_args()

    src = os.path.abspath(a.dir)
    if not os.path.isdir(src):
        print(f"❌ 目录不存在: {src}")
        return 2

    files = collect(src)
    print(f"=== 扫描 {src}（递归）共 {len(files)} 张 ===")
    ok, skipped = [], []
    for p in files:
        rel = os.path.relpath(p, src)
        raw = imread_u(p, cv2.IMREAD_UNCHANGED)
        if raw is None:
            print(f"  {rel:<44}读取失败")
            skipped.append((p, "读不到"))
            continue
        bgr, note = to_bgr_alpha_composited(raw)
        if bgr is None:
            print(f"  {rel:<44}{note}")
            skipped.append((p, note))
            continue
        h, w = bgr.shape[:2]
        small = min(h, w) < a.min_side
        flat = float(bgr.std()) < 3.0
        flag = "← 太小" if small else ("← 纯色" if flat else "")
        print(f"  {rel:<44}{w}x{h:<10}{note:<18}{flag}")
        if small:
            skipped.append((p, f"边 {min(h, w)} < {a.min_side}"))
        elif flat:
            skipped.append((p, "几乎纯色"))
        else:
            ok.append(p)

    print(f"\n  可用 {len(ok)}，跳过 {len(skipped)}")
    for p, why in skipped:
        print(f"    ✗ {os.path.relpath(p, src)} — {why}")

    # ---- 实时帧验证 ----
    if a.live:
        try:
            from core.capture import CaptureThread
            import time
            cap = CaptureThread("config/device.yaml")
            if cap.acquire("trig-scan"):
                time.sleep(0.8)
                fr, _seq, _t = cap.latest()
                cap.stop()
                if fr is not None:
                    g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                    print(f"\n=== 实时帧 {fr.shape[1]}x{fr.shape[0]} 上各模板最高分 ===")
                    for p in ok:
                        t, _ = to_bgr_alpha_composited(imread_u(p, cv2.IMREAD_UNCHANGED))
                        if t is None:
                            continue
                        tg = cv2.cvtColor(t, cv2.COLOR_BGR2GRAY)
                        if tg.shape[0] > g.shape[0] or tg.shape[1] > g.shape[1]:
                            continue
                        s = float(cv2.minMaxLoc(
                            cv2.matchTemplate(g, tg, cv2.TM_CCOEFF_NORMED))[1])
                        print(f"  {os.path.basename(p):<34}{s:.3f}")
            else:
                print("⚠ 采集打不开，跳落实时验证")
        except Exception as e:                     # noqa: BLE001
            print(f"⚠ 实时验证异常: {e!r}")

    # ---- 导入 ----
    if a.do_import:
        os.makedirs(DEST, exist_ok=True)
        written = []
        for p in ok:
            base = os.path.splitext(os.path.basename(p))[0]
            name = "tm_" + "".join(c if (c.isalnum() or c in "-_") else "_"
                                   for c in base) + ".png"
            dst = os.path.join(DEST, name)
            bgr, note = to_bgr_alpha_composited(imread_u(p, cv2.IMREAD_UNCHANGED))
            if bgr is None:
                continue
            if min(bgr.shape[:2]) < a.min_side:
                print(f"    ✗ {base} — 裁后太小")
                continue
            imwrite_u(dst, bgr)
            written.append(dst.replace("\\", "/"))
            print(f"    + {name:<36}{bgr.shape[1]}x{bgr.shape[0]}")
        print(f"\n=== 已导入 {len(written)} 个到 {DEST}/ ===")

        if written:
            try:
                import yaml
                import io
                cfg_p = os.path.join("config", "farm.yaml")
                with io.open(cfg_p, encoding="utf-8") as f:
                    doc = yaml.safe_load(f) or {}
                lie = doc.setdefault("lie", {})
                lie["trigger_templates"] = written
                lie.setdefault("trigger_hits", 2)
                lie.setdefault("trigger_threshold", 0.82)
                lie.setdefault("trigger_roi", [0, 0, 0, 0])
                with io.open(cfg_p, "w", encoding="utf-8", newline="\n") as f:
                    yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
                print(f"=== 已写入 config/farm.yaml（{len(written)} 项）===")
            except Exception as e:                 # noqa: BLE001
                print(f"⚠ 写配置失败: {e!r}")
        else:
            print("（没有可导入的模板，farm.yaml 未改动）")
    return 0


if __name__ == "__main__":
    sys.exit(main())