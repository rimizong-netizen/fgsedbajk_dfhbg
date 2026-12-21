# -*- coding: utf-8 -*-
"""M6b 角色定位离线自测: 名字匹配 / 转身参考回退 / 模板守卫 / 框选换算 / 解析

不碰采集卡与 kmbox。用法: python tools/test_player_locate.py

1. locate: 合成帧植入高对比"名字块" -> 命中且位置/分数准; 噪声坏帧 -> None
2. 参考点: FarmLoop._track_name/_ref_pt — 命中 -> 角色点=名牌底部中心+offset;
   连续丢失>=6次 -> 回退画面中心; 再命中 -> 恢复 (fail-safe 双向)
3. 模板守卫: 文件缺失/过小 -> bool()=False, locate=None (上层静默跳过)
4. 框选换算: KingsmanUI._pick_box canvas坐标 -> 帧坐标 (缩放/居中/裁剪/反向拖)
5. 解析: farm.yaml [player] 段取值范围 + 职业键合法性
"""
import os
import sys
import tempfile
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop               # noqa: E402
from farm.runner import load_config   # noqa: E402
from vision.name import NameTagDetector   # noqa: E402


def synth(tmpdir: str):
    """1080p 噪声帧 + 高对比名字块 -> (frame, (nx, ny), path, (tw, th))"""
    rng = np.random.default_rng(5)
    H, W = 1080, 1920
    bg = rng.integers(0, 40, (H, W), dtype=np.uint8)
    frame = np.dstack([bg, bg, bg]).copy()
    tw, th = 104, 18                       # 名字文本尺度 (麦嘟嘟截取框 ~110x25 同量级)
    T = rng.integers(160, 255, (th, tw), dtype=np.uint8)
    T[:, ::3] = 20                         # 竖向笔画感 (文本高频特征)
    nx, ny = 920, 310                      # 头顶上方
    frame[ny:ny + th, nx:nx + tw] = np.dstack([T] * 3)
    path = os.path.join(tmpdir, "name.png")
    cv2.imwrite(path, np.dstack([T] * 3))
    return frame, (nx, ny), path, (tw, th)


def noise_frame(seed: int = 9):
    rng = np.random.default_rng(seed)
    return np.dstack([rng.integers(0, 40, (1080, 1920), dtype=np.uint8)] * 3)


def test_locate(frame, xy, path, dims) -> None:
    nx, ny = xy
    tw, th = dims
    det = NameTagDetector(path, conf=0.75)
    assert bool(det), "[1] 模板应可加载"
    t0 = time.perf_counter()
    hit = det.locate(frame)
    ms = (time.perf_counter() - t0) * 1000.0
    assert hit is not None, "[1] 应命中名字"
    assert abs(hit["x"] - nx) <= 2 and abs(hit["y"] - ny) <= 2, f"[1] 位置偏了: {hit}"
    assert hit["conf"] > 0.95, f"[1] 同帧同框分数应>0.95: {hit}"
    assert det.locate(noise_frame()) is None, "[1] 噪声帧应被阈值拦下"
    # 预算放宽到 250ms: 机器忙时(挂机/预览同跑)全图 TM 会到 100ms+, 卡这个数只是
    # 测出"当时机器忙不忙", 不是测正确性
    assert ms < 250.0, f"[1] 定位耗时 {ms:.0f}ms 超预算"
    print(f"[1] locate PASS  conf={hit['conf']:.3f} @({hit['x']},{hit['y']}) "
          f"noise=None cost={ms:.0f}ms")


def test_ref(frame, xy, path, dims) -> None:
    nx, ny = xy
    tw, th = dims
    cfg = load_config()
    cfg["mob"] = {**cfg.get("mob", {}), "enabled": False}
    cfg["minimap"] = {**cfg.get("minimap", {}), "enabled": False}
    cfg["player"] = {**cfg.get("player", {}),
                     "name_template": os.path.join(tmpdir_x, "missing.png")}
    loop = FarmLoop(None, None, None, cfg)
    assert loop.combat.nt2 is None, "[2] 缺模板应静默跳过"
    cw, ch = loop.combat.ref_pt(frame)
    assert abs(cw - 960) < 1 and abs(ch - 540) < 1, f"[2] 应回退画面中心: {(cw, ch)}"

    offx, offy = 17.0, 45.0
    assert loop.combat.rebuild_nt2({
        "enabled": True, "name_template": path, "conf": 0.75,
        "offset_x": offx, "offset_y": offy, "miss_max": 2,
        "multipart_enabled": True, "multipart_anchor_color_min": 0.0,
    }) is True
    loop.combat.track_name(frame)
    assert loop.combat._player_xy is not None, "[2] 应命中并产生角色参考点"
    exp_x = nx + tw * 0.5 + offx
    exp_y = ny + th + offy
    assert abs(loop.combat._player_xy[1] - exp_y) < 3 and abs(loop.combat._player_xy[0] - exp_x) < 3, \
        f"[2] 角色参考点错: {loop.combat._player_xy} vs ({exp_x}, {exp_y})"
    cw, ch = loop.combat.ref_pt(frame)
    assert abs(ch - exp_y) < 3, f"[2] 转身参考应切到角色Y: {ch}"
    assert loop.combat._name_score is not None and loop.combat._name_box is not None

    for _ in range(loop.combat.miss_max):
        loop.combat.track_name(noise_frame())
    assert loop.combat._player_xy is None and loop.combat._name_score is None, \
        "[2] 连续丢失应清空参考点 (回退中心)"
    cw, ch = loop.combat.ref_pt(frame)
    assert abs(cw - 960) < 1 and abs(ch - 540) < 1, "[2] 丢失后应回退画面中心"

    loop.combat._nt2_full_next = 0.0
    loop.combat.track_name(frame)
    assert loop.combat._player_xy is not None and loop.combat._name_miss == 0, "[2] 再命中应恢复角色参考"
    print(f"[2] ref PASS  角色点=({exp_x:.0f},{exp_y:.0f}) "
          f"(名牌底部中心+({offx:.0f},{offy:.0f})) "
          f"丢失回退/恢复 OK")


def test_guard(tmpdir: str) -> None:
    d = NameTagDetector(os.path.join(tmpdir, "nope.png"))
    assert not d and d.locate(np.zeros((100, 100, 3), np.uint8)) is None, \
        "[3] 缺文件应不可用"
    p2 = os.path.join(tmpdir, "tiny.png")
    cv2.imwrite(p2, np.zeros((4, 4), np.uint8))
    assert not NameTagDetector(p2), "[3] 过小模板 (误截) 应拒载"
    print("[3] guard PASS  缺失/过小模板均拒用")


def test_pick_box() -> None:
    from ui.app import KingsmanUI
    scale, ox, oy = 0.15, 10, 20
    fw, fh = 1920, 1080
    geom = (scale, ox, oy, None)
    box = KingsmanUI._pick_box((100, 50), (250, 90), geom, fw, fh)
    assert box == (int((100 - ox) / scale), int((50 - oy) / scale),
                   int((250 - ox) / scale), int((90 - oy) / scale)), f"[4] {box}"
    assert KingsmanUI._pick_box((250, 90), (100, 50), geom, fw, fh) == box, \
        "[4] 反向拖应同框"
    assert KingsmanUI._pick_box((-50, -50), (5000, 5000), geom, fw, fh) == (0, 0, fw, fh), \
        "[4] 越界应裁剪到帧内"
    print(f"[4] pick_box PASS  canvas(100,50)-(250,90) -> frame{box}")


def test_parse() -> None:
    cfg = load_config()
    pl = cfg.get("player") or {}
    conf = float(pl.get("conf", 0.75))
    offx = float(pl.get("offset_x", 0))
    off = float(pl.get("offset_y", 45))
    job = str(pl.get("job") or "")
    from ui.common import JOB_PRESETS
    assert 0.1 <= conf <= 0.99, f"[5] conf 越界: {conf}"
    assert -500 <= offx <= 500, f"[5] offset_x 越界: {offx}"
    assert -500 <= off <= 500, f"[5] offset_y 越界: {off}"
    assert job == "" or job in JOB_PRESETS, f"[5] 未知职业键: {job}"
    assert os.path.basename(str(pl.get("name_template", ""))) == "name.png"
    print(f"[5] parse PASS  job={job or '-'} conf={conf} "
          f"offset=({offx},{off})")


tmpdir_x = ""


def main() -> None:
    global tmpdir_x
    with tempfile.TemporaryDirectory() as td:
        tmpdir_x = td
        frame, xy, path, dims = synth(td)
        test_locate(frame, xy, path, dims)
        test_ref(frame, xy, path, dims)
        test_guard(td)
    test_pick_box()
    test_parse()
    print("PLAYER LOCATE PASS")


if __name__ == "__main__":
    main()
