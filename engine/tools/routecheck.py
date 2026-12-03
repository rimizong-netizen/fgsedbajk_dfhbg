# -*- coding: utf-8 -*-
"""路线实机前置检查 (零注入): 采集 -> 锚点 -> 地图门禁 -> 黄点 -> 底图对齐 -> 平台吸附 -> 寻路

用法: python tools/routecheck.py [帧数=15]

前置: 关掉 kingsman UI (释放采集卡); A 端游戏在 route.file 对应地图、窗口在位。
输出: 每项 [ OK ]/[FAIL] + 具体数值 — 一次看清实机还差什么
(底图/站桩/尺寸互斥/HSV/平台/连通), 不碰 kmbox 不发键。
"""
import os
import sys
import time

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.capture import CaptureThread                  # noqa: E402
from farm.decision import Decision                      # noqa: E402
from route import RouteMap                             # noqa: E402
from route.pathfind import find_route                  # noqa: E402
from vision.anchor import WindowAnchor                 # noqa: E402
from vision.extractor import Extractor                 # noqa: E402
from vision.minimap import MapGate                     # noqa: E402
from vision.marker import PlayerPoint, align_base
from core.imgio import imread_u  # noqa: E402  # noqa: E402

FAILS = []


def ck(ok: bool, msg: str) -> None:
    print(("[ OK ] " if ok else "[FAIL] ") + msg)
    if not ok:
        FAILS.append(msg)


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 15
    with open("config/farm.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    rt = cfg.get("route") or {}

    # ---------- 1. 文件层 (不需采集) ----------
    ck(bool(rt.get("enabled")), f"farm.yaml route.enabled={rt.get('enabled')} "
       f"(false=导航不装配; 测试时须 true)")
    rfile = rt.get("file") or ""
    rm, base = None, None
    if not rfile:
        ck(False, "route.file 为空")
    else:
        p = os.path.join("routes", f"{rfile}.json")
        if not os.path.exists(p):
            ck(False, f"路线文件缺失: {p}")
        else:
            rm = RouteMap.load(p)
            print(f"[info] 路线 {rfile}: {rm.counts_text()}  "
                  f"coord_size={rm.coord_size}  base={rm.base_image}")
            ck(bool(rm.stations or rm.platforms), f"站桩点 {len(rm.stations)} 个 (>=1 才导航 "
               f"— 路线页左侧「站桩」工具在平台上点 1~2 个)")
            if rm.base_image:
                base = imread_u(os.path.join("routes", rm.base_image))
                ck(base is not None, f"底图 {rm.base_image} 可读")
            else:
                ck(False, "底图缺失 — 路线页「手动框选截取」框住小地图可视区")
            if base is not None and rm.coord_size:
                bh, bw = base.shape[:2]
                cw, chh = rm.coord_size
                ck((bw, bh) == (cw, chh),
                   f"底图尺寸 {bw}x{bh} == 坐标空间 {cw}x{chh} "
                   f"(不等=绘制/吸附按比例错位, 对齐只做平移不缩放)")

    # ---------- 2. 现场层 (采集, 零注入) ----------
    cap = CaptureThread()
    if not cap.start():
        print("[FAIL] 采集卡打开/暖机失败 — 信号断 or UI 预览占着设备 (先关 UI)")
        sys.exit(2)
    try:
        time.sleep(0.5)
        dec = Decision(WindowAnchor(), Extractor(), cfg)
        frame, seq, _ = cap.latest()
        st = None
        for _ in range(10):
            frame, seq, _ = cap.latest()
            if frame is not None:
                st = dec.update(frame)
            time.sleep(0.06)
        ck(st is not None and st.get("state") == "OPEN",
           f"门禁 state={st and st.get('state')} conf={st and st.get('conf')} "
           f"fps={cap.fps_ema:.1f} (非 OPEN=A 端窗口不可见/错位)")
        if frame is None:
            print("[FAIL] 0.5s 内无帧, 中止")
            sys.exit(2)

        gate = MapGate(cfg.get("minimap") or {})
        if gate.exists:
            sc = gate.score(frame, dec)
            if sc >= gate.thr:
                ck(True, f"地图门禁 score={sc:.3f} thr={gate.thr}")
            elif getattr(gate, "enforce", False):
                ck(False, f"地图门禁 score={sc:.3f} < {gate.thr} (enforce) "
                   f"— 不在模板那张图/窗口错位")
            else:
                print(f"[WARN] 地图门禁 score={sc:.3f} < {gate.thr} "
                      f"(非强制, 仅告警) — 可能不在模板那张图")
        else:
            print(f"[info] 无地图门禁模板 ({gate.path}), 跳过")

        # ---- 黄点 (两帧确认) ----
        rp = cfg.get("route_point") or {}
        pp = PlayerPoint(rp, coord_size=(rm.coord_size if rm else None))
        dot, crop = None, None
        misses = 0
        for _ in range(n):
            frame, _, _ = cap.latest()
            if frame is None:
                time.sleep(0.1)
                continue
            dec.update(frame)
            h = pp.locate(frame, dec) if dec.box is not None else None
            if h is None:
                misses += 1
            pos, ok2 = pp.feed(h)
            if ok2 and pos:
                dot, crop = pos, h.get("crop")
                break
            time.sleep(0.1)
        if dot is None:
            # 单帧诊断: 有候选但不确认 / 一个都没有
            frame, _, _ = cap.latest()
            h = pp.locate(frame, dec) if (frame is not None and dec.box is not None) else None
            if h is None:
                ck(False, f"黄点未检出 ({n} 帧全空, miss={misses}) — "
                   f"查 minimap ROI 是否盖住小地图 / HSV{rp.get('hsv_lo')}-"
                   f"{rp.get('hsv_hi')} 面积{rp.get('min_area')}-{rp.get('max_area')}")
            else:
                ck(False, f"黄点有候选 (x={h['x']},y={h['y']}) 但两帧确认不过 "
                   f"— 点闪烁/漂移 >tol={rp.get('tol_px')}px")
        else:
            ck(True, f"黄点两帧确认 dot={dot} (裁剪内, crop="
               f"{crop.shape[1]}x{crop.shape[0]}, miss={misses})")

            # ---- 对齐底图 ----
            if base is not None:
                dx, dy, asc = align_base(crop, base)
                ck(asc >= 0.6, f"底图对齐 asc={asc:.3f} (dx={dx},dy={dy}) "
                   f"— <0.6: 尺寸互斥 crop{crop.shape[1]}x{crop.shape[0]} vs "
                   f"base{base.shape[1]}x{base.shape[0]} (改 ROI 放大 or 重截底图)")
                if asc >= 0.6 and rm is not None:
                    rx, ry = dot[0] - dx, dot[1] - dy
                    rx, ry = rm.to_route(rx, ry)
                    plat = rm.snap_point(rx, ry)
                    ck(plat is not None, f"吸附平台 rx={rx:.0f},ry={ry:.0f} -> "
                       f"{'p' + str(plat.id) if plat else '无 (点不在任何平台上, '
                                                  '站错位置或坐标空间对不上)'}")
                    if plat is not None and rm.stations:
                        reach = 0
                        for s in rm.stations:
                            try:
                                find_route(rm, plat.id, int(rx), s.platform, s.x)
                                reach += 1
                            except Exception as e:
                                print(f"[info] 站桩#{s.id} 不可达: {e}")
                        ck(reach > 0, f"寻路: {reach}/{len(rm.stations)} 站桩可达 "
                           f"自 p{plat.id}@({rx:.0f},{ry:.0f})")
            elif not rm or not rm.base_image:
                print("[info] 无底图, 跳过对齐/吸附/寻路")

        if FAILS:
            print(f"ROUTE NOT READY: {len(FAILS)} 项待修 (见 [FAIL])")
            sys.exit(1)
        print("ROUTE READY — 可开 route.enabled 实跑")
    finally:
        cap.stop()


if __name__ == "__main__":
    main()
