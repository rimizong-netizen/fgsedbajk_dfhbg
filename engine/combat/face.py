# -*- coding: utf-8 -*-
"""先转身再打（V4/02 方案落地）

- 朝向：`_get_facing()` 优先视觉朝向（vision/facing.py）；没有朝向模板时退回
  “已下发方向”的意图账本（双机 KMBOX 结构下无法读本机键盘硬件状态）。
- 不再猜“转身被吞/等 settle”：朝向正确就直接打，不正确就点一下方向键并
  等下一帧（视觉确认或意图回退）再打；同一方向按 face_retry_ms 节流重试。
- 攻击动作锁期间（combat.facing_snapshot()['locked']）不转身：让当前攻击动作走完。
"""
import time


def face_gate(host, now: float, facing: str, dx: float, direction: str) -> bool:
    """打之前先转身判定；返回 True 表示“本帧不要开打”。"""
    if direction is None or direction == facing:
        return False
    # 目标几乎在正前/正后（贴脸）：dx 小到看不清左右，别为这点位移翻面
    if abs(dx) <= float(getattr(host, "face_dead_zone_px", 4.0)):
        return False
    # 02 攻击动作锁：挥刀/施法动画期间保持朝向，不转身
    try:
        if host.combat.facing_snapshot().get("locked"):
            return True
    except Exception:                              # noqa: BLE001
        pass
    # 同一方向的重按节流（视觉未确认/无视觉时避免每帧狂点方向键）
    _last_dir = getattr(host, "_face_try_dir", None)
    _last_t = float(getattr(host, "_face_try_t", 0.0))
    if _last_dir == direction and (now - _last_t) < float(
            getattr(host, "face_retry_s", 0.12)):
        return True
    tap = float(getattr(host, "face_turn_ms", 110.0))
    try:
        _sent = host.prim.walk_tap(direction, tap, force=True)
    except TypeError:                              # 测试桩没有 force 形参
        _sent = host.prim.walk_tap(direction, tap)
    if not _sent:
        return True                                # 按键没发出去 -> 本帧别打
    host._face_try_dir = direction
    host._face_try_t = now
    host._set_facing(direction)                    # 注入意图（视觉无效时的回退）
    try:
        host._guard_turn(
            float(getattr(host.combat, "target_turn_guard_s", 0.0) or 0.0), now)
    except Exception:                              # noqa: BLE001
        pass
    if now - getattr(host, "_face_log_t", 0.0) > 1.0:
        host._face_log_t = now
        print(f"[atk] 先转身 -> {direction} (dx={dx:+.0f})")
    return True
