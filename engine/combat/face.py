# -*- coding: utf-8 -*-
"""face（Step 11b 从 FarmLoop 搬出，逐字符等价）。

约定: host = FarmLoop 实例；判定阈值/顺序原样保留。
"""
import time




def face_gate(host, now: float, facing: str, dx: float, direction: str) -> bool:
    """打之前先转身判定；返回 True 表示"本帧不要开打"。

    face_first_attack=false 时保持原行为（|dx|>dead_zone 才转，且转身后立刻打）。
    =true 时：怪在身后一律先转身、转身键按长一点、这一帧不出手等朝向生效。
    """
    if direction is None or direction == facing:
        if host.face_first and now < host._face_settle_until:
            return True                  # 还在等上一帧的转身生效
        return False
    # face_first 也保留一个小死区(默认 10px): 贴脸怪 dx=±19 这种,
    # 视觉扫描 9~12Hz 的错位会把方向判反 -> 来回翻面
    dead = (float(getattr(host, "face_first_dead_zone", 10.0))
            if host.face_first else host.combat.target_facing_dead_zone)
    if abs(dx) <= dead:
        return False
    tap = host.face_turn_ms if host.face_first else host.combat.target_turn_tap_ms
    # 防吞键: 0.6s 内重复要转同一方向 -> 上一次大概率被客户端吞了(攻击后摇/
    # 落地/导航切瞬间), 这次按 1.6 倍时长补转, 并清掉"已转身"的乐观假设
    _last_dir = getattr(host, "_face_try_dir", None)
    _last_t = float(getattr(host, "_face_try_t", 0.0))
    if (host.face_first and _last_dir == direction
            and 0.0 <= now - _last_t <= 0.6):
        tap = min(260.0, tap * 1.6)
        if now - getattr(host, "_face_retry_log_t", 0.0) > 1.0:
            host._face_retry_log_t = now
            print(f"[atk] 转身疑似被吞 -> 加长重转 {direction} (tap={tap:.0f}ms)")
    host._face_try_dir = direction
    host._face_try_t = now
    # ★ force=True: 战斗自己的转身必须能过方向锁 (否则被导航锁挡住 -> 反向空挥)
    _tap_t0 = time.monotonic()
    try:
        _sent = host.prim.walk_tap(direction, tap, force=True)
    except TypeError:                  # 测试桩没有 force 形参
        _sent = host.prim.walk_tap(direction, tap)
    _tap_dt = max(0.0, time.monotonic() - _tap_t0)
    if not _sent:
        return True                      # 按键没发出去 -> 本帧别打
    host._set_facing(direction)
    host._guard_turn(max(host.combat.target_turn_guard_s,
                         0.35 if host.face_first else 0.0))
    if not host.face_first:
        return False                     # 老行为: 转身后同一帧就出手
    # ★ 停稳等待必须从"按键真的发出去之后"算起:
    #   用 进函数前的 now + 发包实际耗时(_tap_dt) —— 保持注入时钟域
    #   (生产 now==monotonic; 离线测试用假时钟也不会永远等不到窗口结束)
    host._face_settle_until = now + float(_tap_dt) + host.face_settle_s
    if now - host._face_log_t > 1.0:
        host._face_log_t = now
        print(f"[atk] 先转身 -> {direction} (dx={dx:+.0f})")
    return True
