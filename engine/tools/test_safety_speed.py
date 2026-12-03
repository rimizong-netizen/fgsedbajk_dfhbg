# -*- coding: utf-8 -*-
"""安全守卫/掉线检测 提速回归: 缩放匹配后**仍能检出**, 且不再吃满主循环。

背景 (实测 2026-10-14): 验证码模板 548x360/477x306 直接全图匹配 = 278ms/次,
每 0.5s 跑一次 -> 主循环视觉段 vis=8~10s/10s, loop 掉到 1Hz, 角色"越走越卡直到不动"。
掉线模板 620x360 = 233ms/次。改为缩小 2 倍匹配 (代价 ~1/16)。

本测试: 把模板贴进 1920x1080 画面 -> 缩放前后都必须检出, 且缩后明显更快。
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import cv2  # noqa: E402
import yaml  # noqa: E402

from vision.safety import SafetyWatch  # noqa: E402
from vision.disconnect import DisconnectDetector  # noqa: E402


def _cfg():
    with open("config/farm.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _gray(path):
    buf = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)


def _frame_with(tpl_gray, x=560, y=300):
    rng = np.random.default_rng(3)
    f = rng.integers(50, 120, (1080, 1920, 3), dtype=np.uint8)
    h, w = tpl_gray.shape[:2]
    f[y:y + h, x:x + w] = cv2.cvtColor(tpl_gray, cv2.COLOR_GRAY2BGR)
    return f


def test_captcha_detect_and_speed():
    """用**真实配置阈值**(0.95) 验证: 缩放 2 倍后仍能检出, 且没有空白帧误报"""
    tpl = _gray("vision/templates/captcha/captcha_prompt_cn_2.png")
    assert tpl is not None, "缺验证码模板"
    fr = _frame_with(tpl, 560, 300)
    blank = np.random.default_rng(4).integers(
        50, 120, (1080, 1920, 3), dtype=np.uint8)
    base = _cfg().get("safety_watch") or {}

    t = {}
    for ds in (1.0, 2.0):
        sw = SafetyWatch({**base, "downscale": ds})
        t0 = time.perf_counter()
        r = sw.check(fr)
        dt = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        r_blank = sw.check(blank)
        dt_blank = (time.perf_counter() - t0) * 1000
        print(f"[captcha] downscale={ds} (thr={base.get('threshold')}): "
              f"命中={r}  {dt:.0f}ms  |  空白={r_blank} {dt_blank:.0f}ms")
        assert r == "captcha", f"downscale={ds} 漏检验证码!"
        assert r_blank is None, f"downscale={ds} 空白帧误报!"
        t[ds] = dt
    assert t[2.0] < t[1.0], f"放大后没变快: {t}"
    print(f"[captcha] 提速 {t[1.0] / max(t[2.0], 0.1):.1f}x PASS")


def test_disconnect_detect_and_speed():
    """用**真实配置** (conf 0.72) 验证: 缩放 2 倍后仍检出, 且坐标还原到全图"""
    tpl = _gray("vision/templates/disconnect.png")
    assert tpl is not None, "缺掉线模板"
    fr = _frame_with(tpl, 700, 320)
    blank = np.random.default_rng(5).integers(
        50, 120, (1080, 1920, 3), dtype=np.uint8)
    base = _cfg().get("reconnect") or {}
    tt = {}
    for ds in (1.0, 2.0):
        dd = DisconnectDetector({**base, "downscale": ds})
        t0 = time.perf_counter()
        hit = dd.locate(fr)
        dt = (time.perf_counter() - t0) * 1000
        nb = dd.locate(blank)
        print(f"[disconnect] downscale={ds}: conf="
              f"{'None' if hit is None else round(hit['conf'], 3)} "
              f"@({None if hit is None else hit['x']},"
              f"{None if hit is None else hit['y']})  {dt:.0f}ms  |  "
              f"空白={'None' if nb is None else '命中!'}")
        assert hit is not None, f"downscale={ds} 漏检掉线框!"
        assert nb is None, f"downscale={ds} 空白帧误报!"
        # 坐标必须还原回全图量级 (点【确定】用)
        assert 600 < hit["x"] < 900 and 250 < hit["y"] < 450, hit
        tt[ds] = dt
    assert tt[2.0] < tt[1.0], f"放大后没变快: {tt}"
    print(f"[disconnect] 提速 {tt[1.0] / max(tt[2.0], 0.1):.1f}x PASS")


if __name__ == "__main__":
    test_captcha_detect_and_speed()
    test_disconnect_detect_and_speed()
    print("SAFETY SPEED TEST PASS")
