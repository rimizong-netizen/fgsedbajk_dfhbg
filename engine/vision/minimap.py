"""地图身份门禁: 小地图 ROI 模板匹配 (借鉴麦嘟嘟"地图匹配"启动保护)

设计要点 (2026-10-08):
- 坐标: rois.yaml 的 minimap 是相对窗口外框的; 锚点 locate(x, y) 即窗口原点
  (与 Extractor.roi_px 同一变换, decision.bar_fill 已验证该约定)
- 指标: TM_CCOEFF_NORMED, 对整体亮度/对比度漂移不敏感; 同一张小地图的静态
  结构(地形轮廓)主导响应 -> 分数高; 换图/窗口错位 -> 结构不同 -> 分数骤降
- 语义: 低于阈值 = 当前画面与模板不是同一张图 -> fail-safe 只暂停注入, 不闯
- 模板: vision/templates/minimap_gate.png, 由 UI 感知页"设为模板"或
  tools/test_vision_upgrades.py --seed 播种; 无模板 = 门禁静默跳过
"""
import os

import cv2
from core.imgio import imread_u, imwrite_u
import yaml


class MapGate:
    def __init__(self, cfg: dict = None, rois_path: str = "config/rois.yaml"):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.enforce = bool(cfg.get("enforce", False))
        self.thr = float(cfg.get("threshold", 0.8))
        self.path = str(cfg.get("template") or "vision/templates/minimap_gate.png")
        self.rois_cfg = None
        try:
            with open(rois_path, encoding="utf-8") as f:
                self.rois_cfg = yaml.safe_load(f)
        except Exception:
            pass
        self._tpl = None
        self._size_warned = False
        self._load()

    def _load(self) -> None:
        self._tpl = None
        if os.path.exists(self.path):
            img = imread_u(self.path, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                self._tpl = img

    @property
    def exists(self) -> bool:
        return self._tpl is not None

    def _crop(self, frame, decision):
        """-> 灰度 ROI 或 None (无锚点/越界)"""
        if decision.box is None or self.rois_cfg is None:
            return None
        x, y, _, _ = decision.box
        wx, wy, w, h = decision.ext.roi_px("minimap", x, y)
        fh, fw = frame.shape[:2]
        if wx < 0 or wy < 0 or wx + w > fw or wy + h > fh:
            return None
        return cv2.cvtColor(frame[wy:wy + h, wx:wx + w], cv2.COLOR_BGR2GRAY)

    def score(self, frame, decision) -> float:
        """-> 0..1; 无模板/无锚点/越界 -> -1.0 (调用方按 < thr 判不匹配)"""
        if not self.exists:
            return -1.0
        crop = self._crop(frame, decision)
        if crop is None:
            return -1.0
        # 尺寸不一致 (ROI/模板来自不同分辨率或框选) -> 缩放裁剪到模板尺寸再匹配,
        # 否则模板比裁剪大直接判 -1, 导致恒 MAP_MISMATCH
        if crop.shape[:2] != self._tpl.shape[:2]:
            # 最常见原因: 重标了小地图 ROI 但没重新播种门禁 -> 分数虚低 -> 恒 MAP_MISMATCH
            # -> 暂停注入 -> 实机看着像"原地不动"。这条日志把这种哑巴故障说清楚。
            if not self._size_warned:
                self._size_warned = True
                print(f"[map] 门禁模板 {self._tpl.shape[1]}x{self._tpl.shape[0]} 与当前小地图 "
                      f"{crop.shape[1]}x{crop.shape[0]} 尺寸不符 — 匹配分会偏低; "
                      f"若持续 MAP_MISMATCH, 到感知页「> 从当前画面设为模板」重新播种")
            crop = cv2.resize(crop, (self._tpl.shape[1], self._tpl.shape[0]),
                              interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(crop, self._tpl, cv2.TM_CCOEFF_NORMED)
        return float(res.max())

    def seed(self, frame, decision) -> bool:
        """把当前帧的小地图 ROI 存为模板并即时生效"""
        crop = self._crop(frame, decision)
        if crop is None:
            return False
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        if not imwrite_u(self.path, crop):
            return False
        self._load()
        return True
