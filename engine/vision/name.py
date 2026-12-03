"""角色名字定位 (M6b): 手动框选名字模板 -> TM 匹配 -> 角色参考点

设计要点 (借鉴麦嘟嘟教程"第一步: 截取角色名字"):
- 名字是高对比小文本 (~100x18px): 全分辨率 TM_CCOEFF_NORMED, OpenCV 走
  FFT 相关, 1080p 单次 ~10-30ms -> 跑在怪物扫描同节奏 (默认 5Hz) 预算内
- 角色位置 = 名字中心 + offset_y: 游戏名字默认在头顶 -> 角色中心在名字
  下方 (offset_y 为正); 偏移量 UI 可调, 预览画 py 线目视校准
- 消费: 转身判定的高度带/水平参考从"画面中心近似"升级为真实角色位置;
  名字连续丢失 -> 自动回退画面中心 (fail-safe, 行为不劣化)
- 无模板/模板过小 -> bool()=False, locate() 直接 None, 上层静默跳过
"""
import os

import cv2
from core.imgio import imread_u


class NameTagDetector:
    def __init__(self, path: str, conf: float = 0.75):
        self.path = path
        self.conf = float(conf)
        self.tmpl = None
        self._last = None            # 上次命中(左上角) -> 就近优先, 防误配+提速
        if os.path.isfile(path):
            img = imread_u(path, cv2.IMREAD_GRAYSCALE)
            # 框选误操作(过小的框)没有区分度 -> 拒载
            if img is not None and min(img.shape[:2]) >= 6:
                self.tmpl = img

    def __bool__(self) -> bool:
        return self.tmpl is not None

    def locate(self, frame) -> dict | None:
        """-> {x, y, w, h, conf} 帧绝对坐标; 未命中/模板不可用 -> None"""
        if self.tmpl is None:
            return None
        h, w = frame.shape[:2]
        th, tw = self.tmpl.shape[:2]
        if h < th or w < tw:
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        # 就近优先: 上次位置附近找 (快 + 不易误配到别处); 窗口够大 -> 少触发全图
        if self._last is not None:
            pad = 200
            x0 = max(0, self._last[0] - pad)
            y0 = max(0, self._last[1] - pad)
            x1 = min(w, self._last[0] + tw + pad)
            y1 = min(h, self._last[1] + th + pad)
            if x1 - x0 >= tw and y1 - y0 >= th:
                res = cv2.matchTemplate(gray[y0:y1, x0:x1], self.tmpl,
                                        cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(res)
                if mx >= self.conf:
                    loc = (x0 + loc[0], y0 + loc[1])
                    self._last = loc
                    return {"x": loc[0], "y": loc[1], "w": tw, "h": th,
                            "conf": round(float(mx), 3)}
        res = cv2.matchTemplate(gray, self.tmpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        if mx < self.conf:
            return None
        self._last = loc
        return {"x": loc[0], "y": loc[1], "w": tw, "h": th,
                "conf": round(float(mx), 3)}
