# -*- coding: utf-8 -*-
"""模板库体检 (自测系统的一部分; 上架前可整目录删除)

回答一个问题: **我这个模板库, 到底能不能用来识别?**

用法:
    python tools/mob_tpl_inspect.py                # 巡检当前库 (farm.yaml 的 mob.lib_dir)
    python tools/mob_tpl_inspect.py --lib <目录>
    python tools/mob_tpl_inspect.py --frame frames/test_last.png --mob 野猪

每张模板会报:
    原始尺寸 / 背景类型(透明/纯色/实景) / 实际用的缩放 / 最终边缘图尺寸
    / 期望尺寸(按画面里怪的大小) / 尺寸偏差
    / 在本帧里贡献多少个候选峰、最高分  <- 判断"它到底在匹配什么"
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

from vision.mimi_mob import SHOT_RE  # noqa: E402


def bg_kind(bgr):
    """判断模板背景是 透明 / 纯色 / 实景"""
    if bgr.ndim == 3 and bgr.shape[2] == 4:
        a = bgr[:, :, 3]
        if (a < 16).mean() > 0.15:
            return f"透明底({(a < 16).mean():.0%} 全透明)"
    g = bgr[:, :, :3]
    b = np.concatenate([g[0, :], g[-1, :], g[:, 0], g[:, -1]], axis=0)
    uniq, cnt = np.unique(b.reshape(-1, 3), axis=0, return_counts=True)
    top = cnt.max() / max(1, len(b))
    col = int(uniq[np.argmax(cnt)].mean())
    if top > 0.5:
        return f"纯色底({col},{col},{col}, 边占比 {top:.0%})"
    return f"实景底(边最频 {top:.0%})"


def read_any(path):
    raw = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if raw is None:
        return None, None
    color = raw
    if raw.ndim == 3 and raw.shape[2] == 4:
        color = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
    elif raw.ndim == 2:
        color = cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
    return raw, color


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib", default=None)
    ap.add_argument("--frame", default="frames/test_last.png")
    ap.add_argument("--mob", default=None, help="只看这一只 (目录名/编号)")
    ap.add_argument("--expect", type=int, default=80,
                    help="画面里这类怪的典型宽度(px), 默认 80")
    a = ap.parse_args()

    cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
    mo = dict(cfg.get("mob") or {})
    if a.lib:
        mo["lib_dir"] = a.lib
        mo["library"] = False
    cfg["mob"] = mo
    cfg["route"] = dict(cfg.get("route") or {})
    cfg["route"]["file"] = ""

    from vision import moblib
    lib = moblib.lib_dir(cfg)
    print(f"库 = {lib or '(找不到)'}")
    if not lib:
        return
    scale = float(mo.get("mimi_scale", 0.25) or 0.25)
    lib_scale = float(mo.get("mimi_lib_scale", 1.4) or 1.4)
    shot_scale = float(mo.get("mimi_shot_scale", 1.0) or 1.0)
    expect_edge = a.expect * scale          # 期望: 模板在搜索空间里的宽度
    print(f"帧缩放 {scale}  库帧x{lib_scale}  截屏x{shot_scale}  "
          f"期望模板宽度 ≈ {expect_edge:.0f}px (画面里怪宽 {a.expect}px)")

    # ---- 帧与搜索图 (算每张模板的真实命中贡献) ----
    small = None
    det = None
    if os.path.isfile(a.frame):
        frame = cv2.imdecode(np.fromfile(a.frame, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
        c = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cfg.items()}
        c["mob"] = dict(mo, engine="mimi", detect_conf=0.55, confirm_frames=0,
                        edge_min=0.0, color_dist=0.0, mimi_scan_split=1)
        det = moblib.make_detector(c, selected_only=False, verbose=False)
        if det is not None and det.templates:
            ox, oy, rx2, ry2 = det._roi_of(frame)
            small = det._edges_of(frame[oy:ry2, ox:rx2])
            print(f"搜索图 {small.shape[1]}x{small.shape[0]}  "
                  f"(模板 {len(det.templates)} 条)")

    print(f"\n{'来源':26} {'原始':>10} {'背景':24} {'缩放':>5} {'边缘':>8} "
          f"{'偏差':>6} {'峰':>4} {'最高':>5}")
    dirs = [d for d in sorted(os.listdir(lib))
            if os.path.isdir(os.path.join(lib, d)) and not d.startswith("_")]
    if a.mob:
        dirs = [d for d in dirs if a.mob in d or a.mob == d]
    bad = 0
    for d in dirs:
        base = os.path.join(lib, d)
        files = [f for f in sorted(os.listdir(base))
                 if f.lower().endswith((".png", ".bmp"))]
        for f in files:
            p = os.path.join(base, f)
            raw, color = read_any(p)
            if raw is None:
                print(f"  {d}/{f:20} 读不出")
                continue
            h, w = color.shape[:2]
            shot = bool(SHOT_RE.match(f))
            k = shot_scale if shot else lib_scale
            ew = max(1, int(round(w * k * scale)))
            dev = ew / expect_edge if expect_edge else 0
            tag = "截屏" if shot else "库帧"
            n_peak, top = "-", "-"
            if small is not None and det is not None:
                key = None
                for kk, name, tpls, thr, mean in det._prepared_templates:
                    if os.path.basename(name or "") == os.path.basename(d) or True:
                        pass
                # 直接自己算这一张的峰, 不依赖 det 内部顺序
                g = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
                if abs(k - 1.0) > 1e-6:
                    g = cv2.resize(g, None, fx=k, fy=k,
                                   interpolation=cv2.INTER_CUBIC if k > 1
                                   else cv2.INTER_AREA)
                e = cv2.Canny(g, int(mo.get("mimi_canny_lo", 60) or 60),
                              int(mo.get("mimi_canny_hi", 140) or 140))
                if abs(scale - 1.0) > 1e-6:
                    e = cv2.resize(e, None, fx=scale, fy=scale,
                                   interpolation=cv2.INTER_AREA)
                if e.shape[0] <= small.shape[0] and e.shape[1] <= small.shape[1]:
                    r = cv2.matchTemplate(small, e, cv2.TM_CCOEFF_NORMED)
                    pk = []
                    rr = r.copy()
                    for _ in range(8):
                        _mn, sc, _ml, loc = cv2.minMaxLoc(rr)
                        if sc < 0.55:
                            break
                        pk.append(sc)
                        rr[max(0, loc[1] - 3):loc[1] + 4,
                           max(0, loc[0] - 3):loc[0] + 4] = -1
                    n_peak = len(pk)
                    top = f"{max(pk):.2f}" if pk else "0.00"
                    if not pk:
                        bad += 1
                else:
                    n_peak, top = 0, "0.00"
            flag = ""
            if abs(dev - 1) > 0.35:
                flag = "  <-- 尺寸偏差大"
            print(f"  {d + '/' + f:26} {w:4d}x{h:<5d} {bg_kind(raw):24} "
                  f"{k:5.2f} {ew:3d}x{max(1, int(round(h * k * scale))):<4d} "
                  f"{dev:6.2f} {str(n_peak):>4} {str(top):>5}{flag}")
    if bad:
        print(f"\n⚠ {bad} 张模板在本帧 0 命中 (可能尺寸/背景不匹配, 或本帧没这只怪)")


if __name__ == "__main__":
    main()