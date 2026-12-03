# -*- coding: utf-8 -*-
"""怪物模板加载 回归测试 (V084): BMP 支持 + 手动勾选(_off.json 跳过)。

用户诉求:
  · 预览里可以手动勾选哪些图参与识别 (取消 = 不参与);
  · 支持 BMP 图片。
"""
import json
import os
import shutil
import sys
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.mimi_mob import MimiMobDetector  # noqa: E402


def _mk_img(path, size=(40, 60), seed=0):
    """生成**互不相同**的图: 检测器会按内容去重, 图案一样会被合并成 1 张"""
    h, w = size
    rng = np.random.RandomState(seed)
    img = np.zeros((h, w, 3), np.uint8)
    for _ in range(3 + seed % 4):
        x1, y1 = int(rng.randint(0, w // 2)), int(rng.randint(0, h // 2))
        x2, y2 = int(rng.randint(x1 + 5, w)), int(rng.randint(y1 + 5, h))
        cv2.rectangle(img, (x1, y1), (x2, y2),
                      tuple(int(v) for v in rng.randint(40, 255, 3)), -1)
    ext = os.path.splitext(path)[1].lower()
    ok, buf = cv2.imencode(ext, img)
    assert ok, ext
    with open(path, "wb") as f:
        f.write(buf.tobytes())


def _tpl_names(det):
    out = []
    for t in det.templates:
        try:
            out.append(str(t[4]))
        except Exception:  # noqa: BLE001
            out.append(str(t)[:40])
    return out


def main():
    lib = tempfile.mkdtemp(prefix="moblib_")
    d = os.path.join(lib, "1234567_测试怪")
    os.makedirs(d, exist_ok=True)
    _mk_img(os.path.join(d, "stand__0.png"), seed=1)
    _mk_img(os.path.join(d, "stand__1.png"), seed=2)
    _mk_img(os.path.join(d, "manual_bmp_frame.bmp"), seed=3)     # BMP
    json.dump(["1234567_测试怪"], open(os.path.join(lib, "_selected.json"), "w"))

    det = MimiMobDetector(lib, verbose=False, supplemental_assets=False)
    n1 = len(det.templates)
    assert n1 == 3, f"应加载 3 张 (含 BMP), 实得 {n1}: {_tpl_names(det)}"
    print(f"[1] BMP 参与加载 PASS ({n1} 张)")

    # 手动取消勾选一张 -> _off.json
    json.dump(["stand__1.png"], open(os.path.join(d, "_off.json"), "w"))
    det2 = MimiMobDetector(lib, verbose=False, supplemental_assets=False)
    n2 = len(det2.templates)
    assert n2 == 2, f"取消勾选后应只剩 2 张, 实得 {n2}: {_tpl_names(det2)}"
    print(f"[2] 取消勾选后不加载 PASS ({n2} 张)")

    # 全取消 -> 0 张 (但不能崩)
    json.dump(["stand__0.png", "stand__1.png", "manual_bmp_frame.bmp"],
              open(os.path.join(d, "_off.json"), "w"))
    det3 = MimiMobDetector(lib, verbose=False, supplemental_assets=False)
    assert len(det3.templates) == 0, len(det3.templates)
    print("[3] 全部取消勾选 -> 0 张 (不崩) PASS")

    # 恢复 -> 3 张
    os.remove(os.path.join(d, "_off.json"))
    det4 = MimiMobDetector(lib, verbose=False, supplemental_assets=False)
    assert len(det4.templates) == 3, len(det4.templates)
    print("[4] 删除 _off.json -> 全部恢复 PASS")

    shutil.rmtree(lib, ignore_errors=True)
    print("MOB TEMPLATE TEST PASS")


if __name__ == "__main__":
    main()
