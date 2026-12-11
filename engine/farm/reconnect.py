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

def tick(host, frame, now: float):
    """三层检测 + (可选)自动登录。挂机中零负担, 掉线时自动恢复。

    检测:
      层1 (0ms):    HP/MP/EXP 连续 freeze_s 秒纹丝不动 -> 疑似 (这三个数本来在读)
      层2 (74ms, 限流): 疑似了才做一次对话框模板匹配
      层3: 确认 -> **暂停注入** (不再停机, 门禁+HP有效性会自己把恢复管住)
    自动登录 (reconnect.auto_login): **不打字** —— 账号/密码交给游戏内「自动登录」记住。
      确定 -> 点【连接】 -> 等 pwd_delay_s -> 大区/频道/角色 (点击坐标优先, 否则键盘)
           -> 等游戏回来 (HP 条重新有效) -> **自动恢复挂机**
      回不来 -> 超时后交还给人 (录制模式下顺手存帧, 供校准 大区/频道/角色 步骤)
    record_login: 流程期间每 0.5s 存一帧到 frames/login_steps/ (校准用)
    """
    if not getattr(host, "_recon_on", False) or host.discdet is None:
        return None
    # ---- 已在登录流程中 -> 推进步骤 (录制模式顺手存帧) ----
    if host._recon_stage is not None:
        return host._login_advance(frame, now)
    # ---- 层 0: 人**已经在登录界面** -> 直接走登录流程 (不等掉线对话框) ----
    # 场景: 挂机是"人已经掉线/已退回登录界面"之后才启动的, 或流程被打断 ->
    #       没有对话框可等, 光靠层1/层2 永远触发不了 (实测踩过)。
    # 判据很硬: 【连接】按钮模板可见 + HP 读不到 (不在游戏里) + 连续 3 次。
    #   有冷却(20s) -> 登录失败也不会疯狂乱点。
    if (host._rl_on and host._rl_conn_tpl is not None
            and host._rl_at_login and now >= getattr(host, "_login_auto_next", 0.0)):
        _hp0 = host.st.get("hp")
        if ((_hp0 is None or _hp0 <= host._rl_hp_back)
                and host._conn_btn_here(frame)):
            host._login_auto_cnt = getattr(host, "_login_auto_cnt", 0) + 1
            if host._login_auto_cnt >= 3:
                host._login_auto_cnt = 0
                host._login_auto_next = now + 20.0
                print("[reconnect] 发现【连接】按钮 (人已在登录界面, 没有掉线对话框) "
                      "-> 直接开始登录流程")
                host.holds.pause("disconnect")
                host.st["state"] = "DISCONNECT"
                host._recon_stage = "click_connect"
                host._recon_until = now
                host._conn_tries = 0
                host._conn_deadline = now + 12.0
                host._ok_cnt = 0
                return None
        else:
            host._login_auto_cnt = 0
    # ---- 层 1: 零成本信号 ----
    _s = host.st
    _cur = (_s.get("hp"), _s.get("mp"), _s.get("exp"))
    if host._recon_last is None or any(
            abs((a or 0.0) - (b or 0.0)) > 0.0005
            for a, b in zip(_cur, host._recon_last)):
        host._recon_last, host._recon_t = _cur, now
        return None
    if now - host._recon_t < host._recon_freeze_s:
        return None                       # 还没冻够 -> 正常游戏
    # ---- 层 2: 疑似了, 限流做模板确认 ----
    if now < host._recon_next:
        return None
    host._recon_next = now + host._recon_gap
    hit = host._disc_cached_hit(frame)
    if hit is None:
        if not host._recon_warned:
            host._recon_warned = True
            print(f"[reconnect] HP/MP/EXP 已 {now - host._recon_t:.0f}s 没动, "
                  f"但没认出掉线对话框 (可能是真没掉线)")
        return None
    # ---- 层 3: 确认掉线 ----
    print(f"[reconnect] 确认掉线! 对话框 @({hit['x']},{hit['y']}) "
          f"conf={hit['conf']:.2f} -> 暂停注入 + 按回车【确定】")
    host.holds.pause("disconnect")
    host.st["state"] = "DISCONNECT"
    host.inj.press_enter()
    host._recon_stage = "verify_confirm"
    host._recon_until = now + 1.2
    host._conn_tries = 0
    host._ok_cnt = 0
    return None
