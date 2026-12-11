# -*- coding: utf-8 -*-
"""登录流程（Step 8c 从 FarmLoop 搬出，逐字符等价）

搬入:
  · click_precise(host,x,y)            精确点击（可重试/校验）
  · click_verified(host,x,y,label)     点完用模板/像素确认
  · login_advance(host,frame,now)      登录流程状态机（确定 -> 连接 -> 大区/频道/角色 -> 回游戏）
  · click_confirm(host,frame,now)      确认对话框点击

约定: host = FarmLoop 实例；所有状态读写都在 host 上（本步不改任何流程顺序/阈值）。
"""

import time

from vision.cursor import cursor_at


def click_precise(host, x: float, y: float) -> bool:
    """闭环点击: **慢速撞角定原点** -> 一次相对移动 (实测 1:1) -> 从画面核对光标
    位置 -> 有偏差就修正 -> 到位再点。

    历史坑: ①撞角快速连发会被丢命令 -> 原点不可知; ②差异里除光标还有场景动画块,
    光按"离期望近"会挑错。所以: 慢撞角 + 白箭头形状筛 + 离目标最近的候选。
    """
    _x, _y = int(x), int(y)
    # B 方案(用户选): **每步都重新撞角定原点** —— 绝对可靠。
    # 为什么不用"记账"(只撞一次, 之后相对移动): 实测大区点完之后实际光标位置和账本
    # 就对不上了 -> 后面每一步都歪 ("乱飞、到不了频道")。代价是每步多 ~1.2s 的撞角。
    if host._rl_home_each or not getattr(host.inj, "_abs_ok", False):
        host.inj.home_cursor()
    host.inj.abs_move_to(_x, _y)
    _done = False
    _seen = None
    if host._rl_cursor_fix:
        _prev = host._grab_frame_fresh()
        _last = (0, 0)
        for _it in range(max(1, host._rl_cursor_tries)):
            _now = host._grab_frame_fresh()
            if _now is None:
                break
            _pos = cursor_at(_prev, _now, _last, expect=(_x, _y))
            if _pos is None:
                break
            _seen = _pos
            _ex, _ey = _x - _pos[0], _y - _pos[1]
            print(f"[reconnect] 闭环第{_it + 1}次: 光标({_pos[0]},{_pos[1]}) "
                  f"误差({_ex:+d},{_ey:+d})")
            if abs(_ex) <= host._rl_cursor_tol and abs(_ey) <= host._rl_cursor_tol:
                _done = True
                break
            host.inj.move_rel(_ex, _ey)
            time.sleep(0.15)
            _prev, _last = _now, _pos
    if _seen is not None and not _done:
        print(f"[reconnect] 光标未收敛 -> 直接点 ({_x},{_y}) (最后看到 {_seen})")
    try:
        # 连点两下 (间隔 250ms): 第一下常被用来"聚焦/悬停"(游戏窗口未激活时点击
        # 只吃焦点不吃按钮), 第二下才真正激活。按久一点 (120ms) 也更稳。
        # ⚠ 点之前再多等一拍: 盒子/游戏把移动命令排队慢慢执行, 点击却立刻发 ->
        #   实测"光标还在路上就点了", 点到路过的频道1。
        time.sleep(host._rl_click_lead)
        host.inj.click_here(ms=120)
        time.sleep(0.25)
        return host.inj.click_here(ms=120)
    except Exception:  # noqa: BLE001
        return False


def click_verified(host, x: float, y: float, label: str = "") -> bool:
    """点一下; **画面没变**就换几个小偏移再点 (擦边补救)。

    为什么需要: 开环定位有 ~±33px 误差, 而「到选择的世界去」这类按钮只有
    185x24 —— 差 20px 就擦边点空 (实测踩过: 停在按钮下沿外 22px)。
    判据用"整屏变化像素数" (登录/选区界面本来就该有反应)。
    """
    _a = host._grab_frame_fresh()
    host._click_precise(x, y)
    time.sleep(host._rl_click_settle)
    _b = host._grab_frame_fresh()
    # 没有可比较的前后帧时不能证明"点空了"; 再按偏移盲点只会在采集异常时连点。
    # 精确点击已经连点两次用于激活窗口, 这里直接放行。
    if _a is None or _b is None:
        return True
    if changed(_a, _b):
        return True
    for _dx, _dy in ((0, -22), (0, 22), (-24, 0), (24, 0), (0, -40), (0, 40)):
        print(f"[reconnect] {label}点完画面没变 -> 偏移({_dx:+d},{_dy:+d})再点")
        host._click_precise(x + _dx, y + _dy)
        time.sleep(host._rl_click_settle)
        _c = host._grab_frame_fresh()
        if changed(_b, _c):
            return True
        _b = _c
    print(f"[reconnect] {label}试了多个偏移画面都没变 -> 放弃这一步")
    return False


def login_advance(host, frame, now: float):
    """登录流程状态机 (掉线确认 -> 点【连接】 -> 选大区/频道/角色 -> 等游戏回来 -> 自动恢复)

    不打字: 账号密码由游戏内「自动登录」负责。"""
    st = host._recon_stage
    # 录制模式: 每 0.5s 存一帧 (我用来校准 大区/频道/角色 各步)
    if host._rl_record and frame is not None and now - host._rl_rec_t >= 0.5:
        host._rl_rec_t = now
        try:
            import os as _os
            _d = "frames/login_steps"
            _os.makedirs(_d, exist_ok=True)
            import cv2 as _cv
            _i = host._rl_rec_n
            host._rl_rec_n += 1
            if _i < 60:                       # 最多录 30s, 免得塞满
                _cv.imwrite(_os.path.join(_d, f"step_{_i:02d}_{st}.png"), frame)
        except Exception:  # noqa: BLE001
            pass

    if st in ("verify_confirm", "verify_confirm2"):
        if now < host._recon_until:
            return None
        if host.discdet.locate(frame) is not None:
            if st == "verify_confirm":
                return host._click_confirm(frame, now)   # 回车不行 -> 点鼠标兜底
            # 点了鼠标对话框还在 -> 交还给人
            print("[reconnect] 对话框没消失 (可能画面已是登录界面/别的图) — 交还给人")
            host.holds.resume("disconnect")
            host._recon_stage = None
            return None
        if host._rl_on:
            _has_conn = bool(host._rl_conn_xy) or (host._rl_conn_tpl is not None)
            host._recon_stage = "click_connect" if _has_conn else "typing"
            host._recon_until = now + max(0.5, host._rl_pwd_delay)
            host._conn_tries = 0
            # 有模板时最多等 12s 让【连接】按钮出现 (登录界面出得慢/自动登录还在跑)
            host._conn_deadline = now + 12.0
            print(f"[reconnect] 已过【确定】-> 等登录界面就绪 "
                  f"({host._rl_pwd_delay:.1f}s; 账号密码由游戏内「自动登录」负责)"
                  + ("，然后点【连接】" if _has_conn else ""))
            return None
        print("[reconnect] 对话框已消失 -> 自动重连未开启, 请手动完成登录后 "
              "重新启动挂机")
        host.holds.resume("disconnect")
        host._recon_stage = None
        return None

    if st == "click_connect":
        if now < host._recon_until:
            return None                        # 等登录界面(木牌)出来
        _tries = getattr(host, "_conn_tries", 0)
        _tpl = host._rl_conn_tpl is not None
        # (1) 还没点过 & 有模板但按钮还没出现 -> 再等等 (别乱点)
        if _tries == 0 and _tpl and not host._conn_btn_here(frame):
            if now < getattr(host, "_conn_deadline", 0.0):
                return None
        # (2) 点过了 -> 看按钮还在不在: 消失=进下一屏; 还在=没点动 -> 重试
        if _tries > 0:
            _gone = _tpl and not host._conn_btn_here(frame)
            if _gone or _tries >= len(host._conn_plan):
                print("[reconnect] 【连接】按钮已消失 -> 进下一屏了" if _gone else
                      f"[reconnect] 【连接】试了 {_tries} 种按法仍在 -> 不再试, 继续下一步")
                host._recon_stage = "typing"
                host._recon_until = now + max(1.0, host._rl_step_wait)
                return None
        _how = host._conn_plan[_tries]
        if _how == "click":
            pos = host._find_connect_btn(frame)
            if pos is None:
                print("[reconnect] 没定位到【连接】按钮 (模板没命中且没配坐标) -> 跳过这一步")
                host._recon_stage = "typing"
                host._recon_until = now + max(1.0, host._rl_step_wait)
                return None
            _src = "模板" if host._conn_btn_here(frame) else "坐标"
            print(f"[reconnect] 点【连接】({_src}) @({pos[0]},{pos[1]}) "
                  f"第{_tries + 1}/{len(host._conn_plan)}次")
            try:
                host._click_precise(pos[0], pos[1])
            except Exception:  # noqa: BLE001
                pass
        elif _how == "enter":
            print(f"[reconnect] 【连接】改用键盘: 按回车 "
                  f"第{_tries + 1}/{len(host._conn_plan)}次")
            try:
                host.inj.press_enter()
            except Exception:  # noqa: BLE001
                pass
        else:                                   # tab_enter
            print(f"[reconnect] 【连接】改用键盘: Tab 聚焦 + 回车 "
                  f"第{_tries + 1}/{len(host._conn_plan)}次")
            try:
                host.inj.press_tab()
                time.sleep(0.12)
                host.inj.press_enter()
            except Exception:  # noqa: BLE001
                pass
        host._conn_tries = _tries + 1
        host._recon_until = now + 1.5          # 给游戏反应时间, 下一轮再判
        return None

    if st == "typing":            # 名字保留: 现在只是"等登录界面/等游戏自动登录完成"
        if now < host._recon_until:
            return None
        print("[reconnect] 等登录界面就绪 (账号密码由**游戏内「自动登录」**记住; "
              "本工具不打字)")
        if host._rl_enter:
            host.inj.press_enter()             # 有的客户端要按一下才开始自动登录
        # 提交凭据后: 依次做 大区/频道/角色 选择 (有标定坐标 -> 点击; 否则 方向键×(序号-1)+回车)
        host._login_seq = [(n, i, host._rl_keys[n]) for n, i in
                           (("大区", host._rl_server), ("频道", host._rl_channel),
                            ("角色", host._rl_char)) if i > 0]
        host._login_i = 0
        if host._login_seq:
            host._recon_stage = "pick"
            host._recon_until = now + max(1.0, host._rl_step_wait)
            print("[reconnect] 依次选择: " + " | ".join(
                f"{n}=第{i}个" for n, i, k in host._login_seq))
        else:
            host._recon_stage = "waiting_in"
            host._recon_until = now + max(10.0, host._rl_timeout)
            print("[reconnect] 未配置 大区/频道/角色 序号, 直接等游戏回来")
        return None

    if st == "pick":
        if now < host._recon_until:
            return None                        # 等这个界面出来
        _name, _idx, _key = host._login_seq[host._login_i]
        _cl = host._rl_clicks.get(_name) or []
        # login_input=keyboard -> 完全不用鼠标 (A 端鼠标可能被指针加速缩放, 点不准)
        _pos = (_cl[_idx - 1] if 1 <= _idx <= len(_cl) else None) \
            if host._rl_input != "keyboard" else None
        if _pos is not None:
            print(f"[reconnect] {_name}选择: 点第{_idx}个 @({_pos[0]},{_pos[1]})")
            try:
                host._click_verified(_pos[0], _pos[1], f"{_name}选择")
            except Exception:  # noqa: BLE001
                pass
        else:
            _n = max(0, int(_idx) - 1)
            # 频道是 4 列网格 -> 先横向到列, 再纵向到行 (channel_cols=0 则线性↓)
            if _name == "频道" and host._rl_chan_cols > 0:
                _row, _col = divmod(_n, host._rl_chan_cols)
                _steps = [("right", _col), ("down", _row)]
                print(f"[reconnect] 频道选择: 第{_idx}个 "
                      f"(网格 {host._rl_chan_cols}列 -> →×{_col} + ↓×{_row} + 回车)")
            else:
                _steps = [(_key, _n)]
                print(f"[reconnect] {_name}选择: 第{_idx}个 ({_key}×{_n} + 回车)")
            for _d, _cnt in _steps:
                for _ in range(_cnt):
                    try:
                        host.inj.press_dir(_d)
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(0.12)
            host.inj.press_enter()
        # 选完之后的"确认/进入"按钮 (频道界面的「到选择的世界去」)
        # 键盘模式下那次回车通常就是"进入"; 不再点鼠标
        _cf = host._rl_confirms.get(_name)
        if _cf is not None and host._rl_input != "keyboard":
            time.sleep(0.45)                    # 等"已选中"生效
            print(f"[reconnect] {_name}确认: 点【进入】@({_cf[0]},{_cf[1]})")
            try:
                host._click_verified(_cf[0], _cf[1], f"{_name}确认")
            except Exception:  # noqa: BLE001
                pass
        host._login_i += 1
        if host._login_i >= len(host._login_seq):
            host._recon_stage = "waiting_in"
            host._recon_until = now + max(10.0, host._rl_timeout)
        else:
            host._recon_until = now + max(0.8, host._rl_step_wait)
        return None

    if st == "waiting_in":
        # 回来的信号: HP 条**真读到数** (连续几帧 hp>0)。
        # ⚠ 登录/选区界面里三条读数都是 0.00 —— 不是 None! 以前只判"不是 None"
        #   会把 0.00 当成"游戏已回来"(实测踩过: 刚点完【连接】就宣布成功,
        #   人还卡在登录/大区界面, 之后主循环一直 OFF_ROUTE 空转)。
        _hp = host.st.get("hp")
        if _hp is not None and _hp > host._rl_hp_back:
            host._ok_cnt = getattr(host, "_ok_cnt", 0) + 1
            if host._ok_cnt >= 3:
                host._ok_cnt = 0
                print(f"[reconnect] 游戏已回来 (HP={_hp:.2f}) -> 恢复挂机")
                host.holds.resume("disconnect")
                host._recon_stage = None
                host._recon_last = None
                host._recon_t = now
                return None
        else:
            host._ok_cnt = 0
        # 点击/等待都是阻塞的 (单次 ≥2s), 用循环顶部的旧 now 判超时会提前放弃;
        # 但单元测试用注入的假时钟驱动, 所以只在时钟接近真实时间时才刷新。
        _real = time.monotonic()
        if abs(now - _real) < 30.0:
            now = _real
        if now >= host._recon_until:
            _seq = getattr(host, "_login_seq", []) or []
            print("[reconnect] 自动登录超时 -> 交还给人"
                  + (f" (已尝试 {'→'.join(n for n, _, _ in _seq)} 选择; "
                     f"若卡在那几步, 多半是序号或方向键不对)" if _seq else "")
                  + ("; 已录帧 frames/login_steps/ 供校准" if host._rl_record
                     else "; 可开 record_login=true 录帧, 我据此校准"))
            host.holds.resume("disconnect")
            host._recon_stage = None
        return None
    return None


def click_confirm(host, frame, now: float):
    """点对话框下半部的【确定】按钮 (回车不行时的兜底)"""
    c = host.discdet.locate(frame)
    if c is None:
        return None
    cx = c["x"] + c["w"] * 0.5
    cy = c["y"] + c["h"] * 0.82
    print(f"[reconnect] 回车未生效 -> 点击确定 @({cx:.0f},{cy:.0f}) (闭环定位)")
    host._click_precise(cx, cy)
    host._recon_stage = "verify_confirm2"
    host._recon_until = now + 1.5       # 用循环时间, 不用 time.monotonic
    return None

def changed(a, b, min_px: int = 3000) -> bool:
    """两帧是否有"实质变化" (整屏变化像素数 > min_px) —— 判断一次点击有没有生效。

    阈值 3000px: 实测登录界面完全静止时是 0; 但**频道界面有场景动画** (负载条闪动等)
    按钮/选中高亮变化是几千 px 以上。取 400 兼顾"光标自己动"不算数。
    """
    if a is None or b is None or a.shape != b.shape:
        return False
    try:
        import cv2 as _cv
        d = _cv.absdiff(_cv.cvtColor(a, _cv.COLOR_BGR2GRAY),
                        _cv.cvtColor(b, _cv.COLOR_BGR2GRAY))
        return int((d > 18).sum()) > min_px
    except Exception:  # noqa: BLE001
        return False
