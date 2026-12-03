# -*- coding: utf-8 -*-
"""模板缩放自检 回归测试 (V092)

结论来自实机画面 (frames/test_last.png, 1920x1080) + 新库 mob/_frames(images):
  这批"截图特征图"其实**不是 1:1**, 约 1/1.45 (很可能截自 1366x768 窗口),
  所以 mimi_lib_scale 应该 ~1.4 而不是 1.0。

测试: 直接把画面喂给「测缩放」, 断言它选出的最佳 k 落在 1.2~1.6。
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import queue
import tkinter as tk  # noqa: E402

from ui.app import KingsmanUI

# 钉死测试库: 断言是按 82 截图库(Desktop\images, 0.25/1.4)标定的,
# 用户换库/换尺度不该影响这些逻辑测试
os.environ.setdefault("KINGSMAN_MOB_DIR",
                      r"C:\Users\Administrator\Desktop\images")
  # noqa: E402

# 不要用 frames/test_last.png: 主程序每次「试认」都覆盖它 -> 现在是别的地图,
# 拿野猪模板去测别的地图的缩放, 结果必然是噪声 (实测 k=0.8 假失败)
FRAME = os.path.join(ROOT, "frames_label", "test_last.png")


def main():
    if not os.path.exists(FRAME):
        print("SKIP: 没有 frames/test_last.png (需要一张实机画面)")
        return
    frame = cv2.imdecode(np.fromfile(FRAME, dtype=np.uint8), cv2.IMREAD_COLOR)
    root = tk.Tk()
    root.withdraw()
    app = KingsmanUI(queue.Queue())
    root = app.root
    # 页面改成懒构建: 怪物模板页要显示过才有 _mob2_* 状态
    app._goto_page("怪物模板")
    app.root.update()
    out = []
    app._append = lambda s, tag=None: out.append(str(s))
    app._roi_frame = lambda: frame
    app._mob2_sel = "野猪"

    app._mob2_check_scale()
    text = "".join(out)
    print(text.strip()[:400])

    import re
    m = re.search(r"最佳 k=([\d.]+)", text)
    assert m, f"没解析到最佳 k:\n{text}"
    k = float(m.group(1))
    assert 1.2 <= k <= 1.6, (
        f"最佳缩放 {k} 不在 1.2~1.6 —— 换库/换分辨率后请复核 "
        f"(模板真的 1:1 时这里应为 1.0)")
    print(f"MOB SCALE CHECK PASS (最佳 k={k})")
    root.destroy()


if __name__ == "__main__":
    main()
