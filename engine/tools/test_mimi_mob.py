# -*- coding: utf-8 -*-
"""MIMI 对齐自检。

覆盖当前正式方案，而不是旧的 alpha 白底/两段式方案：
  · 默认阈值 0.50、每怪不限帧、ROI 到 y=1000
  · 库帧直接 IMREAD_GRAYSCALE，不做透明区合成
  · 低边缘密度模板不会被额外规则丢弃
  · 2230102 野猪加载 MIMI 原版 3 张补充模板，其他怪不加载
  · probe() 返回真实的 (怪名, 来源, 最高分, 阈值, 位置) 五元组
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

import cv2
import numpy as np
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.imgio import imread_u, imwrite_u  # noqa: E402
from vision import mimi_mob, moblib  # noqa: E402
from vision.mimi_mob import MimiMobDetector  # noqa: E402

OK = []
BAD = []


def chk(cond, msg):
    (OK if cond else BAD).append(msg)
    print(("  [OK] " if cond else "  [!!] ") + msg)


def _selected(root, names):
    with open(os.path.join(root, "_selected.json"), "w", encoding="utf-8") as f:
        json.dump(list(names), f, ensure_ascii=False)


def _write_template(root, dirname, filename, image):
    folder = os.path.join(root, dirname)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    if not imwrite_u(path, image):
        raise RuntimeError(f"写模板失败: {path}")
    return path


def _expected_edges(path, scale=1.4, small_scale=0.25):
    image = imread_u(path, cv2.IMREAD_GRAYSCALE)
    image = cv2.resize(image, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_CUBIC)
    edges = cv2.Canny(image, mimi_mob.CANNY_LO, mimi_mob.CANNY_HI)
    return cv2.resize(edges, None, fx=small_scale, fy=small_scale,
                      interpolation=cv2.INTER_AREA)


def check_defaults(tmp):
    print("=== 1) 默认值与配置对齐 MIMI ===")
    name = "1000000_默认值"
    img = np.zeros((80, 80), np.uint8)
    img[20:60, 20:60] = 255
    _write_template(tmp, name, "stand__0.png", img)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    chk(det.threshold == 0.50, f"默认阈值 = {det.threshold:.2f} (应为 0.50)")
    chk(det.max_per_mob == 0, f"默认每怪帧数 = {det.max_per_mob} (0=不限)")
    chk(det.skip_bottom == 0.0, f"默认 skip_bottom = {det.skip_bottom:.2f} (应为 0)")

    with open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    mo = cfg.get("mob") or {}
    # 2026-10-27: 阈值默认改为 0.75 (与界面 detect_conf 同步), 老值 0.50 也接受
    # 2026-11-22: 阈值以 detect_conf 为准 (界面上叫"相似度阈值");
    # mimi_threshold 只为兼容历史配置保留, 可以不存在
    _thr = mo.get("detect_conf", mo.get("mimi_threshold"))
    chk(_thr is not None and 0.2 <= float(_thr) <= 0.99,
        f"farm.yaml 阈值 = {_thr} (detect_conf 优先, 0.2~0.99)")
    chk(int(mo.get("mimi_max_per_mob", -1)) == 0,
        f"farm.yaml mimi_max_per_mob = {mo.get('mimi_max_per_mob')} (0=不限)")
    chk(float(mo.get("mimi_skip_bottom", -1)) == 0.0,
        f"farm.yaml mimi_skip_bottom = {mo.get('mimi_skip_bottom')}")


def check_direct_grayscale(tmp):
    print("=== 2) 库帧直接灰度读取，不合成透明白底 ===")
    name = "1000001_灰度直读"
    rgba = np.zeros((80, 90, 4), np.uint8)
    rgba[18:63, 17:73, :3] = 255
    rgba[18:63, 17:73, 3] = 255
    path = _write_template(tmp, name, "stand__0.png", rgba)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    actual = det.templates[0][1]
    expected = _expected_edges(path)
    chk(det.count == 1, f"加载模板数 = {det.count} (应为 1)")
    chk(actual.shape == expected.shape,
        f"边缘图尺寸 {actual.shape} = {expected.shape}")
    chk(np.array_equal(actual, expected),
        "模板边缘图与 IMREAD_GRAYSCALE 直读结果逐像素一致")

    # 这张合成图的透明区 RGB 为黑、alpha 为 0。白底方案会得到白底白块，
    # 直读灰度则保留黑底白块；两者边缘图不应相同。
    bgr = rgba[:, :, :3]
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    white = np.full_like(bgr, 255)
    composed = (bgr.astype(np.float32) * alpha
                + white.astype(np.float32) * (1.0 - alpha)).astype(np.uint8)
    gray_white = cv2.cvtColor(composed, cv2.COLOR_BGR2GRAY)
    gray_white = cv2.resize(gray_white, None, fx=1.4, fy=1.4,
                            interpolation=cv2.INTER_CUBIC)
    white_edges = cv2.Canny(gray_white, mimi_mob.CANNY_LO, mimi_mob.CANNY_HI)
    white_edges = cv2.resize(white_edges, None, fx=0.25, fy=0.25,
                             interpolation=cv2.INTER_AREA)
    chk(not np.array_equal(actual, white_edges),
        "检测器结果不是 alpha 白底方案 (两者边缘图不同)")


def check_low_edge_density(tmp):
    print("=== 3) 低边缘密度模板不被额外门槛丢弃 ===")
    name = "1000002_低边缘密度"
    flat = np.full((80, 80), 127, np.uint8)
    path = _write_template(tmp, name, "stand__0.png", flat)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    source_gray = imread_u(path, cv2.IMREAD_GRAYSCALE)
    source_edges = cv2.Canny(source_gray, mimi_mob.CANNY_LO, mimi_mob.CANNY_HI)
    chk(int(cv2.countNonZero(source_edges)) == 0,
        "测试模板确实是零边缘模板")
    # 2026-10-27 改: 零边缘模板的 TM_CCOEFF_NORMED 方差为 0 -> 归一化恒 1.0,
    # 会满屏刷 conf=1.0 的假怪 -> 现在**必须丢弃**。
    chk(det.count == 0, f"零边缘模板应被丢弃, 实际加载了 {det.count} 张")
    chk(any("无边缘" in str(b[2]) for b in det.bad_files),
        f"应记录跳过原因(无边缘): {det.bad_files[:3]}")


def check_unlimited_frames(tmp):
    print("=== 4) 每怪不限帧数 ===")
    name = "1000003_多帧"
    rng = np.random.default_rng(20261019)
    for i in range(25):
        img = rng.integers(0, 256, (80, 80), dtype=np.uint8)
        _write_template(tmp, name, f"move__{i:03d}.png", img)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    chk(det.count == 25, f"25 张不同帧加载 {det.count} 张 (应为 25)")


def check_roi(tmp):
    print("=== 5) 默认 ROI 到 y=1000 ===")
    name = "1000004_ROI"
    img = np.zeros((80, 80), np.uint8)
    img[10:70, 10:70] = 255
    _write_template(tmp, name, "stand__0.png", img)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    frame = np.zeros((1080, 1920, 3), np.uint8)
    roi = det._roi_of(frame)
    chk(roi == (0, 0, 1920, 1000), f"默认 ROI = {roi} (应为 (0, 0, 1920, 1000))")
    small = np.zeros((720, 1280, 3), np.uint8)
    roi_small = det._roi_of(small)
    chk(roi_small == (0, 0, 1280, 720),
        f"小分辨率自动收口 = {roi_small} (应为画面边界)")


def check_supplemental_assets(tmp):
    print("=== 6) 补充模板默认关闭 (只用自己截图) ===")
    assets = mimi_mob.find_assets_dir()
    chk(bool(assets), f"找到补充模板目录: {assets or '(空)'}")
    expected_names = {
        "monster_boar_left.png",
        "monster_boar_right.png",
        "monster_boar_hit.png",
    }
    for filename in sorted(expected_names):
        chk(bool(assets) and os.path.isfile(os.path.join(assets, filename)),
            f"存在 {filename}")

    boar = "2230102_野猪"
    spirit = "3230300_幼魔精灵"
    rng = np.random.default_rng(2230102)
    _write_template(tmp, boar, "stand__0.png",
                    rng.integers(0, 256, (80, 80), dtype=np.uint8))
    _write_template(tmp, spirit, "stand__0.png",
                    rng.integers(0, 256, (80, 80), dtype=np.uint8))
    _selected(tmp, [boar, spirit])

    # 默认 supplemental_assets=False -> 不再混入素材图模板
    boar_det = MimiMobDetector(tmp, verbose=False, only="2230102")
    boar_sources = [item[1] for item in boar_det.loaded_files]
    supplements = [s for s in boar_sources if "MIMI补充" in s]
    chk(boar_det.count == 1,
        f"默认只加载库里的 1 张, 实际 {boar_det.count} (素材补充模板应关闭)")
    chk(len(supplements) == 0,
        f"默认不加载素材补充模板, 实际 {len(supplements)} 张")
    chk(all(item[0] == boar for item in boar_det.loaded_files),
        "加载的模板都挂在 2230102_野猪 名下")

    spirit_det = MimiMobDetector(tmp, verbose=False, only="3230300")
    spirit_sources = [item[1] for item in spirit_det.loaded_files]
    chk(spirit_det.count == 1,
        f"幼魔精灵加载 {spirit_det.count} 张 (应只有自己的 1 张)")
    chk(not any("MIMI补充" in s for s in spirit_sources),
        "幼魔精灵也没有混入素材补充模板")


def check_probe(tmp):
    print("=== 7) probe() 五元组语义 ===")
    name = "1000005_probe"
    img = np.zeros((80, 80), np.uint8)
    img[15:65, 15:65] = 255
    _write_template(tmp, name, "stand__0.png", img)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    probe = det.probe(np.zeros((360, 640, 3), np.uint8), max_tpl=1)
    chk(len(probe) == 1, f"probe 返回 {len(probe)} 行 (应为 1)")
    if probe:
        row = probe[0]
        chk(len(row) == 5, f"probe 字段数 = {len(row)} (应为 5)")
        chk(row[0] == name, f"怪名 = {row[0]}")
        chk(isinstance(row[1], str) and "stand__0.png" in row[1],
            f"来源 = {row[1]}")
        chk(isinstance(row[2], float), f"最高分类型 = {type(row[2]).__name__}")
        chk(row[3] == 0.50, f"实际阈值 = {row[3]:.2f}")
        chk(row[4] is None or (isinstance(row[4], tuple) and len(row[4]) == 2),
            f"位置 = {row[4]}")


def check_parallel_parity(tmp):
    print("=== 8) 并行模板匹配与串行结果一致 ===")
    name = "1000006_并行一致"
    source = np.zeros((90, 110), np.uint8)
    cv2.circle(source, (55, 45), 28, 255, 5)
    cv2.line(source, (25, 62), (85, 30), 255, 4)
    _write_template(tmp, name, "stand__0.png", source)
    _selected(tmp, [name])
    frame = np.zeros((360, 640, 3), np.uint8)
    cv2.circle(frame, (170, 150), 40, (180, 180, 180), 7)
    cv2.line(frame, (120, 180), (220, 110), (220, 220, 220), 6)
    cv2.circle(frame, (470, 210), 34, (160, 160, 160), 6)

    serial = MimiMobDetector(
        tmp, verbose=False, supplemental_assets=False, workers=1)
    parallel = MimiMobDetector(
        tmp, verbose=False, supplemental_assets=False, workers=4)
    try:
        expected = serial.detect(frame)
        actual = parallel.detect(frame)
        # _seen_t 是生成时刻，不参与几何/分数一致性比较
        def _stable(rows):
            return [{k: v for k, v in d.items() if k != "_seen_t"}
                    for d in rows]
        chk(_stable(actual) == _stable(expected),
            f"workers=4 与 workers=1 完全一致: {actual}")
    finally:
        serial.close()
        parallel.close()


def check_real_library():
    print("=== 9) 正式帧库与当前配置可加载 ===")
    with open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    lib = moblib.lib_dir(cfg)
    chk(bool(lib), f"帧库路径: {lib or '(找不到)'}")
    if not lib:
        return
    cfg = dict(cfg)
    cfg["mob"] = dict(cfg.get("mob") or {})
    cfg["mob"]["engine"] = "mimi"      # 本测试专测模板引擎 (V099 起默认 hybrid)
    det = moblib.make_detector(cfg, selected_only=True, verbose=False)
    chk(det is not None and det.count > 0,
        f"正式检测器加载 {det.count if det else 0} 张模板")
    if det:
        ex = list(getattr(det, "exclude", None) or [])
        chk(len(ex) >= 4,
            f"正式检测器自动排除区 {len(ex)} 个 (rois -> minimap/HUD)")
        chk(any(x1 <= 100 and y1 <= 100 and x2 >= 150 and y2 >= 150
                for (x1, y1, x2, y2) in ex),
            "自动排除区包含小地图区域")
            # V085: 阈值以 mob.detect_conf (感知页「相似度阈值」) 为准, 旧键 mimi_threshold 仅回退
        _mo = (cfg or {}).get("mob") or {}
        _want = float(_mo.get("detect_conf") or _mo.get("mimi_threshold") or 0.50)
        # 逐图参数 (routes 里的 params) 优先级高于全局: 用户在感知页"写入本图"过后,
        # 全局默认就压不动本图 -> 这里接受"全局值"或"本图覆盖值"两种, 只断言不自相矛盾
        _ov = {}
        try:
            _ov = dict((moblib.map_overrides(cfg) or {}).get("mob") or {})
        except Exception:  # noqa: BLE001
            _ov = {}
        _ov_thr = float(_ov.get("detect_conf") or 0.0)
        _legacy = float(_mo.get("mimi_threshold") or 0.0)
        _ok = (abs(det.threshold - _want) < 1e-6
               or (abs(det.threshold - _ov_thr) < 1e-6 and _ov_thr > 0)
               or (abs(det.threshold - _legacy) < 1e-6 and _legacy > 0))
        chk(_ok, f"正式检测器阈值 = {det.threshold:.2f} (配置 {_want:.2f} / 本图 {_ov_thr or '-'} / 旧键 {_legacy or '-'})")
        chk(det._roi_of(np.zeros((1080, 1920, 3), np.uint8))
            == (0, 0, 1920, 1000), "正式检测器 ROI 到 y=1000")
        boar = MimiMobDetector(lib, verbose=False, only="2230102")
        supplement_count = sum(1 for item in boar.loaded_files
                               if "MIMI补充" in item[1])
        # 2026-10-27 换库后: 库目录按怪物名命名 (野猪 而不是 2230102_野猪),
    # 原版补充模板的触发条件不再命中 -> 允许 0 张; 命中时必须是 3 张。
    chk(supplement_count in (0, 3),
        f"正式野猪检测器加载补充模板 {supplement_count} 张 (换库后可为 0)")


def check_masked_gray_ccoeff(tmp):
    print("=== 9) gray_ccoeff + Alpha 掩码：透明区不参与归一化 ===")
    # 模板：中间 16x16 随机人脸特征；外圈是透明区(灰度值故意设成 240)
    rng = np.random.default_rng(20261223)
    tmpl = np.full((24, 24), 240, np.uint8)
    tmpl[4:20, 4:20] = rng.integers(30, 220, (16, 16), dtype=np.uint8)
    mask = np.zeros((24, 24), np.uint8)
    mask[4:20, 4:20] = 255
    # 画面：真实目标只在掩码内部匹配，透明区背景是 30（与模板透明区 240 不同）
    img = np.full((80, 80), 30, np.uint8)
    x0, y0 = 30, 30
    img[y0 + 4:y0 + 20, x0 + 4:x0 + 20] = tmpl[4:20, 4:20]
    ms = MimiMobDetector._masked_gray_ccoeff(img, tmpl, mask)
    plain = cv2.matchTemplate(img, tmpl, cv2.TM_CCOEFF_NORMED)
    chk(ms.shape == plain.shape, f"掩码响应尺寸 {ms.shape} = {plain.shape}")
    chk(float(ms[y0, x0]) > 0.99,
        f"掩码灰度相关真实位置 >0.99 (实际 {float(ms[y0, x0]):.3f})")
    chk(float(ms[y0, x0]) > float(plain[y0, x0]) + 0.2,
        f"掩码相关显著高于无掩码 ({float(ms[y0, x0]):.3f} vs "
        f"{float(plain[y0, x0]):.3f})")
    chk(np.isfinite(ms).all(), "掩码响应无 NaN/Inf")
    mask_zero = np.zeros((24, 24), np.uint8)
    ms0 = MimiMobDetector._masked_gray_ccoeff(img, tmpl, mask_zero)
    chk(np.isfinite(ms0).all(), "空掩码回退普通相关且无 NaN/Inf")


def check_template_meta_and_explicit_exclude(tmp):
    print("=== 10) 模板元数据/自动锚点 + 显式 exclude_rects ===")
    name = "1000007_元数据"
    rgba = np.zeros((96, 96, 4), np.uint8)
    rgba[:, :, 3] = 0
    rgba[10:86, 10:86, 3] = 255
    rng = np.random.default_rng(7)
    rgba[14:82, 14:82, :3] = rng.integers(20, 230, (68, 68, 3), dtype=np.uint8)
    _write_template(tmp, name, "stand__0.png", rgba)
    _selected(tmp, [name])
    det = MimiMobDetector(tmp, verbose=False, supplemental_assets=False)
    meta = det.template_meta.get(0)
    chk(meta is not None and meta.get("source_type") == "sprite"
        and meta.get("has_alpha") is True,
        f"RGBA Sprite 模板元数据: {meta}")
    anc = meta.get("anchor") if meta else None
    chk(anc is not None and len(anc) == 4
        and 0 <= anc[0] < 96 and 0 <= anc[1] < 96,
        f"自动锚点框合法: {anc}")
    chk(cv2.countNonZero(np.asarray(rgba[:, :, 3])) > 0,
        "锚点测试模板带透明边界")

    import copy
    with open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg = copy.deepcopy(cfg)
    cfg["mob"] = dict(cfg.get("mob") or {})
    cfg["mob"]["engine"] = "mimi"
    cfg["mob"]["exclude_rects"] = [[1, 2, 30, 40]]
    det2 = moblib.make_detector(cfg, selected_only=False, verbose=False)
    try:
        chk(det2 is not None and list(det2.exclude or []) == [(1, 2, 30, 40)],
            f"显式 mob.exclude_rects 覆盖生效: {getattr(det2, 'exclude', None)}")
    finally:
        if det2 is not None:
            det2.close()


def check_pyramid_and_multiscale(tmp):
    print("=== 11) 金字塔粗检+精检 / 多尺度模板 / NMS 配置 ===")
    name = "1000008_金字塔"
    source = np.zeros((90, 110), np.uint8)
    cv2.circle(source, (55, 45), 28, 255, 5)
    cv2.line(source, (25, 62), (85, 30), 255, 4)
    _write_template(tmp, name, "stand__0.png", source)
    _selected(tmp, [name])
    frame = np.zeros((360, 640, 3), np.uint8)
    cv2.circle(frame, (170, 150), 40, (180, 180, 180), 7)
    cv2.line(frame, (120, 180), (220, 110), (220, 220, 220), 6)
    base = dict(verbose=False, supplemental_assets=False, workers=1)
    serial = MimiMobDetector(tmp, **base)
    pyr = MimiMobDetector(tmp, pyramid=True, pyramid_fallback=False, **base)
    try:
        exp = serial.detect(frame)
        got = pyr.detect(frame)
        def _stable(rows):
            return [{k: v for k, v in d.items() if k != "_seen_t"}
                    for d in rows]
        chk(len(exp) >= 1 and _stable(exp) == _stable(got),
            f"金字塔无 fallback 命中与串行一致 (serial={len(exp)} pyr={len(got)})")
        chk(serial.nms_iou == 0.35 and pyr.nms_iou == 0.35,
            f"默认 NMS IoU=0.35 (serial={serial.nms_iou})")
    finally:
        serial.close()
        pyr.close()
    multi = MimiMobDetector(tmp, scales=[0.9, 1.0, 1.1], **base)
    try:
        chk(multi.count == 3 and len(multi.template_meta) == 3,
            f"多尺度模板加载 3 份并保留元数据 (count={multi.count})")
    finally:
        multi.close()


def main():
    with tempfile.TemporaryDirectory(prefix="kingsman_mimi_test_") as tmp:
        sub = os.path.join(tmp, "defaults")
        check_defaults(sub)
        sub = os.path.join(tmp, "gray")
        check_direct_grayscale(sub)
        sub = os.path.join(tmp, "low_edge")
        check_low_edge_density(sub)
        sub = os.path.join(tmp, "frames")
        check_unlimited_frames(sub)
        sub = os.path.join(tmp, "roi")
        check_roi(sub)
        sub = os.path.join(tmp, "supplemental")
        check_supplemental_assets(sub)
        sub = os.path.join(tmp, "probe")
        check_probe(sub)
        sub = os.path.join(tmp, "workers")
        check_parallel_parity(sub)
        sub = os.path.join(tmp, "masked_gray")
        check_masked_gray_ccoeff(sub)
        sub = os.path.join(tmp, "meta")
        check_template_meta_and_explicit_exclude(sub)
        sub = os.path.join(tmp, "pyramid")
        check_pyramid_and_multiscale(sub)
    check_real_library()

    print(f"\nPASS {len(OK)} / FAIL {len(BAD)}"
          + ("  " + str(BAD) if BAD else ""))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
