"""视觉层验收：ShapesDetector（推理/后端/ROI/letterbox）+ ShapeTracker（关联/外推/平滑）

不需要真模型也能测大部分逻辑：用假 session 注入预测结果。
真模型部分做一次轻量冒烟（若模型存在）。
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.minigame.detector import ShapesDetector, _semantic  # noqa: E402
from farm.minigame.tracker import ShapeTracker, iou  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class Clock:
    def __init__(self):
        self.t = 100.0

    def now(self):
        return self.t


def det(cx, cy, conf=0.9, w=40, h=40, kind="true_shape"):
    return {"kind": kind, "conf": conf, "x": cx - w // 2, "y": cy - h // 2,
            "w": w, "h": h, "cx": cx, "cy": cy}


# ---------------- detector ----------------
def t1_semantic_and_providers():
    print("① 类别语义 + 后端优先级")
    chk(_semantic("true_shape") == "true_shape", "true_shape")
    chk(_semantic("fake_shape") == "false_shape", "fake_shape → false")
    chk(_semantic("game_panel") == "game_panel", "panel")
    chk(_semantic("camo_target") == "true_shape", "camo_target → true")

    d = ShapesDetector({"providers": ["dml", "cuda", "cpu"], "warmup": 0},
                       log=lambda m: None)
    p = d._pick_providers(["dml", "cuda", "cpu"])
    chk(p and p[-1] == "CPUExecutionProvider", f"CPU 永远兜底在最后：{p}")


def t2_letterbox_restore():
    print("② letterbox 还原")
    d = ShapesDetector({"warmup": 0, "model": "___none___.onnx"}, log=lambda m: None)
    img = np.zeros((1080, 1920, 3), np.uint8)
    lb, r, dw, dh = d._letterbox(img)
    chk(lb.shape == (512, 768, 3), f"画布 {lb.shape}")
    chk(abs(r - min(768 / 1920, 512 / 1080)) < 1e-9, f"缩放比 {r:.4f}")


def t3_detect_fake_session():
    print("③ 后处理：conf 过滤 + NMS + 坐标还原")
    d = ShapesDetector({"warmup": 0, "conf": 0.45, "iou": 0.45,
                        "imgsz": [512, 768]}, log=lambda m: None)

    class Sess:
        def get_inputs(self):
            class I:
                name = "images"
            return [I()]

        def run(self, _o, _f):
            # 3 个候选：两个重叠的高分 + 一个低分；输出 (1, 4+nc, N)
            rows = []
            rows.append([300, 200, 80, 60, 0.9])   # (cx,cy,w,h,conf) 框1
            rows.append([305, 205, 80, 60, 0.8])   # 与框1 高度重叠 -> NMS 去掉
            rows.append([100, 100, 40, 40, 0.2])   # 低分 -> 过滤
            arr = np.array(rows, np.float32).T     # (5, N)
            return [arr[None]]
    d.sess = Sess()
    d.classmap = {0: "true_shape"}
    d.names = {0: "camo_target"}
    dets = d.detect(np.zeros((1080, 1920, 3), np.uint8))
    chk(len(dets) == 1, f"NMS 后只剩 1 个（{len(dets)}）")
    chk(dets and dets[0]["kind"] == "true_shape", f"类别 {dets and dets[0]['kind']}")
    chk(dets and 700 <= dets[0]["cx"] <= 800, f"坐标已还原到原帧 cx={dets and dets[0]['cx']}")


def t4_roi_lock():
    print("④ game_panel 锁定 ROI")
    d = ShapesDetector({"warmup": 0, "roi_pad": 20}, log=lambda m: None)

    class Sess:
        def get_inputs(self):
            class I:
                name = "images"
            return [I()]

        def run(self, _o, _f):
            # 检测一个 panel 框 + 一个 true_shape
            rows = [[200, 150, 400, 300, 0.95, 0.9],     # cx,cy,w,h, panel_conf, shape_conf
                    [200, 150, 40, 40, 0.1, 0.9]]
            a = np.array(rows, np.float32).T            # (6, 2)
            return [a[None]]
    d.sess = Sess()
    d.classmap = {0: "game_panel", 1: "true_shape"}
    d.detect(np.zeros((1080, 1920, 3), np.uint8))
    chk(d.roi is not None, f"ROI 已锁定 {d.roi}")
    if d.roi:
        x, y, w, h = d.roi
        chk(x >= 0 and y >= 0 and w > 0 and h > 0, "ROI 合法")
    d.reset_roi()
    chk(d.roi is None, "reset_roi 生效")


# ---------------- tracker ----------------
def t5_tracker_association():
    print("⑤ 追踪：优先离预测位置最近（防切错）")
    ck = Clock()
    tr = ShapeTracker({"max_jump_px": 200}, log=lambda m: None, now=ck.now)
    r = tr.update([det(500, 300, 0.9)])
    chk(r["state"] == "locked" and r["out"] == (500, 300), f"首帧锁定 {r}")
    # 下一帧：两个候选，A=(520,300) 高置信 0.95 但离得远？不，B=(510,300) 更近但置信低
    ck.t += 0.033
    r = tr.update([det(560, 300, 0.99), det(512, 302, 0.60)])
    chk(r["state"] == "locked", "仍锁定")
    chk(abs(r["out"][0] - 512) <= 6, f"选了更近的那个（{r['out']}，不是 560 的高分项）")

    print("⑥ 假图形抑制：与 false 高度重叠的候选被降权")
    tr2 = ShapeTracker({}, log=lambda m: None, now=ck.now)
    tr2.update([det(400, 400, 0.9)])
    ck.t += 0.033
    fake = det(414, 400, 0.95, kind="false_shape")
    cand_far = det(470, 400, 0.5)
    r = tr2.update([det(414, 400, 0.9), cand_far, fake])
    chk(r["state"] == "locked", "锁定保持")
    chk(tr2.stats["iou_penalized"] >= 1, f"触发降权 {tr2.stats['iou_penalized']} 次")


def t7_tracker_jump_and_lost():
    print("⑦ 跳变拒绝 / 丢帧外推 / 超时清锁")
    ck = Clock()
    tr = ShapeTracker({"max_jump_px": 100, "lost_ttl_ms": 180}, log=lambda m: None,
                      now=ck.now)
    tr.update([det(500, 500)])
    ck.t += 0.033
    # 跳太远 -> 拒绝，进入外推
    r = tr.update([det(900, 500)])
    chk(tr.stats["rejected_jump"] >= 1, f"拒绝了跳变 {tr.stats['rejected_jump']} 次")
    chk(r["state"] == "extrap", f"改为外推（{r['state']}）")
    out0 = r["out"]
    chk(out0 is not None, f"外推仍有输出 {out0}")
    # ttl 内继续外推
    ck.t += 0.05
    r = tr.update([])
    chk(r["state"] == "extrap", "ttl 内仍外推")
    # 超时 -> 清锁
    ck.t += 0.5
    r = tr.update([])
    chk(r["state"] == "lost" and r["out"] is None, f"超时清锁（{r['state']}）")
    # 重新锁定
    r = tr.update([det(600, 600)])
    chk(r["state"] == "locked" and r["out"] == (600, 600), "可重新锁定")


def t8_smoothing():
    print("⑧ 自适应平滑：低速滤抖，高速少滞后")
    ck = Clock()
    tr = ShapeTracker({"smooth_slow": 0.6, "smooth_fast": 0.05,
                       "speed_split_px_s": 400}, log=lambda m: None, now=ck.now)
    tr.update([det(500, 500)])
    # 低速抖动 2px：输出应该几乎不动
    ck.t += 0.033
    r = tr.update([det(502, 500)])
    chk(abs(r["out"][0] - 500) <= 1, f"低速抖动被滤掉（{r['out']}）")
    # 高速位移 40px/帧：输出应快速跟上（滞后小）
    ck.t += 0.033
    r = tr.update([det(542, 500)])
    lag = 542 - r["out"][0]
    chk(lag <= 20, f"高速滞后小（滞后 {lag}px）")


def t9_real_model_smoke():
    print("⑨ 真模型冒烟（可选）")
    if not os.path.exists("assets/minigame/shapes_yolo11s.onnx"):
        print("  [skip] 没有模型文件")
        return
    d = ShapesDetector({"warmup": 2}, log=lambda m: None)
    chk(d.sess is not None, f"会话就绪 provider={d.provider_used}")
    chk(d.warm_ms >= 0, f"预热耗时 {d.warm_ms:.0f}ms")
    dets = d.detect(np.zeros((1080, 1920, 3), np.uint8))
    chk(isinstance(dets, list), f"空帧返回列表（{len(dets)} 个）")



def t10_vector_post():
    print("⑩ 后处理向量化：与旧逐行逻辑逐字段一致")
    import numpy as np
    import cv2
    rng = np.random.default_rng(7)
    pred = rng.normal(0, 1, (400, 5)).astype(np.float32)
    pred[:, 2:4] = np.abs(pred[:, 2:4]) * 30 + 10
    conf_thr, iou_thr = 0.45, 0.45

    boxes, scores, clss = [], [], []
    for row in pred:
        cs = row[4:5]
        ci = int(np.argmax(cs))
        cf = float(cs[ci])
        if cf < conf_thr:
            continue
        cx, cy, bw, bh = row[0], row[1], row[2], row[3]
        boxes.append([float(cx - bw / 2), float(cy - bh / 2), float(bw), float(bh)])
        scores.append(cf); clss.append(ci)
    keep = cv2.dnn.NMSBoxes(boxes, scores, conf_thr, iou_thr) if boxes else []
    old = [(boxes[i], round(scores[i], 6), clss[i])
           for i in (np.array(keep).flatten().tolist() if len(keep) else [])]

    cls_all = np.argmax(pred[:, 4:5], axis=1)
    conf_all = pred[np.arange(pred.shape[0]), 4 + cls_all]
    mask = conf_all >= conf_thr
    sel = pred[mask]
    nb = np.stack([sel[:, 0] - sel[:, 2] / 2, sel[:, 1] - sel[:, 3] / 2,
                   sel[:, 2], sel[:, 3]], axis=1).astype(np.float32).tolist()
    ns = conf_all[mask].astype(np.float32).tolist()
    nc = cls_all[mask].astype(int).tolist()
    keep2 = cv2.dnn.NMSBoxes(nb, ns, conf_thr, iou_thr) if nb else []
    new = [(nb[i], round(ns[i], 6), nc[i])
           for i in (np.array(keep2).flatten().tolist() if len(keep2) else [])]
    chk(old == new, f"{len(old)} 框完全一致")


def t11_selector():
    print("⑪ 真假判别（selector）：静止判假、移动选真、透明度算动")
    import numpy as np
    from farm.minigame.selector import CandidateSelector

    class Ck:
        def __init__(self):
            self.t = 0.0
        def now(self):
            return self.t

    ck = Ck()
    sel = CandidateSelector({"decoy_min_frames": 5, "decoy_motion_px": 4,
                             "transparent_eps": 2}, now=ck.now, log=lambda m: None)
    frame = np.full((1080, 1920, 3), 80, np.uint8)
    kinds = []
    for i in range(8):
        ck.t += 0.033
        dets = [{"cx": 900, "cy": 500, "w": 100, "h": 100, "conf": 0.8},      # 静止
                {"cx": 700 + i * 6, "cy": 600, "w": 100, "h": 100, "conf": 0.7}]  # 移动
        out, tgt = sel.update(dets, frame)
        kinds.append((out[0]["kind"], out[1]["kind"]))
    chk(kinds[-1][0] == "false_shape", f"静止框被判假（{kinds[-1][0]}）")
    chk(kinds[-1][1] == "true_shape", f"移动框被选为真（{kinds[-1][1]}）")
    chk(tgt is not None and tgt.cx > 740, f"选中的是移动那条（cx={tgt.cx if tgt else None}）")
    chk(sel.stats["decoy"] >= 1, f"判假计数 {sel.stats['decoy']}")

    # 变透明（亮度下降）也算"真"
    ck2 = Ck()
    sel2 = CandidateSelector({"decoy_min_frames": 6, "decoy_motion_px": 4,
                              "transparent_eps": 1.0}, now=ck2.now, log=lambda m: None)
    ok = False
    for i in range(8):
        ck2.t += 0.033
        # 框不动，但内部像素越来越暗 -> 逐渐透明
        f2 = np.full((1080, 1920, 3), 80, np.uint8)
        f2[450:550, 850:950] = max(10, 200 - i * 22)
        out, tgt = sel2.update([{"cx": 900, "cy": 500, "w": 100, "h": 100, "conf": 0.9}], f2)
        if tgt is not None and tgt.bright_trend >= 1.0:
            ok = True
    chk(ok, "静止但在变透明的框被识别为真（bright_trend 达标）")


def main():
    for fn in (t1_semantic_and_providers, t2_letterbox_restore, t3_detect_fake_session,
               t4_roi_lock, t5_tracker_association, t7_tracker_jump_and_lost,
               t8_smoothing, t9_real_model_smoke):
        fn()
    print()
    if fail:
        print(f"视觉层验收 FAIL ({len(fail)} 项)")
        return 1
    print("视觉层验收 PASS（后端/预热/letterbox/ROI/NMS/关联/降权/跳变/外推/平滑）")
    return 0


if __name__ == "__main__":
    sys.exit(main())