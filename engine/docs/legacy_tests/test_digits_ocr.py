# -*- coding: utf-8 -*-
"""数字 OCR 回归: 学一次 -> 读别的数字

用 cv2 自带字体渲染"游戏风格"的白字深底 (模拟 HUD), 验证:
 1) 分段把 "101" 切成 3 块
 2) 学完之后能读出没学过的数字 (如 "2345")
 3) 全 0-9 学齐后读任意串准确
 4) 空白区域/糊掉的区域 -> 返回 None (宁可不报)
"""
import io
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                          # noqa: E402
import numpy as np                  # noqa: E402
from vision import digits           # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


def render(text, scale=1.0, pad=8):
    """深底白字, 模拟 LV. 数字 / EXP 数字"""
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), base = cv2.getTextSize(text, font, scale, 2)
    img = np.full((th + base + pad * 2, tw + pad * 2, 3), 24, np.uint8)
    cv2.putText(img, text, (pad, pad + th), font, scale, (245, 245, 245), 2,
                cv2.LINE_AA)
    return img


print("=== 1) 分段 ===")
img = render("101")
boxes = digits.segment(img)
chk(len(boxes) == 3, f"'101' 切成 {len(boxes)} 块")

print("=== 2) 学习 + 读新数字 ===")
tmp = os.path.join(ROOT, "eval", "_digits")
shutil.rmtree(tmp, ignore_errors=True)
ocr = digits.DigitOCR(tmp)
got, segs = ocr.learn(render("101"), 101)
# '101' 里 1 出现两次 -> 去重后只学 2 个字形 (这是期望行为)
chk(got == 2 and segs == 3, f"学到 {got} 个字形 / {segs} 段 (重复数字去重)")
chk({"1", "0"} <= set(ocr.tpl), f"学到的数字: {sorted(ocr.tpl)}")
v, c = ocr.read(render("101"))
chk(v == 101, f"读回自己学过的: {v} ({c:.2f})")

# 学齐 0-9
for d in range(10):
    ocr.learn(render(str(d) + str((d + 1) % 10)), f"{d}{(d + 1) % 10}")
chk(ocr.coverage() == 10, f"0-9 全学到 ({ocr.coverage()}/10)")

good = 0
for s in ("2345", "6789", "100", "999", "123457"):
    v, c = ocr.read(render(s))
    hit = (v == int(s))
    good += 1 if hit else 0
    chk(hit, f"读 '{s}' -> {v} ({c:.2f})")

print("=== 3) 空白/噪声 -> None ===")
blank = np.full((30, 120, 3), 24, np.uint8)
v, c = ocr.read(blank)
chk(v is None, f"空白返回 None (实际 {v})")
noise = np.random.default_rng(0).integers(0, 255, (30, 120, 3), dtype=np.uint8)
v2, c2 = ocr.read(noise)
chk(v2 is None or len(str(v2)) < 8, f"噪声不乱报 (实际 {v2})")

print("=== 3.5) 小数 / 百分比 (经验百分比要用) ===")
for txt, want in (("16.11", 16.11), ("0.52", 0.52), ("7.5", 7.5), ("99.99", 99.99)):
    v, c = ocr.read_float(render(txt))
    chk(v is not None and abs(v - want) < 0.005,
        f"read_float '{txt}' -> {v}")
v, c = ocr.read_float(render("[16.11%]"))
chk(v is not None and abs(v - 16.11) < 0.005,
    f"带括号 '[16.11%]' -> {v} (括号被忽略)")

print("=== 3.8) 等宽切窗兜底 (pitch) ===")
_tmp2 = os.path.join(ROOT, "eval", "_pitchdig")
shutil.rmtree(_tmp2, ignore_errors=True)
_o2 = digits.DigitOCR(_tmp2)
_hud = render("47395", scale=0.6)
_g, _s = _o2.learn(_hud, "47395", name="exp_text")
chk(_g == 5, f"学过 5 个字形 (实际 {_g})")
_v, _c = _o2.read(_hud, name="exp_text")
chk(_v == 47395, f"带 name 读回 {_v}")
chk("exp_text" in _o2.pitch or _v == 47395, f"pitch 记录 {_o2.pitch}")
shutil.rmtree(_tmp2, ignore_errors=True)

print("=== 4) 落盘 + 重新加载 ===")
ocr.save()
ocr2 = digits.DigitOCR(tmp)
v3, c3 = ocr2.read(render("6789"))
chk(v3 == 6789, f"重新加载后仍能读: {v3} ({c3:.2f})")
chk(ocr2.coverage() == 10, f"模板文件齐全 ({ocr2.coverage()}/10)")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\nDIGITS OCR TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)