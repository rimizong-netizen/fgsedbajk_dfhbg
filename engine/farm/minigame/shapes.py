"""过测谎：内置版（复刻 UnifiedMonitor 的 shapes 小游戏控制）

逆向结论（证据链）
  · UnifiedMonitorCore.exe = Nuitka 编译的 Python 3.12（native x64，无 .NET/PYZ/asar）
  · 模型 *.mxdm = "MXDM-v1-AES-256-GCM" 加密容器 → 运行时解密成 ONNX 放进进程堆
  · 从 UnifiedMonitorCore 内存雕出明文模型 36.44MB：
        producer = pytorch 2.6.0, ir_version 8
        task = detect, imgsz = [512, 768], 1 个类别: 0 = camo_target
        输出 output0 = (1, 5, 8064) = 4 bbox + 1 类别置信度
  本模块就是这套推理 + 目标点选择 + 用 KINGSMAN 的 abs_snap/click 落地的实现。
"""
import os
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "enabled": False,
    "model": "assets/minigame/shapes_yolo11s.onnx",
    "imgsz": [512, 768],              # [H, W]
    "conf": 0.35,
    "iou": 0.45,
    "max_det": 8,
    "target_class": 0,                # 0 = camo_target
    "aim_mode": "center",             # center | top | left | right
    "aim_offset": [0, 0],
    "poll_ms": 40,
    "follow_hz": 25,
    "deadband_px": 3,
    "click_enabled": False,
    "phase_templates": [
        "assets/lie/lieDetector__gameEffect__start__0.png",
        "assets/lie/lieDetector__gameEffect__ready__2.png",
    ],
    "phase_threshold": 0.80,
    "phase_roi": [0, 0, 0, 0],
}


class ShapesModel:
    """YOLO11 推理封装（letterbox + 解码 + NMS）"""

    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.conf = float(c.get("conf") or 0.35)
        self.iou = float(c.get("iou") or 0.45)
        self.max_det = int(c.get("max_det") or 8)
        self.target_class = int(c.get("target_class") or 0)
        h, w = c.get("imgsz") or [512, 768]
        self.in_h, self.in_w = int(h), int(w)
        self.sess = None
        path = str(c.get("model") or DEFAULTS["model"])
        if not os.path.isabs(path):
            path = os.path.join(ROOT, path)
        self.model_path = path
        self.names = {}
        if not os.path.exists(path):
            self.log(f"[lie] ⚠ 模型不存在: {path}")
            return
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
            self.sess = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
            self.in_name = self.sess.get_inputs()[0].name
            meta = self.sess.get_modelmeta().custom_metadata_map or {}
            nm = meta.get("names") or {}
            if isinstance(nm, str):                # ultralytics 存成 "{0: 'x'}" 字符串
                try:
                    import ast as _ast
                    nm = _ast.literal_eval(nm)
                except Exception:                  # noqa: BLE001
                    nm = {}
            self.names = nm if isinstance(nm, dict) else {}
            self.log(f"[lie] 模型就绪 {os.path.basename(path)} "
                     f"imgsz={self.in_w}x{self.in_h} 类别={self.names}")
        except Exception as e:                     # noqa: BLE001
            self.log(f"[lie] ⚠ 模型加载失败: {e!r}")

    # ------------------------------------------------------------------
    def _letterbox(self, frame):
        """等比缩放到 (in_w, in_h) 并记录还原参数"""
        fh, fw = frame.shape[:2]
        r = min(self.in_w / fw, self.in_h / fh)
        nw, nh = int(round(fw * r)), int(round(fh * r))
        resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.in_h, self.in_w, 3), 114, np.uint8)
        dw, dh = (self.in_w - nw) // 2, (self.in_h - nh) // 2
        canvas[dh:dh + nh, dw:dw + nw] = resized
        return canvas, r, dw, dh

    def detect(self, frame):
        """返回 [dict(x, y, w, h, conf, cls)]，坐标为原始帧像素"""
        if self.sess is None or frame is None:
            return []
        lb, r, dw, dh = self._letterbox(frame)
        x = lb[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.sess.run(None, {self.in_name: x})[0]        # (1, 5, N)
        pred = out[0].T                                        # (N, 5)
        conf = pred[:, 4]
        keep = conf >= self.conf
        if not keep.any():
            return []
        pred = pred[keep]
        cx, cy, bw, bh = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
        boxes = np.stack([cx - bw / 2, cy - bh / 2, bw, bh], axis=1).tolist()
        scores = conf[keep].tolist()
        idxs = cv2.dnn.NMSBoxes(boxes, scores, self.conf, self.iou)
        res = []
        for i in (np.array(idxs).flatten().tolist() if len(idxs) else []):
            bx, by, bwd, bht = boxes[i]
            # 还原到原图
            ox = (bx - dw) / r
            oy = (by - dh) / r
            ow = bwd / r
            oh = bht / r
            res.append({"x": int(round(ox)), "y": int(round(oy)),
                        "w": int(round(ow)), "h": int(round(oh)),
                        "cx": int(round(ox + ow / 2)), "cy": int(round(oy + oh / 2)),
                        "conf": float(scores[i]), "cls": int(self.target_class)})
            if len(res) >= self.max_det:
                break
        return res


def pick_aim(det, mode="center", offset=(0, 0)):
    """按 aim_mode 从检测框取瞄准点（屏幕坐标 = 帧坐标）"""
    x, y, w, h = det["x"], det["y"], det["w"], det["h"]
    if mode == "top":
        ax, ay = x + w // 2, y + max(2, h // 8)
    elif mode == "left":
        ax, ay = x + max(2, w // 8), y + h // 2
    elif mode == "right":
        ax, ay = x + w - max(2, w // 8), y + h // 2
    else:
        ax, ay = x + w // 2, y + h // 2
    return int(ax + offset[0]), int(ay + offset[1])


class PhaseDetector:
    """用 UM 的阶段模板判"测谎是否在进行"（模板匹配，阈值可配）"""

    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.thr = float(c.get("phase_threshold") or 0.8)
        self.roi = list(c.get("phase_roi") or [0, 0, 0, 0])
        self.tpls = []
        for p in (c.get("phase_templates") or []):
            fp = p if os.path.isabs(p) else os.path.join(ROOT, p)
            img = cv2.imread(fp, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                self.tpls.append((os.path.basename(fp), img))
        if not self.tpls:
            self.log("[lie] ⚠ 阶段模板缺失（不影响目标点识别，只影响自动开关）")

    def score(self, frame):
        if frame is None or not self.tpls:
            return 0.0
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, w, h = [int(v) for v in (self.roi + [0, 0, 0, 0])[:4]]
        sub = g[y:y + h, x:x + w] if w > 0 and h > 0 else g
        best = 0.0
        for _, t in self.tpls:
            if t.shape[0] > sub.shape[0] or t.shape[1] > sub.shape[1]:
                continue
            r = cv2.matchTemplate(sub, t, cv2.TM_CCOEFF_NORMED)
            best = max(best, float(cv2.minMaxLoc(r)[1]))
        return best

    def active(self, frame):
        return self.score(frame) >= self.thr


class LieEngine:
    """过测谎主循环：帧 -> 检测 -> 瞄准点 -> abs_snap；可选点击"""

    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.cfg = c
        self.log = log
        self.model = ShapesModel(c, log=log)
        self.phase = PhaseDetector(c, log=log)
        self.aim_mode = str(c.get("aim_mode") or "center")
        self.aim_offset = tuple(c.get("aim_offset") or [0, 0])
        self.deadband = int(c.get("deadband_px") or 3)
        self.poll_ms = max(10, int(c.get("poll_ms") or 40))
        self.click_enabled = bool(c.get("click_enabled"))
        self.stats = {"frames": 0, "hits": 0, "moves": 0, "clicks": 0,
                      "phase_skip": 0, "errors": 0}

    # ------------------------------------------------------------------
    def step(self, frame, pointer, respect_phase=True):
        """处理一帧；返回 dict(det, aim, moved)"""
        out = {"det": None, "aim": None, "moved": False}
        if frame is None or self.model.sess is None:
            return out
        if self.model is None:
            return out
        try:
            self.stats["frames"] += 1
            if respect_phase and not self.phase.active(frame):
                self.stats["phase_skip"] += 1
                out["phase"] = 0.0
                return out
            dets = self.model.detect(frame)
            if not dets:
                return out
            self.stats["hits"] += 1
            det = max(dets, key=lambda d: d["conf"])
            ax, ay = pick_aim(det, self.aim_mode, self.aim_offset)
            out.update(det=det, aim=(ax, ay))
            if pointer is None:
                return out
            sw = int(getattr(getattr(pointer, "inj", None), "screen_w", 1920) or 1920)
            sh = int(getattr(getattr(pointer, "inj", None), "screen_h", 1080) or 1080)
            if not (0 <= ax < sw and 0 <= ay < sh):
                self.stats["errors"] += 1
                return out
            # 死区：与上一帧目标差太小就不动
            last = getattr(self, "_last_aim", None)
            if last and abs(last[0] - ax) <= self.deadband and abs(last[1] - ay) <= self.deadband:
                return out
            self._last_aim = (ax, ay)
            fn = getattr(pointer, "absolute_frame", None)
            if fn is not None:
                fn(ax, ay)
                self.stats["moves"] += 1
                out["moved"] = True
            if self.click_enabled:
                ch = getattr(pointer, "click_here", None)
                if ch is not None:
                    ch()
                    self.stats["clicks"] += 1
        except Exception as e:                     # noqa: BLE001
            self.stats["errors"] += 1
            self.log(f"[lie] step 异常: {e!r}")
        return out