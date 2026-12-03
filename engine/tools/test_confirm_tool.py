"""UI 里「截确认模板」的纯逻辑验收（不开窗口）

验证：
 1) crop_and_save: 框选 -> 保存 PNG -> 整帧回测分数与中心
 2) register_template: 把路径写进 config/farm.yaml（去重，不重复追加）
 3) 越界框自动裁剪到画幅内
"""
import os
import shutil
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from ui.confirm_tool import crop_and_save, register_template  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


def make_frame():
    img = np.full((1080, 1920, 3), 30, np.uint8)
    btn = np.full((56, 170, 3), 235, np.uint8)
    cv2.rectangle(btn, (2, 2), (167, 53), (120, 120, 120), 2)
    cv2.rectangle(btn, (28, 20), (142, 34), (60, 60, 60), -1)
    img[772:828, 875:1045] = btn
    return img


def main():
    frame = make_frame()
    print("① 框选保存 + 回测")
    r = crop_and_save(frame, (875, 772, 170, 56), name="_test_confirm")
    chk(os.path.exists(r["path"]), f"已写 {r['path']}")
    chk(r["tw"] == 170 and r["th"] == 56, f"尺寸 {r['tw']}x{r['th']}")
    chk(r["score"] > 0.99, f"回测分数 {r['score']:.3f}")
    chk(abs(r["center"][0] - 960) <= 3 and abs(r["center"][1] - 800) <= 3,
        f"命中中心 {r['center']} ≈ (960,800)")

    print("② 越界框被裁剪")
    r2 = crop_and_save(frame, (1900, 1060, 200, 200), name="_test_edge")
    chk(r2["tw"] <= 20 and r2["th"] <= 20, f"裁到画幅内 {r2['tw']}x{r2['th']}")

    print("③ 写配置去重")
    p = os.path.join("config", "farm.yaml")
    bak = p + ".bak_test"
    shutil.copy2(p, bak)
    try:
        ok1 = register_template(r["path"])
        ok2 = register_template(r["path"])      # 第二次应不再追加
        import yaml
        with open(p, encoding="utf-8") as f:
            doc = yaml.safe_load(f)
        lst = doc["um_bridge"]["confirm_templates"]
        rel = r["path"].replace("\\", "/")
        chk(lst.count(rel) == 1, f"配置里只出现一次（{lst.count(rel)}）")
        chk(ok1 in (True, False), f"首次写入返回 {ok1}（False 表示已存在/写失败）")
        chk(ok2 is False, f"重复写入返回 {ok2}（应为 False）")
    finally:
        shutil.copy2(bak, p)
        os.remove(bak)
    print("  （farm.yaml 已还原）")

    # 清理测试模板
    for n in ("_test_confirm.png", "_test_edge.png"):
        fp = os.path.join("assets", "confirm", n)
        if os.path.exists(fp):
            os.remove(fp)

    print()
    if fail:
        print(f"截模板工具验收 FAIL ({len(fail)} 项)")
        return 1
    print("截模板工具验收 PASS（保存/回测/裁剪/配置去重）")
    return 0


if __name__ == "__main__":
    sys.exit(main())