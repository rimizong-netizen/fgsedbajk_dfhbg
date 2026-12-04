"""触发监控（TriggerDetector）验收：连续命中 / 阈值 / alpha 掩码 / 冷却"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.imgio import imread_u  # noqa: E402

from farm.minigame.trigger import TriggerDetector  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


def make_tpl(bgra=False, w=160, h=90):
    """画一个"弹窗一角"：深色底 + 亮边框 + 白块"""
    img = np.full((h, w, 3), 40, np.uint8)
    cv2.rectangle(img, (0, 0), (w - 1, h - 1), (200, 200, 200), 3)
    cv2.rectangle(img, (20, 20), (w - 30, 45), (240, 240, 240), -1)
    if bgra:
        alpha = np.full((h, w, 1), 255, np.uint8)
        alpha[:3, :, 0] = 0                      # 上边透明，验证掩码
        return np.dstack([img, alpha])
    return img


def write(path, img):
    ok, buf = cv2.imencode(".png", img)
    open(path, "wb").write(buf.tobytes())
    return path



def t6_new_defaults():
    print("⑥ 生产默认参数（0.84/0.86/1 张/2 帧/scale 1.0）")
    import yaml as _y
    real = ["assets/trigger/tm_live_title.png"]
    if not os.path.exists(real[0]):
        print("  [skip] 缺少真实模板")
        return
    tpl = imread_u(real[0], cv2.IMREAD_COLOR)
    h, w = tpl.shape[:2]
    base = np.full((1080, 1920, 3), 45, np.uint8)
    cv2.rectangle(base, (663, 250), (1263, 787), (210, 210, 210), -1)
    popup = base.copy(); popup[252:252 + h, 668:668 + w] = tpl
    empty = base.copy()

    td = TriggerDetector({"trigger_templates": real, "trigger_threshold": 0.84,
                          "trigger_threshold_mask": 0.86, "trigger_min_templates": 1,
                          "trigger_hits": 2, "trigger_scale": 1.0,
                          "trigger_roi": [640, 230, 640, 580]}, log=lambda m: None)
    chk(td.update(popup) is False, "第 1 帧不立刻触发（hits=1）")
    chk(td.update(popup) is True, f"第 2 帧触发（连续 {td.hits}/2）")
    td.cool_down()
    chk(td.update(empty) is False, "弹窗消失后不触发")
    s_ok, _ = td.score(empty)
    chk(s_ok < 0.84, f"无弹窗最高分 {s_ok:.3f} < 0.84")


def t7_miss_debug():
    print("⑦ 未过闸调试日志（节流）")
    logs = []
    td = TriggerDetector({"trigger_templates": ["assets/trigger/tm_live_title.png"],
                          "trigger_threshold": 0.5, "trigger_min_templates": 2,
                          "trigger_debug": True, "trigger_debug_interval_s": 0.25,
                          "trigger_roi": [0, 0, 0, 0]}, log=lambda m: logs.append(m))
    if not td.tpls:
        print("  [skip] 缺少 tm_live_title.png")
        return
    tpl = imread_u("assets/trigger/tm_live_title.png", cv2.IMREAD_COLOR)
    h, w = tpl.shape[:2]
    frame = np.zeros((600, 800, 3), np.uint8)
    frame[100:100 + h, 120:120 + w] = tpl

    td.update(frame)
    td.update(frame)                      # 间隔 < 0.25s，应被节流
    miss = [m for m in logs if "未过闸" in m]
    chk(len(miss) == 1, f"1.5s 窗口内只打 1 条（实际 {len(miss)}）")
    if miss:
        chk("1/2" in miss[0], f"日志含命中张数：{miss[0]}")

    import time as _t
    _t.sleep(0.3)
    td.update(frame)                      # 过了节流窗口，应再打 1 条
    miss2 = [m for m in logs if "未过闸" in m]
    chk(len(miss2) == 2, f"节流窗口过后再打 1 条（累计 {len(miss2)}）")


def main():
    os.makedirs("logs/_trig", exist_ok=True)
    t6_new_defaults()
    t7_miss_debug()
    tpl_rgb = write("logs/_trig/t_rgb.png", make_tpl(False))
    tpl_a = write("logs/_trig/t_alpha.png", make_tpl(True))

    print("① 无弹窗的帧不该触发")
    td = TriggerDetector({"trigger_templates": [tpl_rgb], "trigger_hits": 2,
                          "trigger_threshold": 0.82, "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1}, log=lambda m: None)
    blank = np.full((600, 800, 3), 30, np.uint8)
    for _ in range(4):
        td.update(blank)
    chk(not td.update(blank), f"连续空白帧不触发（末次分 {td.last_raw[1]:.3f}）")

    print("①b 命中框坐标")
    td0 = TriggerDetector({"trigger_templates": [tpl_rgb], "trigger_threshold": 0.82,
                          "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1},
                          log=lambda m: None)
    f_test = __import__("numpy").zeros((600, 800, 3), "uint8")
    f_test[200:290, 300:460] = make_tpl(False)
    td0.score(f_test)
    chk(td0.last_box is not None, f"记录了命中框 {td0.last_box}")
    if td0.last_box:
        bx, by, bw, bh = td0.last_box
        chk(abs(bx - 300) <= 2 and abs(by - 200) <= 2, f"框左上角对上（{bx},{by}）")
        chk(bw == 160 and bh == 90, f"框尺寸对上（{bw}x{bh}）")

    print("② 连续 2 帧命中才触发")
    td = TriggerDetector({"trigger_templates": [tpl_rgb], "trigger_hits": 2,
                          "trigger_threshold": 0.82, "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1}, log=lambda m: None)
    frame = blank.copy()
    frame[200:290, 300:460] = make_tpl(False)
    chk(td.update(frame) is False, "第 1 帧命中还不够（hits=1）")
    chk(td.update(frame) is True, "第 2 帧命中 -> 触发")

    print("②b 分数范围必须 ∈[0,1]")
    import glob as _g
    real_tpls = sorted(_g.glob("assets/trigger/*.png"))
    if real_tpls:
        td3 = TriggerDetector({"trigger_templates": real_tpls, "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1}, log=lambda m: None)
        rr = []
        for _ in range(3):
            sc, _nm = td3.score(frame)
            rr.append(sc)
        chk(all(0.0 <= v <= 1.0 for v in rr), f"原始分都在 [0,1]：{[round(v,3) for v in rr]}")

    print("②c 多模板闸：单模板达标不算命中")
    td_m = TriggerDetector({"trigger_templates": [tpl_rgb], "trigger_hits": 1,
                            "trigger_threshold": 0.90, "trigger_min_templates": 2,
                            "trigger_roi": [0, 0, 0, 0]}, log=lambda m: None)
    chk(td_m.update(frame) is False, "只有 1 张模板达标 -> 不触发")

    print("③ alpha 掩码模板")
    td = TriggerDetector({"trigger_templates": [tpl_a], "trigger_hits": 2,
                          "trigger_threshold_mask": 0.86, "trigger_use_mask": True,
                          "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1},
                         log=lambda m: None)
    chk(len(td.tpls) == 1 and td.tpls[0][2] is not None, "模板带掩码已加载")
    f2 = blank.copy()
    f2[200:290, 300:460] = make_tpl(True)[:, :, :3]
    s, nm = td.score(f2)
    chk(0.0 <= s <= 1.0, f"掩码分在 [0,1]（{s:.3f}）")
    chk(s >= td.threshold_mask, f"掩码分 {s:.3f} ≥ 阈值 {td.threshold_mask}")
    chk(td.update(f2) is False and td.update(f2) is True,
        "掩码模板也能走连续 2 帧触发")

    print("④ 冷却窗口")
    td = TriggerDetector({"trigger_templates": [tpl_rgb], "trigger_hits": 1,
                          "trigger_threshold": 0.82, "cooldown_s": 5.0,
                          "trigger_roi": [0, 0, 0, 0], "trigger_min_templates": 1},
                         log=lambda m: None)
    chk(td.update(frame) is True, "命中 1 帧即触发（hits=1）")
    td.cool_down()
    chk(td.cooling(), "冷却已武装")
    chk(td.update(frame) is False, "冷却中不再触发")

    print("⑤ 真实模板（assets/trigger）能加载并给出分数")
    import glob
    real = sorted(glob.glob("assets/trigger/*.png"))
    if real:
        td = TriggerDetector({"trigger_templates": real[:5]}, log=lambda m: None)
        chk(len(td.tpls) >= 1, f"加载 {len(td.tpls)}/{len(real[:5])} 个")
        s, nm = td.score(blank)
        chk(0.0 <= s <= 1.0, f"空白帧原始分 {s:.3f} ∈[0,1]")
        chk(s < td.threshold_mask and s < td.threshold,
            f"低于两套阈值（{s:.3f}）→ 不误触")
    else:
        print("  [skip] 没有导入的模板")

    print()
    if fail:
        print(f"触发监控验收 FAIL ({len(fail)} 项)")
        return 1
    print("触发监控验收 PASS（防抖/2帧/alpha掩码/冷却/真实模板）")
    return 0


if __name__ == "__main__":
    sys.exit(main())