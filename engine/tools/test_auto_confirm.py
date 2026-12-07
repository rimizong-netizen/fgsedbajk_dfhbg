"""自动点【确认】验收（合成帧，不依赖真机）

覆盖：
  1) 模板匹配坐标换算（ROI 还原）
  2) 越界拦截（不点击）
  3) UM 已点过 -> 跳过
  4) 未命中 -> 超时后安全返回（不点）
  5) 命中 -> 点击；点击后按钮消失 -> 一次成功
  6) 点击后按钮仍在 -> 重试 1~2 次后放弃
  7) 无模板 -> 直接跳过
  8) 防抖：只命中 1 帧不够（min_hits=2）
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.auto_confirm import AutoConfirmer, ConfirmFinder  # noqa: E402

TMP = os.path.join("logs", "_confirm_tpl")
fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


def make_bg(w=1920, h=1080):
    """深色背景 + 一些干扰块（模拟聊天框/界面）"""
    img = np.full((h, w, 3), 30, np.uint8)
    cv2.rectangle(img, (40, 780), (520, 1060), (60, 60, 60), -1)   # 左下干扰
    cv2.rectangle(img, (1400, 60), (1880, 300), (70, 50, 50), -1)  # 右上干扰
    return img


def make_button(w=170, h=56, text=True):
    """合成一个"确认"按钮模板：圆角 + 文字条"""
    b = np.full((h, w, 3), 235, np.uint8)
    cv2.rectangle(b, (2, 2), (w - 3, h - 3), (120, 120, 120), 2)
    if text:
        cv2.rectangle(b, (28, 20), (w - 28, h - 22), (60, 60, 60), -1)
    return b


def paste(img, tpl, cx, cy):
    th, tw = tpl.shape[:2]
    x0, y0 = int(cx - tw // 2), int(cy - th // 2)
    img[y0:y0 + th, x0:x0 + tw] = tpl
    return img


def write_tpl(img, name):
    os.makedirs(TMP, exist_ok=True)
    p = os.path.join(TMP, name)
    cv2.imwrite(p, img)
    return p


def fake_pointer(screen=(1920, 1080)):
    class Inj:
        def __init__(self):
            self.screen_w, self.screen_h = screen
    class P:
        def __init__(self):
            self.inj = Inj()
            self.moves = []
            self.clicks = 0
        def absolute_frame(self, x, y, fast=True):
            self.moves.append((x, y))
        def click_here(self, button="left"):
            self.clicks += 1
    return P()


def build_conf(frames, tpl_path, **kw):
    """frames: 会被一次性消费的帧列表（用完之后重复最后一帧）"""
    state = {"i": 0}

    def get_frame():
        i = state["i"]
        state["i"] = min(i + 1, len(frames) - 1)
        return frames[i]

    cfg = {"auto_confirm_enabled": True, "confirm_templates": [tpl_path],
           "confirm_threshold": 0.82, "confirm_roi": [0, 0, 0, 0],
           "confirm_timeout_ms": 200, "confirm_max_retries": 2,
           "confirm_poll_ms": 1, "confirm_min_hits": 2, "confirm_verify_ms": 80,
           "confirm_action": "click"}
    cfg.update(kw)
    return AutoConfirmer(cfg, log=lambda m: None), get_frame


def t1_find_and_map():
    print("① 模板匹配 + ROI 还原")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    frame = paste(make_bg(), tpl, 960, 800)
    f = ConfirmFinder({"confirm_templates": [p], "confirm_roi": [560, 600, 800, 400]},
                      log=lambda m: None)
    hit = f.find(frame)
    chk(hit is not None and hit["score"] > 0.95, f"命中且分数高 {hit and round(hit['score'],3)}")
    chk(hit and abs(hit["cx"] - 960) <= 3 and abs(hit["cy"] - 800) <= 3,
        f"中心坐标还原 ({hit and (hit['cx'], hit['cy'])}) 期望 ≈(960,800)")
    # 区域外不应命中
    f2 = ConfirmFinder({"confirm_templates": [p], "confirm_roi": [0, 0, 400, 300]},
                       log=lambda m: None)
    h2 = f2.find(frame)
    chk(h2 is None or not h2["ok"], f"ROI 之外不命中/不过阈值（分数 {h2 and round(h2['score'],3)}）")


def t2_out_of_screen():
    print("② 越界拦截")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    frame = paste(make_bg(), tpl, 960, 800)
    conf, get = build_conf([frame, frame, frame], p, confirm_min_hits=1)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr,
                 to_screen=lambda cx, cy: (cx + 5000, cy + 5000))
    chk(r["clicked"] is False and r["reason"] == "out_of_screen",
        f"越界拒绝（{r['reason']}），点击 {ptr.clicks} 次")
    chk(ptr.clicks == 0, "没有发出点击")


def t3_um_clicked_skip():
    print("③ UM 已点过 -> 跳过")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    frame = paste(make_bg(), tpl, 960, 800)
    conf, get = build_conf([frame], p)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y),
                 um_clicked=True)
    chk(r["reason"] == "um_already_clicked" and r["clicked"] is False,
        f"跳过（{r['reason']}）")


def t4_timeout():
    print("④ 未命中 -> 超时安全返回")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    frame = make_bg()          # 没有按钮
    conf, get = build_conf([frame], p, confirm_timeout_ms=120)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r["clicked"] is False and r["reason"] == "timeout",
        f"超时收尾（{r['reason']}），未点击")


def t5_click_ok():
    print("⑤ 命中 -> 点击 -> 按钮消失")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    withbtn = paste(make_bg(), tpl, 960, 800)
    nobtn = make_bg()
    # 前两帧有按钮（凑 min_hits=2），点后复检帧无按钮
    conf, get = build_conf([withbtn] * 6 + [nobtn] * 6, p,
                           confirm_timeout_ms=300)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r["clicked"] and r["reason"] in ("ok", "gone"), f"点击成功（{r['reason']}）")
    chk(ptr.clicks >= 1, f"发出 {ptr.clicks} 次点击")
    chk(ptr.moves and abs(ptr.moves[0][0] - 960) <= 3, f"先移动到位 {ptr.moves[:1]}")


def t6_retry():
    print("⑥ 点击后按钮仍在 -> 重试后放弃")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    withbtn = paste(make_bg(), tpl, 960, 800)
    conf, get = build_conf([withbtn] * 40, p, confirm_timeout_ms=200,
                           confirm_max_retries=2, confirm_verify_ms=40)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r["reason"] == "still_there", f"结论 {r['reason']}")
    chk(r["tries"] == 3, f"共尝试 {r['tries']} 次（1 次 + 2 次重试）")
    chk(ptr.clicks == 3, f"点击 {ptr.clicks} 次")


def t7_no_template():
    print("⑦ 无模板 -> 跳过")
    frame = make_bg()
    conf = AutoConfirmer({"auto_confirm_enabled": True,
                          "confirm_templates": ["logs/_confirm_tpl/__nope__.png"]},
                         log=lambda m: None)
    ptr = fake_pointer()
    r = conf.run(get_frame=lambda: frame, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r["reason"] == "no_template", f"{r['reason']}")


def t8_debounce():
    print("⑧ 防抖：单帧命中不点")
    tpl = make_button()
    p = write_tpl(tpl, "confirm_normal.png")
    withbtn = paste(make_bg(), tpl, 960, 800)
    nobtn = make_bg()
    # 只有第 1 帧命中，其余无 -> min_hits=2 不满足
    conf, get = build_conf([withbtn, nobtn, nobtn, nobtn], p, confirm_timeout_ms=150,
                           confirm_min_hits=2)
    ptr = fake_pointer()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r["clicked"] is False and r["reason"] == "timeout",
        f"未达 2 帧不点（{r['reason']}）")



def t9_esc_ok():
    print("\n[9] ESC 模式：命中 -> 按 ESC -> 弹窗消失")
    tpl = make_button(200, 90)
    p = write_tpl(tpl, "confirm_normal.png")
    frame = make_bg()
    paste(frame, tpl, 960, 800)
    blank = make_bg()
    frames = [frame] * 3 + [blank] * 6

    class EscPonter:
        def __init__(self):
            self.esc = 0
            self.clicks = 0
            self.moves = []
            self.inj = type("I", (), {"screen_w": 1920, "screen_h": 1080})()
        def press_esc(self, ms=60):
            self.esc += 1
            return True
        def click_here(self, button="left"):
            self.clicks += 1
            return True
        def absolute_frame(self, x, y):
            self.moves.append((x, y))
            return True

    cfg = {"auto_confirm_enabled": True, "confirm_templates": [p],
           "confirm_threshold": 0.82, "confirm_roi": [0, 0, 0, 0],
           "confirm_timeout_ms": 300, "confirm_max_retries": 2,
           "confirm_poll_ms": 1, "confirm_min_hits": 2, "confirm_verify_ms": 40,
           "confirm_action": "esc", "confirm_min_tpl_side": 0}
    conf = AutoConfirmer(cfg, log=lambda m: None)
    it = {"i": 0}

    def get():
        f = frames[min(it["i"], len(frames) - 1)]
        it["i"] += 1
        return f

    ptr = EscPonter()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(r.get("escaped") is True and r["reason"] == "ok", f"ESC 后收尾 ok（{r['reason']}）")
    chk(ptr.esc == 1, f"按 ESC {ptr.esc} 次")
    chk(ptr.clicks == 0, f"没有点鼠标（{ptr.clicks} 次）")
    chk(not ptr.moves, f"没有移动鼠标 {ptr.moves[:1]}")


def t10_esc_retry():
    print("\n[10] ESC 模式：弹窗一直在 -> 重试后收尾")
    tpl = make_button(200, 90)
    p = write_tpl(tpl, "confirm_normal.png")
    frame = make_bg()
    paste(frame, tpl, 960, 800)

    class P2:
        def __init__(self):
            self.esc = 0
            self.clicks = 0
            self.inj = type("I", (), {"screen_w": 1920, "screen_h": 1080})()
        def press_esc(self, ms=60):
            self.esc += 1
            return True
        def absolute_frame(self, x, y):
            return True
        def click_here(self, button="left"):
            self.clicks += 1
            return True

    cfg = {"auto_confirm_enabled": True, "confirm_templates": [p],
           "confirm_threshold": 0.82, "confirm_roi": [0, 0, 0, 0],
           "confirm_timeout_ms": 300, "confirm_max_retries": 2,
           "confirm_poll_ms": 1, "confirm_min_hits": 2, "confirm_verify_ms": 20,
           "confirm_action": "esc", "confirm_min_tpl_side": 0}
    conf = AutoConfirmer(cfg, log=lambda m: None)
    ptr = P2()
    r = conf.run(get_frame=lambda: frame, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(ptr.esc == 1, f"先按 ESC {ptr.esc} 次")
    chk(getattr(ptr, "clicks", 0) == 2, f"ESC 无效后兜底点击 {getattr(ptr, 'clicks', 0)} 次")
    chk(r.get("escaped") is False, f"弹窗仍在 -> escaped 必须 False（实际 {r.get('escaped')}）")
    chk(r.get("reason") in ("esc_ack_fail", "still_there"), f"reason 如实（{r.get('reason')}）")




def t11_btn_roi_clamp():
    print("\n[11] 确认按钮模板限定在弹窗 ROI 内（右下角同图案不算）")
    tpl = make_button(44, 24)
    p = write_tpl(tpl, "dlg_confirm_btn.png")
    frame = make_bg()
    paste(frame, tpl, 1700, 1000)          # 屏幕右下角（游戏 HUD 区）
    cfg = {"auto_confirm_enabled": True, "confirm_templates": [p],
           "confirm_threshold": 0.80, "confirm_roi": [820, 450, 300, 150],
           "confirm_btn_roi": [820, 450, 300, 150],
           "panel_roi": [433, 162, 1056, 705],
           "confirm_timeout_ms": 120, "confirm_max_retries": 1,
           "confirm_poll_ms": 1, "confirm_min_hits": 1, "confirm_verify_ms": 20,
           "confirm_action": "esc", "confirm_min_tpl_side": 0}
    conf = AutoConfirmer(cfg, log=lambda m: None)
    it = {"i": 0}

    def get():
        it["i"] += 1
        return frame

    class P:
        def __init__(self):
            self.esc = 0
            self.inj = type("I", (), {"screen_w": 1920, "screen_h": 1080})()
        def press_esc(self, ms=60):
            self.esc += 1
            return True

    ptr = P()
    r = conf.run(get_frame=get, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(ptr.esc == 0, f"ROI 外的图案不该触发 ESC（esc={ptr.esc}）")
    chk(r.get("reason") in ("gone", "timeout", "no_frame"), f"未命中收尾（{r.get('reason')}）")
    # 同样图案放在弹窗区域内 -> 应命中并 ESC
    frame2 = make_bg()
    paste(frame2, tpl, 1000, 560)          # ROI 内
    ptr2 = P()
    r2 = conf.run(get_frame=lambda: frame2, pointer=ptr2, to_screen=lambda x, y: (x, y))
    chk(ptr2.esc >= 1, f"ROI 内命中并 ESC（esc={ptr2.esc}）")




def t12_btn_low_score_passes():
    print("\n[12] 确认按钮 0.78 分：btn 阈值 0.70 应过、0.82 不过")
    tpl = make_button(44, 24)
    p = write_tpl(tpl, "dlg_confirm_btn.png")
    # 同一模板做 3% 像素扰动 -> 匹配分掉到 ~0.75
    import numpy as _np
    noisy = tpl.copy()
    rng = _np.random.RandomState(7)
    idx = rng.rand(*noisy.shape[:2]) < 0.35
    noisy[idx] = 200
    frame = make_bg()
    paste(frame, noisy, 1000, 560)

    base = {"auto_confirm_enabled": True, "confirm_templates": [p],
            "confirm_roi": [820, 450, 300, 150], "confirm_btn_roi": [820, 450, 300, 150],
            "confirm_timeout_ms": 200, "confirm_max_retries": 1,
            "confirm_poll_ms": 1, "confirm_min_hits": 1, "confirm_verify_ms": 20,
            "confirm_action": "esc", "confirm_min_tpl_side": 0}

    class P:
        def __init__(self):
            self.esc = 0
            self.clicks = 0
            self.inj = type("I", (), {"screen_w": 1920, "screen_h": 1080})()
        def press_esc(self, ms=60):
            self.esc += 1
            return True
        def absolute_frame(self, x, y):
            return True
        def click_here(self, button="left"):
            self.clicks += 1
            return True

    # 阈值 0.82（旧行为）-> 不该命中
    c_hi = dict(base); c_hi["confirm_threshold"] = 0.82; c_hi["confirm_threshold_btn"] = 0.82
    hi = AutoConfirmer(c_hi, log=lambda m: None)
    hit_hi = hi.finder.find(frame)
    chk(not (hit_hi and hit_hi["ok"]), f"0.82 阈值下不过闸（分值 {hit_hi and round(hit_hi['score'],3)}）")

    # 阈值 0.70（新行为）-> 应命中并 ESC
    c_lo = dict(base); c_lo["confirm_threshold"] = 0.82; c_lo["confirm_threshold_btn"] = 0.70
    lo = AutoConfirmer(c_lo, log=lambda m: None)
    ptr = P()
    r = lo.run(get_frame=lambda: frame, pointer=ptr, to_screen=lambda x, y: (x, y))
    chk(ptr.esc >= 1 or r.get("clicked"), f"0.70 阈值下动作触发（esc={ptr.esc}, reason={r.get('reason')}）")


def main():
    for fn in (t1_find_and_map, t2_out_of_screen, t3_um_clicked_skip, t4_timeout,
               t5_click_ok, t6_retry, t7_no_template, t8_debounce,
               t9_esc_ok, t10_esc_retry, t11_btn_roi_clamp,
               t12_btn_low_score_passes):
        fn()
    print()
    if fail:
        print(f"自动确认验收 FAIL ({len(fail)} 项)")
        return 1
    print("自动确认验收 PASS（匹配/换算/越界/跳过/超时/点击/重试/防抖）")
    return 0


if __name__ == "__main__":
    sys.exit(main())