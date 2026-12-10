# -*- coding: utf-8 -*-
"""掉线/登录辅助（Step 8 起逐步从 FarmLoop 搬出）

已搬入:
  · conn_btn_here(host, frame)    登录界面【连接】按钮是否还在（模板匹配，没模板->False）
  · find_connect_btn(host, frame) 定位【连接】按钮 -> (x, y) | None（模板优先，配置坐标兜底）

约定: 所有 host 参数都是 FarmLoop 实例；本模块**不改循环状态**，只读 host 的配置/模板。
"""


def conn_btn_here(host, frame) -> bool:
    """登录界面的【连接】按钮是否可见。

    用途: 点完【连接】后验证"到底点动了没有" —— 模板还在=没点动(再点/继续等),
    模板消失=真的进下一屏了。没模板就只能盲点 connect_tries 次。
    """
    if frame is None or host._rl_conn_tpl is None:
        return False
    try:
        import cv2 as _cv
        t = host._rl_conn_tpl
        th, tw = t.shape[:2]
        if frame.shape[0] < th or frame.shape[1] < tw:
            return False
        r = _cv.matchTemplate(frame, t, _cv.TM_CCOEFF_NORMED)
        return float(_cv.minMaxLoc(r)[1]) >= host._rl_conn_thr
    except Exception:  # noqa: BLE001
        return False


def find_connect_btn(host, frame):
    """定位登录界面的【连接】按钮 -> (x, y) | None。

    有模板就模板匹配 (游戏窗口挪了也能找到); 没命中或没模板 -> 用配置坐标兜底。
    坐标 = 采集卡画面坐标 = 桌面坐标 (1920x1080 对齐), 可直接 click_at。
    """
    if frame is not None and host._rl_conn_tpl is not None:
        try:
            import cv2 as _cv
            t = host._rl_conn_tpl
            th, tw = t.shape[:2]
            if frame.shape[0] >= th and frame.shape[1] >= tw:
                r = _cv.matchTemplate(frame, t, _cv.TM_CCOEFF_NORMED)
                _, mx, _, loc = _cv.minMaxLoc(r)
                if mx >= host._rl_conn_thr:
                    return (int(loc[0] + tw // 2), int(loc[1] + th // 2))
        except Exception:  # noqa: BLE001
            pass
    return host._rl_conn_xy
