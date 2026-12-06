"""ONNX 推理引擎封装（ShapesDetector）

要点（对齐需求）
  · 后端优先级：DmlExecutionProvider → CUDAExecutionProvider → CPU（失败回退并告警）
  · 预热：初始化后跑 2~3 次空白张量，避免进小游戏首帧卡几百毫秒
  · 动态 ROI：首帧全图/大中心区检测到 game_panel 后，锁定并外扩 padding，后续只裁 ROI
  · 预处理：letterbox 等比缩放 + 灰边（114），推理后坐标精确还原到原始帧
  · 后处理：conf 过滤 + NMS，输出结构化列表并区分 true_shape / false_shape / game_panel
"""

import os
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "model": "assets/minigame/shapes_yolo11s.onnx",
    "imgsz": [512, 768],              # [H, W]
    "conf": 0.45,
    "iou": 0.45,
    "max_det": 16,
    "providers": ["dml", "cuda", "cpu"],
    "warmup": 3,
    "roi_pad": 20,
    "roi_lock": True,
    "panel_roi": [0, 0, 0, 0],        # 首帧搜索 game_panel 的区域；0=全屏
    "pad_value": 114,
}

# 类别名 → 语义
_TRUE_KEYS = ("true", "real", "genuine", "target", "camo", "shape")
_FALSE_KEYS = ("false", "fake", "decoy", "bait", "dummy")
_PANEL_KEYS = ("panel", "dialog", "popup", "frame", "border", "window")


_FALSE_KEYS = ("false", "fake", "noise", "distract", "ordinary")
_TRUE_KEYS = ("true", "real", "target", "makeup", "camo")
def _semantic(name: str) -> str:
    n = str(name).lower()
    if any(k in n for k in _PANEL_KEYS):
        return "game_panel"
    if any(k in n for k in _FALSE_KEYS):
        return "false_shape"
    if any(k in n for k in _TRUE_KEYS):
        return "true_shape"
    return "unknown"


class ShapesDetector:
    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.cfg = c
        self.conf = float(c.get("conf") or 0.45)
        self.iou = float(c.get("iou") or 0.45)
        self.max_det = int(c.get("max_det") or 16)
        self.pad_value = int(c.get("pad_value") or 114)
        h, w = c.get("imgsz") or [512, 768]
        self.in_h, self.in_w = int(h), int(w)
        self.roi_pad = int(c.get("roi_pad") or 0)
        self.roi_lock = bool(c.get("roi_lock", True))
        self.panel_roi = list(c.get("panel_roi") or [0, 0, 0, 0])
        self.sess = None
        self.provider_used = ""
        self.warm_ms = 0.0
        self.roi = None                   # (x, y, w, h) 锁定后的搜索区
        self.classmap = {}
        self.names = {}
        path = str(c.get("model") or DEFAULTS["model"])
        if not os.path.isabs(path):
            path = os.path.join(ROOT, path)
        self.model_path = path
        if not os.path.exists(path):
            self.log(f"[det] ⚠ 模型不存在: {path}")
            return
        self._create_session(c.get("providers") or DEFAULTS["providers"])
        if self.sess is not None:
            self._warmup(int(c.get("warmup") or 3))

    # ------------------------------------------------------------------
    def _pick_providers(self, wanted):
        import onnxruntime as ort
        avail = set(ort.get_available_providers())
        table = {"dml": "DmlExecutionProvider",
                 "cuda": "CUDAExecutionProvider",
                 "cpu": "CPUExecutionProvider"}
        out = []
        for w in wanted:
            p = table.get(str(w).lower())
            if p and p in avail and p not in out:
                out.append(p)
        if "CPUExecutionProvider" in avail and "CPUExecutionProvider" not in out:
            out.append("CPUExecutionProvider")     # 永远兜底在最后
        return out or list(avail)

    def _create_session(self, wanted):
        try:
            import onnxruntime as ort
        except Exception as e:                     # noqa: BLE001
            self.log(f"[det] ⚠ 没装 onnxruntime: {e!r}")
            return
        providers = self._pick_providers(wanted)
        try:
            so = ort.SessionOptions()
            so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
            # ---- 选卡：显式 device_id 优先；否则自动挑"非虚拟 + 显存最大"----
            dev_id = int(self.cfg.get("device_id") or 0)
            want_dml = bool(providers) and providers[0] == "DmlExecutionProvider"
            self.adapter_name = ""
            if want_dml:
                try:
                    from farm.minigame.backend import best_device
                    dev = best_device()
                    if dev is not None and dev.get("id") != "cpu":
                        if not dev_id or not self.cfg.get("device_id"):
                            dev_id = int(dev.get("device_id") or 0)
                        self.adapter_name = str(dev.get("name") or "")
                        self.log(f"[det] 选择显卡：device_id={dev_id} "
                                 f"{self.adapter_name} ({dev.get('vram_gb')}GB"
                                 f"{'，虚拟显示已跳过' if dev.get('virtual') else ''})")
                    else:
                        self.log("[det] ⚠ 未找到可用的硬件 GPU，改用 CPU")
                        providers = ["CPUExecutionProvider"]
                        want_dml = False
                except Exception as e:              # noqa: BLE001
                    self.log(f"[det] ⚠ 选卡失败（用默认 device_id={dev_id}）: {e!r}")
            made = None
            if want_dml and dev_id:
                try:
                    made = ort.InferenceSession(
                        self.model_path, so, providers=providers,
                        provider_options=[{"device_id": dev_id}]
                        + [{} for _ in providers[1:]])
                    if "Dml" not in made.get_providers()[0]:
                        made = None            # 被静默降级 -> 走默认设备
                        self.log(f"[det] ⚠ DML device_id={dev_id} 被降级，改用默认设备")
                except Exception as e:         # noqa: BLE001
                    self.log(f"[det] ⚠ DML device_id={dev_id} 建会话失败: {e!r}")
                    made = None
            if made is None:
                made = ort.InferenceSession(self.model_path, so, providers=providers)
            self.sess = made
            try:
                _inp = self.sess.get_inputs()[0]
                self._in_name = _inp.name
                self._in_type = str(_inp.type or "tensor(float)")
            except Exception:                      # noqa: BLE001
                self._in_name, self._in_type = None, "tensor(float)"
            self.provider_used = self.sess.get_providers()[0]
            meta = self.sess.get_modelmeta().custom_metadata_map or {}
            nm = meta.get("names") or {}
            if isinstance(nm, str):
                try:
                    import ast
                    nm = ast.literal_eval(nm)
                except Exception:                  # noqa: BLE001
                    nm = {}
            self.names = nm if isinstance(nm, dict) else {}
            self.classmap = {int(k): _semantic(v) for k, v in self.names.items()}
            self.log(f"[det] 模型就绪 {os.path.basename(self.model_path)} "
                     f"provider={self.provider_used}"
                     + (f"(device_id={dev_id})" if want_dml else "")
                     + (f" 显卡={self.adapter_name}" if getattr(self, "adapter_name", "") else "")
                     + f" imgsz={self.in_w}x{self.in_h} 类别={self.names}")
            if self.provider_used == "CPUExecutionProvider" and \
                    any(str(w).lower() in ("dml", "cuda") for w in wanted):
                self.log("[det] ⚠ 未能启用 GPU（DML/CUDA），已回退 CPU —— "
                         "帧率会低，建议装 onnxruntime-directml")
        except Exception as e:                     # noqa: BLE001
            self.sess = None
            self.log(f"[det] ⚠ 会话创建失败: {e!r}")

    def _warmup(self, n: int) -> None:
        if self.sess is None or n <= 0:
            return
        try:
            dtype = np.float16 if "float16" in getattr(self, "_in_type", "") else np.float32
            x = np.zeros((1, 3, self.in_h, self.in_w), dtype)
            self._in_name = self.sess.get_inputs()[0].name
            self._in_type = str(self.sess.get_inputs()[0].type or "tensor(float)")
            name = self._in_name
            t0 = time.monotonic()
            for _ in range(max(1, n)):
                self.sess.run(None, {name: x})
            self.warm_ms = (time.monotonic() - t0) * 1000.0
            self.log(f"[det] 预热 {n} 次完成，用时 {self.warm_ms:.0f}ms")
        except Exception as e:                     # noqa: BLE001
            self.log(f"[det] ⚠ 预热失败（忽略）: {e!r}")

    # ------------------------------------------------------------------
    def reset_roi(self) -> None:
        self.roi = None

    def _search_roi(self, frame):
        """返回 (x, y, w, h)：锁定就返回锁定区，否则用 panel_roi/全图"""
        h, w = frame.shape[:2]
        if self.roi is not None:
            return self.roi
        x, y, rw, rh = [int(v) for v in (self.panel_roi + [0, 0, 0, 0])[:4]]
        if rw <= 0 or rh <= 0:
            return 0, 0, w, h
        x = max(0, min(x, w - 1))
        y = max(0, min(y, h - 1))
        return x, y, max(1, min(rw, w - x)), max(1, min(rh, h - y))

    def _letterbox(self, img):
        h, w = img.shape[:2]
        r = min(self.in_w / w, self.in_h / h)
        nw, nh = max(1, int(round(w * r))), max(1, int(round(h * r)))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.in_h, self.in_w, 3), self.pad_value, np.uint8)
        dw, dh = (self.in_w - nw) // 2, (self.in_h - nh) // 2
        canvas[dh:dh + nh, dw:dw + nw] = resized
        return canvas, r, dw, dh

    def detect(self, frame):
        """-> list of {kind, cls, conf, x, y, w, h, cx, cy}（坐标=原始帧）"""
        if self.sess is None or frame is None:
            return []
        rx, ry, rw, rh = self._search_roi(frame)
        crop = frame[ry:ry + rh, rx:rx + rw]
        lb, r, dw, dh = self._letterbox(crop)
        x = lb[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        dtype = np.float16 if "float16" in getattr(self, "_in_type", "") else np.float32
        x = x.astype(dtype)
        name = getattr(self, "_in_name", None) or self.sess.get_inputs()[0].name
        y = self.sess.run(None, {name: x})[0]
        if y.dtype == np.float16:
            y = y.astype(np.float32)
        pred = y[0].T                                                    # (N, 4+nc)
        if pred.size == 0:
            return []
        nc = pred.shape[1] - 4
        # ---- 向量化：一次算完 argmax/置信度，再布尔索引过滤 ----
        if nc > 0:
            cls_all = np.argmax(pred[:, 4:4 + nc], axis=1)
            conf_all = pred[np.arange(pred.shape[0]), 4 + cls_all]
        else:
            cls_all = np.zeros(pred.shape[0], dtype=np.int64)
            conf_all = pred[:, 4]
        keep_mask = conf_all >= self.conf
        if not bool(keep_mask.any()):
            return []
        sel = pred[keep_mask]
        cxv, cyv, bwv, bhv = sel[:, 0], sel[:, 1], sel[:, 2], sel[:, 3]
        boxes = np.stack([cxv - bwv / 2.0, cyv - bhv / 2.0, bwv, bhv], axis=1)
        boxes = boxes.astype(np.float32).tolist()
        scores = conf_all[keep_mask].astype(np.float32).tolist()
        clss = cls_all[keep_mask].astype(int).tolist()
        keep = cv2.dnn.NMSBoxes(boxes, scores, self.conf, self.iou)
        out = []
        for i in np.array(keep).flatten().tolist() if len(keep) else []:
            bx, by, bw, bh = boxes[i]
            ox = (bx - dw) / r + rx
            oy = (by - dh) / r + ry
            ow, oh = bw / r, bh / r
            kind = self.classmap.get(clss[i], "true_shape")     # 单类别模型默认真图形
            out.append({"kind": kind, "cls": clss[i], "conf": float(scores[i]),
                        "x": int(round(ox)), "y": int(round(oy)),
                        "w": int(round(ow)), "h": int(round(oh)),
                        "cx": int(round(ox + ow / 2)), "cy": int(round(oy + oh / 2))})
            if len(out) >= self.max_det:
                break
        if self.roi_lock and self.roi is None:
            panel = next((d for d in out if d["kind"] == "game_panel"), None)
            if panel is not None:
                self._lock_roi(panel, frame.shape)
        return out

    def _lock_roi(self, panel, shape):
        h, w = shape[:2]
        p = self.roi_pad
        x = max(0, panel["x"] - p)
        y = max(0, panel["y"] - p)
        rw = min(w - x, panel["w"] + 2 * p)
        rh = min(h - y, panel["h"] + 2 * p)
        if rw < 64 or rh < 64:
            return
        self.roi = (x, y, rw, rh)
        self.log(f"[det] 锁定 game_panel ROI = ({x},{y},{rw},{rh})（外扩 {p}px），后续只裁这块")