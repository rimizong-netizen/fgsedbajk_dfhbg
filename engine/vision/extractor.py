"""UI 提取器: 锚定窗口坐标下的 ROI -> 血/蓝/经验条填充率 + 模板置信度

M2 MVP: 条填充率双通道里的"填充率通道" (HSV 色域统计, 抗JPEG噪声)。
数值OCR通道 (hp_text) 待数字模板集齐 0-9 后补充。
"""
import cv2
import numpy as np
import yaml

BAR_KIND = {"hp_bar": "red", "mp_bar": "blue", "exp_bar": "green"}

# 3x3 开运算去噪: 条是几十像素高的连续色块, 去掉 1~2px 高光/压缩噪点不影响填充率
_K3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


def check_bgr_order(frame, wx: int, wy: int, name: str = "hp_bar") -> str:
    """血条颜色自检: 返回 "" 表示通道顺序正常, 否则返回警告文本。

    OpenCV 采集出来的帧是 BGR。若某天换了采集卡/驱动/截图库给出 RGB,
    BGR2HSV 的色相会整体错位 (红变成蓝), 所有 HSV 过滤会静默失效 ——
    这里用"血条必须是红"做一次低成本体检。
    """
    try:
        ex = _probe_extractor()
        x, y, w, h = ex.roi_px(name, wx, wy)
        fh, fw = frame.shape[:2]
        if x < 0 or y < 0 or x + w > fw or y + h > fh:
            return ""
        crop = frame[y:y + h, x:x + w]
        if crop.size == 0:
            return ""
        b = float(crop[:, :, 0].mean())
        r = float(crop[:, :, 2].mean())
        if r < 12 and b < 12:                 # 血条空/全黑, 判断不了
            return ""
        if b > r + 18:
            return (f"通道顺序疑似 RGB (血条 B={b:.0f} > R={r:.0f}, 正常应 R 明显更大) "
                    f"— HSV 全部会错位, 请检查采集/截图来源")
        return ""
    except Exception:  # noqa: BLE001
        return ""


_EX_CACHE = {}


def _probe_extractor(path: str = "config/rois.yaml"):
    ex = _EX_CACHE.get(path)
    if ex is None:
        ex = Extractor(path)
        _EX_CACHE[path] = ex
    return ex


def _color_mask(crop_bgr, kind: str):
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    if kind == "red":                      # 红色色相环回绕 [0,10] U [170,180]
        return ((h <= 10) | (h >= 170)) & (s > 90) & (v > 70)
    if kind == "blue":                     # 含浅蓝渐变 h90-100 与低饱和 S50+
        return (h >= 90) & (h <= 135) & (s > 50) & (v > 60)
    if kind == "green":                    # EXP 条填充为黄绿色 h20-85(纯黄h≈30)
        return (h >= 20) & (h <= 85) & (s > 50) & (v > 60)
    raise ValueError(kind)


def _mask_open(mask):
    """布尔掩膜 -> 3x3 开运算去噪 (去孤立噪点, 保住条的一致性)"""
    m = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, _K3)
    return m.astype(bool)


class Extractor:
    def __init__(self, cfg_path: str = "config/rois.yaml"):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        self.win = cfg["window"]
        self.rois = cfg["rois"]
        self.W, self.H = self.win["size"]

    def roi_px(self, name: str, wx: int, wy: int):
        """ROI 相对坐标 -> 帧绝对像素 (wx, wy = 窗口外框左上角)"""
        r = self.rois[name]
        x = int(wx + r["x"] * self.W)
        y = int(wy + r["y"] * self.H)
        w = max(2, int(r["w"] * self.W))
        h = max(2, int(r["h"] * self.H))
        return x, y, w, h

    def bar_fill(self, frame, name: str, wx: int, wy: int) -> float:
        """条填充率 0..1 (彩色像素占比; 空槽暗色不计入); ROI越界返回-1"""
        x, y, w, h = self.roi_px(name, wx, wy)
        fh, fw = frame.shape[:2]
        if x < 0 or y < 0 or x + w > fw or y + h > fh:
            return -1.0
        crop = frame[y:y + h, x:x + w]
        mask = _mask_open(_color_mask(crop, BAR_KIND[name]))
        # 逐列聚合: 列内>=30%像素有色才记填充列 -> 抗高光条纹/渐变行/色相边界
        return float((mask.mean(axis=0) > 0.3).mean())

    def roi_stats(self, frame, name: str, wx: int, wy: int) -> dict:
        """ROI 调试统计: 均值/方差 (看门狗判断画面死活用)"""
        x, y, w, h = self.roi_px(name, wx, wy)
        fh, fw = frame.shape[:2]
        if x < 0 or y < 0 or x + w > fw or y + h > fh:
            return {"mean": -1.0, "std": -1.0}
        crop = frame[y:y + h, x:x + w]
        return {"mean": float(crop.mean()), "std": float(crop.std())}
