# -*- coding: utf-8 -*-
"""阈值生效 回归测试 (V085)

实机 bug: 感知页「相似度阈值」存进 mob.detect_conf, 检测器却读 mob.mimi_threshold
-> 设置无效 (引擎横幅永远 阈值=0.50)。

[1] 只给 detect_conf -> 检测器用它
[2] 只给 mimi_threshold (旧配置) -> 回退用它
[3] 两者都给 -> detect_conf 优先
[4] 非法值 -> 回落 0.50
[5] 每只怪阈值 (_thresholds.json) 仍然覆盖全局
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

from vision import moblib  # noqa: E402


def _mk(path, seed=0):
    h, w = 40, 60
    rng = np.random.RandomState(seed)
    img = np.zeros((h, w, 3), np.uint8)
    cv2.rectangle(img, (3, 3), (w // 2, h // 2), (60, 200, 60), -1)
    for _ in range(2 + seed):
        cv2.line(img, (int(rng.randint(0, w)), int(rng.randint(0, h))),
                 (int(rng.randint(0, w)), int(rng.randint(0, h))),
                 tuple(int(v) for v in rng.randint(80, 255, 3)), 2)
    ok, buf = cv2.imencode(".png", img)
    open(path, "wb").write(buf.tobytes())


def main():
    # find_lib 要求候选目录名就是 _frames (否则会在它下面再找一层)
    lib = os.path.join(tempfile.mkdtemp(prefix="mobthr_"), "_frames")
    d = os.path.join(lib, "7654321_测试怪")
    os.makedirs(d)
    _mk(os.path.join(d, "stand__0.png"), 1)
    json.dump(["7654321_测试怪"], open(os.path.join(lib, "_selected.json"), "w"))
    os.environ["KINGSMAN_MOB_DIR"] = lib

    def det(mob_cfg):
        return moblib.make_detector({"mob": dict(mob_cfg)}, verbose=False)

    d1 = det({"detect_conf": 0.83})
    assert abs(d1.threshold - 0.83) < 1e-6, d1.threshold
    print(f"[1] detect_conf 生效 PASS (threshold={d1.threshold})")

    d2 = det({"mimi_threshold": 0.72})
    assert abs(d2.threshold - 0.72) < 1e-6, d2.threshold
    print(f"[2] 旧键 mimi_threshold 回退 PASS ({d2.threshold})")

    d3 = det({"detect_conf": 0.91, "mimi_threshold": 0.30})
    assert abs(d3.threshold - 0.91) < 1e-6, d3.threshold
    print(f"[3] detect_conf 优先 PASS ({d3.threshold})")

    d4 = det({"detect_conf": ""})
    assert abs(d4.threshold - 0.50) < 1e-6, d4.threshold
    print(f"[4] 非法值回落 0.50 PASS ({d4.threshold})")

    # 每只怪单独阈值仍覆盖全局
    json.dump({"7654321_测试怪": 0.66},
              open(os.path.join(lib, "_thresholds.json"), "w"))
    # 2026-11-24: 界面值是权威 -> 默认**不**读每怪阈值(否则用户调阈值不生效)
    d5 = det({"detect_conf": 0.80})
    assert abs(d5.threshold - 0.80) < 1e-6
    tpl_thr = [t[2] for t in d5.templates]
    assert tpl_thr and all(abs(t - 0.80) < 1e-6 for t in tpl_thr), tpl_thr
    print(f"[5] 默认不吃每怪阈值 PASS (全局 0.80 / 模板 {tpl_thr[0]:.2f})")

    d6 = det({"detect_conf": 0.80, "use_per_mob_thresholds": True})
    tpl_thr2 = [t[2] for t in d6.templates]
    assert tpl_thr2 and all(abs(t - 0.66) < 1e-6 for t in tpl_thr2), tpl_thr2
    print(f"[5b] 开关打开时每怪阈值生效 PASS (该怪 {tpl_thr2[0]:.2f})")

    shutil.rmtree(lib, ignore_errors=True)
    os.environ.pop("KINGSMAN_MOB_DIR", None)
    print("MOB THRESHOLD TEST PASS")


if __name__ == "__main__":
    main()
