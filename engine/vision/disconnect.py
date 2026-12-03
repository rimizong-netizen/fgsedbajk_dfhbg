# -*- coding: utf-8 -*-
"""掉线对话框检测 (视觉, 不碰游戏进程)

掉线画面: "与服务器连接发生错误。请稍等后再试。" + 【确定】按钮 (木牌底 + 红圈图标)。
B 端只看画面 + kmbox 按键/点鼠标, A 端零软件 —— 检测与处理都不需要在 A 端装东西。

三层检测 (越往下越贵, 越少跑):
  层1 farm/loop 里做: HP/MP/EXP 连续 N 秒纹丝不动 (这些数循环里本来就在读) -> 疑似
  层2 本模块: 疑似了才做一次模板匹配 (全图 ~40-70ms, 但只在疑似时跑, 且限流 2s 一次)
  层3 确认后才动作 (此时挂机本来就是废的, 多贵都无所谓)

模板来源: UI 感知页「▶ 截取掉线对话框」-> vision/templates/disconnect.png
"""
from __future__ import annotations

import cv2


class DisconnectDetector:
    def __init__(self, cfg: dict | None = None, template_path: str | None = None):
        c = cfg or {}
        self.path = template_path or c.get(
            "template", "vision/templates/disconnect.png")
        self.conf = float(c.get("conf", 0.72))
        # 掉线模板实测 474x257 (木牌对话框, 只含对话框本身不含背景 -> 换背景也能认出):
        # 全图匹配 83ms/次, 缩 2 倍 51ms/次 (且分数仍有 0.94, 阈值 0.72 余量足够)。
        # 角色一卡住 HP/MP/EXP 就不动 -> 每 check_gap_s 触发一次 -> 省下的都是主循环时间。
        # 返回坐标按比例还原 (点【确定】仍用全图坐标)。
        self.downscale = max(1.0, float(c.get("downscale", 2.0) or 2.0))
        self._tpl = None
        self._tpl_small = None
        self._load()

    def _load(self) -> None:
        self._tpl = None
        self._tpl_small = None
        try:
            import os
            if not os.path.exists(self.path):
                return
            img = cv2.imread(self.path, cv2.IMREAD_GRAYSCALE)
            if img is not None and min(img.shape[:2]) >= 8:
                self._tpl = img
                if self.downscale != 1.0:
                    self._tpl_small = cv2.resize(
                        img, None, fx=1.0 / self.downscale,
                        fy=1.0 / self.downscale, interpolation=cv2.INTER_AREA)
        except Exception:  # noqa: BLE001
            self._tpl = None
            self._tpl_small = None

    @property
    def exists(self) -> bool:
        return self._tpl is not None

    def reload(self) -> None:
        """换模板/重截后调用 (UI 里截完即时生效)"""
        self._load()

    def best(self, frame) -> dict | None:
        """最佳匹配 (**不套阈值**) -> {'x','y','w','h','conf'} 或 None。

        给"自检/诊断"用: 模板截得对不对、分数差多少, 不看阈值也能看出来。
        """
        if self._tpl is None or frame is None or frame.size == 0:
            return None
        try:
            g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
            inv = self.downscale
            tpl = self._tpl
            if self.downscale != 1.0:
                g = cv2.resize(g, None, fx=1.0 / inv, fy=1.0 / inv,
                               interpolation=cv2.INTER_AREA)
                tpl = self._tpl_small if self._tpl_small is not None else tpl
                inv = self._tpl.shape[1] / max(1, tpl.shape[1])
            best = None
            for k in (1.0, 0.9, 1.1):
                if best is not None and best["conf"] >= max(self.conf, 0.95):
                    break                       # 原尺寸已经很好 -> 不必再试缩放
                tw = max(8, int(tpl.shape[1] * k))
                th = max(8, int(tpl.shape[0] * k))
                t = tpl if k == 1.0 else cv2.resize(
                    tpl, (tw, th), interpolation=cv2.INTER_AREA)
                if g.shape[0] < th or g.shape[1] < tw:
                    continue
                res = cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED)
                _mn, mx, _l, loc = cv2.minMaxLoc(res)
                if best is None or mx > best["conf"]:
                    best = {"x": int(loc[0] * inv), "y": int(loc[1] * inv),
                            "w": int(tw * inv), "h": int(th * inv),
                            "conf": float(mx)}
            return best
        except Exception:  # noqa: BLE001
            return None

    def locate(self, frame) -> dict | None:
        """-> {'x','y','w','h','conf'} 或 None。无模板/灰度失败都安全返回 None。

        缩放策略: 先试原尺寸 (最常见, 只做一次匹配), 分数不够再试 0.9/1.1 两档
        兜住"分辨率/截取差一点"的情况 —— 免得每次都白跑 3 次全图匹配。
        downscale>1 时整条链在缩小图上跑 (代价按面积平方下降), 坐标按比例还原。
        """
        b = self.best(frame)
        if b is None or b["conf"] < self.conf:
            return None
        return b
