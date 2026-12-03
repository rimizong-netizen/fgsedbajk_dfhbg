# -*- coding: utf-8 -*-
"""YOLO 怪物检测 (onnxruntime) —— 用麦嘟嘟训练好的 best.onnx

模型实参 (2026-11-01 实测):
    input  images  (1,3,320,320) float32  0~1
    output output0 (1,10,2100)  = 4(bbox cx,cy,w,h) + 6 类
    类别   {0:'character', 1:'environment', 2:'item', 3:'mob', 4:'npc', 5:'ui'}
           (imgsz=320, stride=32, NMS 不在模型里 -> 我们自己 NMS)

**两个实测结论** (决定怎么喂帧):
  1. 必须 RGB (喂 BGR 直接 0 命中);
  2. 必须**拉伸**到 320x320, 不能 letterbox
     (letterbox: mob 最高分 0.18; 拉伸: 0.59)。
  3. 但整帧拉伸时怪只有 ~12px, 召回很低 (8 只), **2x2 分块**后 40 只 (去重后≈画面里的十几只)
     -> 默认 tiles=2 (4 次推理 ≈ 60ms), 兼顾召回与速度。

它只判"哪里有一只怪", 不判是哪种怪 —— 战斗/寻路只需要位置; 要分种类可叠模板 (engine=hybrid)。

接口与 MimiMobDetector 一致:
    .count / .threshold / .detect(frame) -> [{name,x,y,w,h,box,conf}] / .close()
    .center_coords = False  (返回左上角坐标, 与 MIMI 相同约定)
"""
from __future__ import annotations

import os
import sys

import numpy as np


class YoloMobDetector:
    """YOLOv8 onnx 推理 (只取 mob 类), 支持分块推理"""

    CLASS_NAMES = ("character", "environment", "item", "mob", "npc", "ui")
    MOB_CLASS = 3

    def __init__(self, model_path, conf=0.25, iou=0.45, imgsz=320,
                 max_det=32, tiles=2, overlap=0.12, persist=2,
                 min_w=40, max_w=220, min_h=20, max_h=130,
                 min_aspect=1.1, max_aspect=4.0,
                 exclude=None, exclude_margin=4,
                 verbose=True, **_ignored):
        import onnxruntime as ort
        if not model_path or not os.path.isfile(model_path):
            raise FileNotFoundError(f"YOLO 模型不存在: {model_path}")
        self.model_path = model_path
        self.conf = float(conf)
        self.iou = float(iou)
        self.imgsz = int(imgsz)
        self.max_det = int(max_det)
        self.tiles = max(1, int(tiles))
        self.overlap = float(overlap)
        # 时间确认: 0/1=关闭; 2 = 新框要连续 2 帧在同一位置附近才上报
        self.persist = max(0, int(persist))
        # 尺寸/长宽比合理性 (1080p 下 mob 约 60~200 x 25~110)
        self.min_w, self.max_w = int(min_w), int(max_w)
        self.min_h, self.max_h = int(min_h), int(max_h)
        self.min_aspect = float(min_aspect)
        self.max_aspect = float(max_aspect)
        # 不报框的区域 (小地图/血条/HUD): [(x1,y1,x2,y2), ...]
        # 不排除的话 YOLO 会把小地图黄点、UI 图标认成 mob —— 这是实测误报来源
        _pad = int(exclude_margin or 0)
        self.exclude = []
        for r in (exclude or []):
            try:
                x1, y1, x2, y2 = [int(v) for v in r]
            except Exception:  # noqa: BLE001
                continue
            self.exclude.append((x1 - _pad, y1 - _pad, x2 + _pad, y2 + _pad))
        self._hist = []                 # 上一帧的框中心 [(x, y)]
        self.threshold = self.conf
        self.center_coords = False
        self.count = 1                 # 1 = "一类怪"; 只用于日志/兼容
        self.loaded_dirs = [("yolo", 1)]
        self._closed = False
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(
            model_path, sess_options=opts,
            providers=["CPUExecutionProvider"])
        self._in = self._sess.get_inputs()[0].name
        if verbose:
            print(f"[yolo] 模型 {os.path.basename(model_path)} "
                  f"imgsz={self.imgsz} conf={self.conf:.2f} iou={self.iou:.2f} "
                  f"分块={self.tiles}x{self.tiles} 类={list(self.CLASS_NAMES)}")

    # ---------------------------------------------------------------- 内部
    def _infer(self, img):
        """-> (n,6) [cx,cy,w,h,mob_score] (imgsz 空间)"""
        import cv2
        # INTER_AREA: 1920->320 是大比例下采样, 比 LINEAR 峰值更高更干净
        c = cv2.resize(img, (self.imgsz, self.imgsz),
                       interpolation=cv2.INTER_AREA)
        x = c[:, :, ::-1]                                  # BGR -> RGB (必须)
        blob = np.ascontiguousarray(
            (x.astype(np.float32) / 255.0).transpose(2, 0, 1)[None])
        out = self._sess.run(None, {self._in: blob})[0][0].T   # (2100,10)
        if out.shape[1] < 5 or self.MOB_CLASS >= out.shape[1] - 4:
            return np.zeros((0, 5), np.float32)
        sc = out[:, 4 + self.MOB_CLASS]
        keep = sc >= self.conf
        if not keep.any():
            return np.zeros((0, 5), np.float32)
        return np.concatenate([out[keep, :4], sc[keep, None]], axis=1)

    def _tile_boxes(self, frame):
        """按分块推理 -> 原图坐标 [x1,y1,x2,y2,score] 列表"""
        import cv2
        H, W = frame.shape[:2]
        rects, scores = [], []
        n = self.tiles
        if n == 1:
            spans = [(0, W, 0, H)]
        else:
            ov = self.overlap
            tw, th = W / float(n), H / float(n)
            spans = []
            for i in range(n):
                for j in range(n):
                    x0 = max(0, int(j * tw - tw * ov))
                    y0 = max(0, int(i * th - th * ov))
                    x1 = min(W, int((j + 1) * tw + tw * ov))
                    y1 = min(H, int((i + 1) * th + th * ov))
                    spans.append((x0, x1, y0, y1))
        for x0, x1, y0, y1 in spans:
            sub = frame[y0:y1, x0:x1]
            if sub.size == 0:
                continue
            sw, sh = x1 - x0, y1 - y0
            res = self._infer(sub)
            for cx, cy, bw, bh, sc in res:
                bx = (cx - bw / 2) * sw / self.imgsz + x0
                by = (cy - bh / 2) * sh / self.imgsz + y0
                rects.append([float(bx), float(by),
                              float(bw * sw / self.imgsz),
                              float(bh * sh / self.imgsz)])
                scores.append(float(sc))
        return rects, scores

    # ---------------------------------------------------------------- detect
    def detect(self, frame):
        if frame is None or self._closed:
            return []
        import cv2
        H, W = frame.shape[:2]
        rects, scores = self._tile_boxes(frame[:, :, :3])
        if not rects:
            return []
        # ⚠ 不能用 cv2.dnn.NMSBoxes(IoU): 这个模型给的框比怪本身大一圈
        # (实测 110x50 框 / 相邻怪只隔 ~100px), IoU 0.45 会把**相邻的怪**合并掉
        # (40 个原始框 -> 只剩 5 只)。改成中心距去重: 距离小于半个框高才算重复。
        _ord = sorted(range(len(rects)), key=lambda k: -scores[k])
        kept = []
        for k in _ord:
            r = rects[k]
            cx, cy = r[0] + r[2] / 2.0, r[1] + r[3] / 2.0
            _rad = max(8.0, 0.5 * min(r[2], r[3]))
            dup = False
            for kk in kept:
                r2 = rects[kk]
                d2 = ((cx - (r2[0] + r2[2] / 2.0)) ** 2
                      + (cy - (r2[1] + r2[3] / 2.0)) ** 2)
                if d2 < _rad * _rad:
                    dup = True
                    break
            if not dup:
                kept.append(k)
            if len(kept) >= self.max_det:
                break
        dets = []
        for i in kept:
            x, y, w, h = [int(round(v)) for v in rects[i]]
            # --- 尺寸/长宽比合理性: 明显不是怪框的 (太扁/太方/太大) 直接丢 ---
            if not (self.min_w <= w <= self.max_w):
                continue
            if not (self.min_h <= h <= self.max_h):
                continue
            _ar = w / float(max(1, h))
            if not (self.min_aspect <= _ar <= self.max_aspect):
                continue
            if self._in_exclude(x, y, w, h):
                continue
            x = max(0, min(W - 2, x))
            y = max(0, min(H - 2, y))
            w = max(2, min(W - x, w))
            h = max(2, min(H - y, h))
            dets.append({"name": "mob", "x": x, "y": y, "w": w, "h": h,
                         "box": (x, y, w, h), "conf": float(scores[i])})
        dets.sort(key=lambda d: -d["conf"])
        dets = dets[:self.max_det]
        if self.persist >= 2:
            dets = self._confirm(dets)
        return dets

    def _confirm(self, dets):
        """时间确认: 与上一帧框中心距离 < 40px 视为"同一只还在", 连续达标才上报。

        误报 (地形/木牌/伤害数字) 是**闪的**; 真怪会持续存在。
        关掉: conf 里 yolo_persist=0/1。
        """
        import time
        now = time.monotonic()
        gap = now - getattr(self, "_last_t", 0.0)
        self._last_t = now
        prev = [] if gap > 0.2 else self._hist
        out, cur = [], []
        for d in dets:
            cx = d["x"] + d["w"] / 2.0
            cy = d["y"] + d["h"] / 2.0
            cur.append((cx, cy))
            seen = any((cx - px) ** 2 + (cy - py) ** 2 <= 40.0 ** 2 for px, py in prev)
            d = dict(d)
            d["seen_before"] = bool(seen)
            if seen or gap > 0.2:
                out.append(d)
            else:
                # 新奇框: 先不报 (下一帧还在才报)
                continue
        self._hist = cur
        return out

    def _in_exclude(self, x, y, w, h) -> bool:
        """框中心落在排除区里 -> 丢 (与 MIMI 的 _in_exclude 同语义)"""
        if not self.exclude:
            return False
        cx, cy = x + w / 2.0, y + h / 2.0
        for x1, y1, x2, y2 in self.exclude:
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                return True
        return False

    def close(self):
        self._closed = True
        self._sess = None

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def find_model(root="weights"):
    """找权重: 环境变量 KINGSMAN_YOLO -> weights/best.onnx -> app/weights/best.onnx"""
    env = os.environ.get("KINGSMAN_YOLO")
    if env and os.path.isfile(env):
        return env
    cands = [os.path.join(root, "best.onnx"), "best.onnx",
             os.path.join("app", "weights", "best.onnx"),
             # 打包成单文件时 datas 解包到 _MEIPASS
             os.path.join(getattr(sys, "_MEIPASS", ""), "weights", "best.onnx"),
             os.path.join(getattr(sys, "_MEIPASS", ""), "weights", "best.onnx")]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ""
