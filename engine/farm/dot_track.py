# -*- coding: utf-8 -*-
"""黄点定位滤波 (从 FarmLoop 抽出, 重构 Step 2c)

目前只搬"平台归属"这一纯几何判定(确定性、无 EMA 滞后), 后续把
抗丢帧/抗跳变/运动反馈也迁进来后, DotTracker 会成为完整组件
(对外只暴露 tick()/snapshot())。
"""
from __future__ import annotations

import time

# ---- 黄点跳变保护 (原定义在 farm/loop.py 顶部, 搬迁到组件内) ----
_DOT_HOLD_S = 0.8        # 丢失后沿用上次位置的时间 (秒)
_DOT_JUMP_PX = 26.0      # 一帧跳这么远先当噪声 (路线坐标/原生裁剪同尺度)
_DOT_JUMP_GRACE_S = 1.5  # 跳变保护的有效窗口 (超时说明真传送/被击飞)
_DOT_JUMP_N = 3          # 连续这么多帧都跳这么远才认


def assign_platform(platforms, snap, x, y, prev_plat=None, prev_tier=None):
    """-> (平台 or None, 档位字符串)。

    规则(与旧实现逐条等价):
      ① x 落在平台 ±max(3,snap) 内才考虑
      ② |dy| <= max(10, snap+4)
      ③ 打分 = |dy| + (黄点在平台上方超过 3px 时 +4)   —— 优先判"脚下那条"
      ④ 分层: 先只挑 x 真落在平台内(±1px)的; 没有才放宽到 snap
      ⑤ 滞后: 同一档且分数差 <=2px 时保持旧平台(防 ±1px 抖动翻平台)
    """
    tol = max(10.0, float(snap or 10) + 4.0)
    # x 方向容差用 route_map.snap(默认 10), 不能写死 3: 实测黄点(55,69) 与
    # 平台 p1 x[62,119] 差 7px 会被 3px 容差判"不在平台上" -> 连续 OFF_ROUTE。
    tol_x = max(3.0, float(snap or 10))

    def _collect(_tx):
        out = []
        for p in platforms:
            if not (float(p.x0) - _tx <= x <= float(p.x1) + _tx):
                continue
            _dy = float(p.y) - y          # >0: 平台在黄点下方
            if abs(_dy) > tol:
                continue
            out.append((abs(_dy) + (4.0 if _dy < -3.0 else 0.0), abs(_dy), p))
        return out

    cands = _collect(1.0)
    tier = "x-in"
    if not cands:
        cands = _collect(tol_x)
        tier = "x-out"
    if not cands:
        return (None, tier)
    cands.sort(key=lambda t: (t[0], t[1]))
    plat = cands[0][2]
    if (prev_plat is not None and plat.id != prev_plat.id
            and tier == (prev_tier or tier)
            and float(prev_plat.x0) - 3.0 <= x <= float(prev_plat.x1) + 3.0):
        _old_sc = None
        for _sc, _a, _p in cands:
            if _p.id == prev_plat.id:
                _old_sc = _sc
                break
        if _old_sc is not None and _old_sc - cands[0][0] <= 2.0:
            plat = prev_plat
    return (plat, tier)

class MotionLock:
    """按压方向但黄点不动 -> 该候选是静态干扰(黄蘑菇), 临时拉黑换候选。

    黄点识别在地图含黄蘑菇/黄花时, "最大面积/平台优先"可能锁到静止物上 ->
    黄点坐标恒不动 -> nav 误判卡死反复重按/跳。这里用"我们明明在按方向、黄点
    却不动"这一事实把该候选桶拉黑 3s(_pick_dot 跳过它), 逼它换下一个候选;
    真黄点会随角色移动 -> 桶不断变化 -> 不会被拉黑。拉黑到期自然解除。
    """

    def __init__(self, exclude_s: float = 3.0, bucket_px: float = 6.0,
                 move_eps_px: float = 3.0, hold_s: float = 1.0,
                 edge_margin: float = 15.0):
        self.excl = {}                 # {桶: 到期时刻}  (FarmLoop._dot_excl 同引用)
        self.exclude_s = float(exclude_s)
        self.bucket_px = float(bucket_px or 6.0)
        self.move_eps = float(move_eps_px)
        self.hold_s = float(hold_s)
        self.edge_margin = float(edge_margin)
        self._pos = None
        self._bucket = None
        self._t = 0.0

    def bucket(self, dot):
        return (round(dot[0] / self.bucket_px), round(dot[1] / self.bucket_px))

    def tick(self, now: float, dot, nav_dir, cands, plat, route_x):
        """-> 需要打印的日志字符串 or None (拉黑成功时)。"""
        for k in [k for k, ex in self.excl.items() if ex <= now]:
            del self.excl[k]
        if dot is None:
            return None
        b = self.bucket(dot)
        lp = self._pos
        moved = (lp is None
                 or (dot[0] - lp[0]) ** 2 + (dot[1] - lp[1]) ** 2 > self.move_eps ** 2)
        if moved or self._bucket != b:
            self._pos = dot
            self._bucket = b
            self._t = now
            return None
        if not (now - self._t >= self.hold_s and nav_dir is not None
                and b not in self.excl):
            return None
        # 还有别的候选可换才拉黑 (否则全黑 -> 反而无点可用)
        others = [c for c in (cands or [])
                  if self.bucket((c.get("cx", c.get("x", 0)),
                                  c.get("cy", c.get("y", 0)))) != b]
        # 黄点已贴平台 x 边缘 -> 走不动是"到边"正常, 不是静态干扰
        at_edge = (plat is not None and route_x is not None
                   and (abs(route_x - plat.x0) <= self.edge_margin
                        or abs(route_x - plat.x1) <= self.edge_margin))
        self._t = now
        if not others or at_edge:
            return None
        self.excl[b] = now + self.exclude_s
        return (f"[dot] 候选({dot[0]:.0f},{dot[1]:.0f}) 按住"
                f"{nav_dir}仍不动 — 疑似静态干扰(蘑菇), 临时换候选")

    def reset(self) -> None:
        self.excl.clear()
        self._pos = None
        self._bucket = None
        self._t = 0.0

def pick_candidate(cands, to_route, snap_point, base_yellow, dx, dy,
                   prev, excl, now, xmin=None, xmax=None, bucket_px=6.0):
    """给黄点候选打分 -> (候选, 路线坐标, 平台) 或 None。

    打分 keys 见模块 docstring；excl 是 {桶: 到期时刻} 的静态干扰黑名单。
    """
    best = None
    best_all = None
    best_in = None
    for c in cands:
        try:
            rr = to_route(c["cx"] - dx, c["cy"] - dy)
        except Exception:                          # noqa: BLE001
            continue
        plat = snap_point(rr[0], rr[1], marker=True)
        if prev is not None:
            dist = ((c["cx"] - prev[0]) ** 2 + (c["cy"] - prev[1]) ** 2) ** 0.5
        else:
            dist = 0.0
        # 底图同位置也是黄 -> 静态块(装饰/蘑菇); 只有"底图处非黄"才是活标记
        static = False
        if base_yellow is not None:
            ix, iy = int(c["cx"] - dx), int(c["cy"] - dy)
            if 0 <= iy < base_yellow.shape[0] and 0 <= ix < base_yellow.shape[1]:
                static = bool(base_yellow[iy, ix])
        # 候选落在整张图 x 范围之外(小地图边缘装饰黄块) -> 重罚(角色永远站不到)
        offmap = 0
        if xmin is not None and not (xmin - 8 <= rr[0] <= xmax + 8):
            offmap = 2
        k = (0 if c.get("moving") else 1,
             1 if static else 0,
             offmap,
             0 if plat is not None else 1, dist, -float(c.get("area", 0.0)))
        if best_all is None or k < best_all[0]:
            best_all = (k, c, rr, plat)
        if offmap == 0 and (best_in is None or k < best_in[0]):
            best_in = (k, c, rr, plat)
        # 被 MotionLock 拉黑的候选桶(静态干扰/不动的点): 3s 内跳过
        if excl:
            b = (round(c["cx"] / bucket_px), round(c["cy"] / bucket_px))
            until = excl.get(b)
            if until is not None and until > now:
                continue
        if best is None or k < best[0]:
            best = (k, c, rr, plat)
    if best is None:
        best = best_all              # 全被拉黑 -> 用一个，总比丢点好
    # 图外候选只准在"图内无候选"时用
    if best_in is not None and best is not None and best[0][2]:
        best = best_in
    if best is None:
        return None
    _, c, rr, plat = best
    return (c, rr, plat)

def update_dot_locked(host, frame, hit):
    """黄点 -> 路线坐标/平台: 对齐底图 -> to_route -> 平台归属 -> 运动反馈。"""
    """黄点 -> 路线坐标/平台 (M6c 核心)。主循环与导航的走步紧循环共用。

    为什么要抽出来: 对齐 Mdd 的 _walk_to_x —— 他们 30ms 走一小步、**每步重新读
    小地图黄点**; 我们原来是"走一段 -> 等下一圈主循环(0.6s) -> 再走一步", 过冲了
    也要等半秒才知道 -> 过冲->回头->又过冲 = 用户说的"走路呆傻"。
    返回 (路线坐标 or None, 平台 or None); 中间量存 host._dot_hit/_dot_rx/_dot_ry/
    _dot_asc/_dot_route/_dot_plat 供日志与导航使用。
    """
    host._dot_n += 1
    _now = time.monotonic()
    if host._dot_t0 <= 0.0:
        host._dot_t0 = _now
    elif _now - host._dot_t0 >= 1.0:
        host.dot_hz = host._dot_n / (_now - host._dot_t0)
        host._dot_n = 0
        host._dot_t0 = _now
    pos, ok2 = host.ppoint.feed(hit)
    # --- 抗丢失 / 抗跳变 (2026-10-27) ---
    _now = time.monotonic()
    if ok2 and pos is not None:
        _hp = host._dot_hold
        _far = (_hp is not None
                and (_now - host._dot_last_ok_t) <= _DOT_JUMP_GRACE_S
                and ((pos[0] - _hp[0]) ** 2
                     + (pos[1] - _hp[1]) ** 2) ** 0.5 > _DOT_JUMP_PX)
        if _far:
            host._dot_jump_n += 1
            if host._dot_jump_n < _DOT_JUMP_N:
                pos = _hp            # 当噪声: 沿用上次位置
            else:
                host._dot_jump_n = 0
                host._dot_hold = pos
                host._dot_last_ok_t = _now
        else:
            host._dot_jump_n = 0
            host._dot_hold = pos
            host._dot_last_ok_t = _now
    elif host._dot_hold is not None:
        # 本帧没认出 (被挡住/门禁暂停): 短时间内沿用上次位置, 别报丢
        if (_now - host._dot_last_ok_t) <= _DOT_HOLD_S:
            pos, ok2 = host._dot_hold, True
        else:
            host._dot_jump_n = 0
    host._dot = pos if ok2 else None
    host._dot_hit = hit
    host._dot_rx = host._dot_ry = None
    host._dot_asc, host._dot_plat, host._dot_route = -1.0, None, None
    if host.route_map is None or host.patrol_on or host._dot is None:
        return host._dot_route, host._dot_plat   # 非路线模式: 不换算路线坐标
    # 路线模式: 没有内嵌坐标 -> 底图对齐(asc)换算; 对齐失败不可信 -> None
    rr = hit.get("route") if hit else None
    if rr is None:
        from vision.marker import align_base
        dx, dy, asc = align_base(hit.get("crop") if hit else None,
                                 host.route_base)
        host._dot_asc = asc
        if asc >= 0.6:
            rx = host._dot[0] - dx
            ry = host._dot[1] - dy
            rx, ry = host.route_map.to_route(rx, ry)
            rr = (rx, ry, host._dot_plat_of(rx, ry))
    else:
        host._dot_asc = hit.get("asc", -1.0) if hit else -1.0
    if rr is not None and host._dot_asc >= 0.6:
        rx, ry, plat = rr
        host._dot_rx, host._dot_ry = rx, ry
        # 原样位置: 离平台不清空 (nav 落地等待要用)
        host._dot_route = (rx, ry)
        host._dot_plat = plat
    return host._dot_route, host._dot_plat

def fresh_route_dot_locked(host):
    """取新鲜的黄点(带缓存/时效)。"""
    try:
        frame, _, _ = host.cap.latest()
        if frame is None or host.dec.box is None:
            return host._dot_route, host._dot_plat
        hit = host.ppoint.locate(frame, host.dec)
        host._pick_dot(hit)
        return host._update_dot(frame, hit)
    except Exception:  # noqa: BLE001
        return host._dot_route, host._dot_plat

def fresh_route_dot(host):
    """取新鲜的黄点(加锁包装)。"""
    """导航走步紧循环专用: 现读一帧 -> 黄点 -> 路线坐标/平台 (Mdd 同款每步重读)。
    拿不到新帧/锚点 -> 返回上次结果 (导航交回主循环等待)。"""
    with host._dot_lock:
        return host._fresh_route_dot_locked()
