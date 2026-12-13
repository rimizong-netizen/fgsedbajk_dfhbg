# -*- coding: utf-8 -*-
"""黄点 -> 平台归属（纯几何，无状态；Step 7 从 FarmLoop 搬出）

规则（与搬迁前逐字符等价）:
  ① 分层: 先只在"x 真落在平台内(±1px)"里挑(tier=x-in), 找不到才放宽到 snap(tier=x-out)
  ② y 容差: |平台y - 黄点y| <= max(10, snap+4)
  ③ 非对称(N5): 平台明显在黄点"头顶"(dy < -6)直接丢弃 —— 起跳时黄点会被上层小台阶吸走
  ④ 打分: |dy| + (dy < -3 时 +4) —— 优先判"脚下那条"
  ⑤ 滞后(N1): 同档且旧平台分数与最优差 <= 4.5px 时保持旧平台 (防 x 重叠+y 差 11px 时互翻)
  ⑥ 空中冻结(N4): mid_air/airborne 时沿用上次平台, 不重新吸附
"""

SNAP_DEFAULT = 10.0
TOL_MIN = 10.0
TOL_PAD = 4.0
TOL_X_MIN = 3.0
ABOVE_DOT_MAX = -6.0      # N5: 平台最多允许在黄点上方 6px
PENALTY_BAND = 3.0        # dy < -3 加罚分
PENALTY = 4.0
TIER_X_IN = 1.0
HYSTERESIS_PX = 4.5       # N1
HYST_X_SLACK = 3.0


from farm.loop import _DOT_HOLD_S, _DOT_JUMP_GRACE_S, _DOT_JUMP_N, _DOT_JUMP_PX, time

def assign_platform(rm, x, y, prev_plat=None, prev_tier=None,
                    mid_air=False, airborne=False):
    """-> (plat | None, tier | None)"""
    if rm is None or x is None or y is None:
        return None, None
    # ⑥ 空中冻结: 跳弧上的黄点不可信
    if (mid_air or airborne) and prev_plat is not None:
        return prev_plat, prev_tier
    try:
        x = float(x)
        y = float(y)
    except (TypeError, ValueError):
        return None, None
    snap = float(getattr(rm, "snap", SNAP_DEFAULT))
    tol = max(TOL_MIN, snap + TOL_PAD)
    tol_x = max(TOL_X_MIN, snap)

    def _collect(_tx):
        out = []
        for p in rm.platforms:
            if not (float(p.x0) - _tx <= x <= float(p.x1) + _tx):
                continue
            dy = float(p.y) - y          # >0: 平台在黄点下方
            if abs(dy) > tol:
                continue
            if dy < ABOVE_DOT_MAX:       # ③ N5 非对称容差
                continue
            out.append((abs(dy) + (PENALTY if dy < -PENALTY_BAND else 0.0), abs(dy), p))
        return out

    cands = _collect(TIER_X_IN)           # ① 分层
    tier = "x-in"
    if not cands:
        cands = _collect(tol_x)
        tier = "x-out"
    if not cands:
        return None, None
    cands.sort(key=lambda t: (t[0], t[1]))
    plat = cands[0][2]
    # ⑤ 滞后: 同档 + 几乎并列 + 旧平台仍在脚下附近
    if (prev_plat is not None and plat.id != prev_plat.id
            and tier == (prev_tier or tier)
            and float(prev_plat.x0) - HYST_X_SLACK <= x <= float(prev_plat.x1) + HYST_X_SLACK):
        old_sc = None
        for sc, _a, p in cands:
            if p.id == prev_plat.id:
                old_sc = sc
                break
        if old_sc is not None and old_sc - cands[0][0] <= HYSTERESIS_PX:
            plat = prev_plat
    return plat, tier

def pick_dot(host, hit):
    """平台感知 + 就近跟踪 重选黄点候选 (地图含黄蘑菇/花等干扰)。

    黄色连通域常不止一个 (本例 测试地图 有黄蘑菇顶), 单纯"最大面积"
    会锁到静态蘑菇上 -> 黄点坐标不动 -> 误判「卡死」。把每个候选映射到
    路线坐标后打分取最优:
      1) 能吸附到路线平台者优先 (角色在平台上, 干扰物多在别处/贴地)
      2) 距上一确认点近者优先 (跟踪, 防止跨帧乱跳别处)
      3) 面积大者优先 (同等条件下取更显眼的)
    选中的写回 hit["x"]/["y"] (供两帧确认), 并缓存
    hit["route"]=(rx,ry,plat) 与 hit["asc"], 供门禁直接使用。
    """
    if hit is None or not hit.get("cands"):
        return
    if host.route_map is None or host.route_base is None:
        return
    from vision.marker import align_base
    dx, dy, asc = align_base(hit.get("crop"), host.route_base)
    hit["asc"] = asc
    if asc < 0.6:
        return
    for c in hit["cands"]:                 # 兼容两类候选字段名
        if "cx" not in c:
            c["cx"] = c.get("x", 0.0)
            c["cy"] = c.get("y", 0.0)
    rmap, prev = host.route_map, host._dot
    base_y = host._base_yellow
    try:                       # 路线 x 范围 (给"出图候选"打罚分用)
        _xmin = min(float(p.x0) for p in rmap.platforms) - 8.0
        _xmax = max(float(p.x1) for p in rmap.platforms) + 8.0
    except (ValueError, AttributeError):
        _xmin = _xmax = None
    best = None
    best_all = None          # 忽略拉黑时的最优 (全部被拉黑就退回它, 别丢点)
    best_in = None           # 只含"在整张图 x 范围内"的候选
    _excl = getattr(host, "_dot_excl", None) or {}
    _now = time.monotonic()
    for c in hit["cands"]:
        rr = rmap.to_route(c["cx"] - dx, c["cy"] - dy)
        plat = rmap.snap_point(rr[0], rr[1], marker=True)
        if prev is not None:
            d = ((c["cx"] - prev[0]) ** 2
                 + (c["cy"] - prev[1]) ** 2) ** 0.5
        else:
            d = 0.0
        # 底图同位置也是黄 -> 静态块(装饰/蘑菇); 只有"底图处非黄"才是活标记
        static = False
        if base_y is not None:
            ix, iy = int(c["cx"] - dx), int(c["cy"] - dy)
            if 0 <= iy < base_y.shape[0] and 0 <= ix < base_y.shape[1]:
                static = bool(base_y[iy, ix])
        # 候选落在整张图的 x 范围之外 (小地图边缘的装饰黄块) -> 重罚,
        # 角色永远不可能站在那里 (实机 x≈273 反复被选中就是它)
        _offmap = 0
        if _xmin is not None and not (_xmin - 8 <= rr[0] <= _xmax + 8):
            _offmap = 2
        k = (0 if c.get("moving") else 1,
             1 if static else 0,
             _offmap,
             0 if plat is not None else 1, d, -c["area"])
        if best_all is None or k < best_all[0]:
            best_all = (k, c, rr, plat)
        if _offmap == 0 and (best_in is None or k < best_in[0]):
            best_in = (k, c, rr, plat)
        # 被 _note_dot_motion 拉黑的候选桶 (静态干扰/不动的点): 3s 内跳过
        if _excl:
            b = (round(c["cx"] / 6.0), round(c["cy"] / 6.0))
            _until = _excl.get(b)
            if _until is not None and _until > _now:
                continue
        if best is None or k < best[0]:
            best = (k, c, rr, plat)
    if best is None:
        best = best_all          # 全被拉黑 -> 用一个, 总比丢点好
    # 图外候选 (小地图边缘的装饰黄块, 实测 x≈184/191) 只准在"图内无候选"时用
    if best_in is not None and best is not None and best[0][2]:
        best = best_in
    if best is None:
        return
    _, c, rr, plat = best
    hit["x"], hit["y"] = c["cx"], c["cy"]
    hit["cand"] = c
    hit["route"] = (rr[0], rr[1], host._dot_plat_of(rr[0], rr[1]))


def note_dot_motion(host, now):
    """反馈式纠错: 按着方向黄点仍不动 -> 该候选是静态干扰(黄蘑菇), 临时拉黑。

    黄点识别在地图含黄蘑菇/黄花时, "最大面积/平台优先"可能锁到静止物上 ->
    黄点坐标恒不动 -> nav 误判「卡死」反复重按/跳。这里用"我们明明在按方向、
    黄点却不动"这一事实把该候选桶拉黑 3s (_pick_dot 跳过它), 逼它换下一个候选;
    真黄点会随角色移动 -> 桶不断变化 -> 不会被拉黑。拉黑到点会自然过期。
    """
    # 过期清理
    for k in [k for k, ex in host._dot_excl.items() if ex <= now]:
        del host._dot_excl[k]
    d = host._dot
    if d is None:
        return
    b = (round(d[0] / 6), round(d[1] / 6))
    lp = host._dot_lock_pos
    moved = (lp is None
             or (d[0] - lp[0]) ** 2 + (d[1] - lp[1]) ** 2 > 9.0)
    if moved or host._dot_lock_bucket != b:
        host._dot_lock_pos = d
        host._dot_lock_bucket = b
        host._dot_lock_t = now
        return
    if (now - host._dot_lock_t >= 1.0 and host.nav is not None
            and host.nav.last_dir is not None and b not in host._dot_excl):
        # 还有别的候选可换才拉黑 (否则全黑 -> 反而无点可用)
        cands = (host._dot_hit or {}).get("cands") or []
        others = [c for c in cands
                  if (round(c.get("cx", c.get("x", 0)) / 6),
                      round(c.get("cy", c.get("y", 0)) / 6)) != b]
        # 黄点已贴平台 x 边缘 -> 走不动是"到边"正常, 不是静态干扰
        plat, rx = host._dot_plat, None
        if host._dot_route:
            rx = host._dot_route[0]
        at_edge = (plat is not None and rx is not None
                   and (abs(rx - plat.x0) <= 15
                        or abs(rx - plat.x1) <= 15))
        host._dot_lock_t = now
        if not others or at_edge:
            return
        host._dot_excl[b] = now + 3.0
        print(f"[dot] 候选({d[0]:.0f},{d[1]:.0f}) 按住"
              f"{host.nav.last_dir}仍不动 — 疑似静态干扰(蘑菇), 临时换候选")


def update_dot(host, frame, hit):
    with host._dot_lock:
        return host._update_dot_locked(frame, hit)



def stabilize_x(host, rx: float, now: float = None, dirn=None) -> float:
    """位置滤波：优先完整 Kalman（world.kalman），否则退回 W5 死区稳定器。"""
    if rx is None:
        return rx
    # ★ 完整 Kalman（InputAwareHorizontalKalman）
    kf = getattr(host, "_kf", None)
    if kf is not None:
        try:
            import time as _t
            return float(kf.update(float(rx), _t.monotonic() if now is None else now, dirn))
        except Exception:                              # noqa: BLE001
            return rx
    if not getattr(host, "_fx_on", False):
        return rx
    try:
        prev = getattr(host, "_fx_prev", None)
        cell = float(getattr(host, "_fx_cell", 1.0) or 1.0)
        rea = float(getattr(host, "_fx_rea", 3.75) or 3.75)
        if prev is None:
            host._fx_prev = rx
            return rx
        dlt = float(rx) - float(prev)
        if abs(dlt) <= cell * 0.5:
            host._fx_hold_n = int(getattr(host, "_fx_hold_n", 0)) + 1
            return prev                       # 同格: 不拉回格心
        if abs(dlt) > rea:
            host._fx_rea_n = int(getattr(host, "_fx_rea_n", 0)) + 1
            host._fx_prev = rx                # 突变(传送/坠落): 重锚
            return rx
        newx = float(prev) + (cell * 0.5 if dlt > 0 else -cell * 0.5)
        host._fx_prev = newx
        return newx
    except Exception:                         # noqa: BLE001
        return rx


def update_dot_locked(host, frame, hit):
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

    # ★ 单源：路线坐标 = 官方 canvas 换算；平台 = 官方台沿归属（兜底纯几何最近）
    if getattr(host, "_single_src", False):
        try:
            rx, ry = host._world_route_from_crop(host._dot[0], host._dot[1])
            plat = host._world_plat_of(rx, ry)
            if plat is None:
                _rn = getattr(host, "_route_plat_nearest", None)
                if callable(_rn):
                    plat = _rn(rx, ry)
            # ★ P2-9: 单源/新路线也走输入感知 Kalman（方向来自按键或导航意图）
            try:
                _dirn = None
                _pr = getattr(host, "prim", None)
                if _pr is not None and hasattr(_pr, "held_dir"):
                    _dirn = _pr.held_dir()
                if not _dirn:
                    _navd = getattr(host, "nav", None)
                    _dirn = getattr(_navd, "last_dir", None) if _navd is not None else None
                # 静止时也喂 Kalman（dirn=None），HUD 才能立刻有实时 x
                rx = stabilize_x(host, rx, now=_now if "_now" in locals() else None,
                                 dirn=_dirn)
            except Exception:                      # noqa: BLE001
                pass
            host._dot_asc = 1.0
            host._dot_rx, host._dot_ry = rx, ry
            host._dot_route = (rx, ry)
            # ★ P2-9: 没开 world.enabled 时，用单源坐标给 st["wc"] 兜底（新页画布要能看到黄点）
            try:
                _st = getattr(host, "st", None)
                if isinstance(_st, dict) and not _st.get("wc"):
                    _st["wc"] = (float(rx), float(ry))
            except Exception:                      # noqa: BLE001
                pass
            _nav2 = getattr(host, "nav", None)
            _air2 = bool(_nav2 is not None and
                         (getattr(_nav2, "mid_air", False)
                          or getattr(_nav2, "airborne", False)))
            host._dot_plat = (getattr(host, "_dot_plat", None) or plat) if _air2 else plat
            try:
                _wu = getattr(host, "_world_update_px", None)
                if callable(_wu):
                    _wu(host._dot[0], host._dot[1])
            except Exception:                      # noqa: BLE001
                pass
            return host._dot_route, host._dot_plat
        except Exception:                          # noqa: BLE001
            pass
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
        # ★ W5: 一维位置校验（同格保持 / 越界推边界 / 突变重锚），只动 x
        _dirn = None
        try:
            _prim = getattr(host, "prim", None)
            if _prim is not None and hasattr(_prim, "held_dir"):
                _dirn = _prim.held_dir()
            if _dirn is None:
                _navp = getattr(host, "nav", None)
                _dirn = getattr(_navp, "last_dir", None) if _navp is not None else None
        except Exception:                              # noqa: BLE001
            _dirn = None
        rx = stabilize_x(host, rx, now=_now, dirn=_dirn)
        host._dot_rx, host._dot_ry = rx, ry
        # 原样位置: 离平台不清空 (nav 落地等待要用)
        host._dot_route = (rx, ry)
        _nav2 = getattr(host, "nav", None)
        _air2 = bool(_nav2 is not None and (getattr(_nav2, "mid_air", False)
                                            or getattr(_nav2, "airborne", False)))
        host._dot_plat = (getattr(host, "_dot_plat", None) or plat) if _air2 else plat
    # ★ W1: 官方几何世界坐标（可选钩子；无该属性/未启用则完全跳过 -> 行为等价）
    try:
        _wp = getattr(host, "_world_update_px", None)
        if callable(_wp) and host._dot is not None:
            _wp(host._dot[0], host._dot[1])            # ★ 裁剪坐标（不依赖底图对齐）
        else:
            _wu = getattr(host, "_world_update", None)
            if callable(_wu) and host._dot_rx is not None:
                _wu(host._dot_rx, host._dot_ry)
    except Exception:                                  # noqa: BLE001
        pass
    return host._dot_route, host._dot_plat


def fresh_route_dot(host):
    """导航走步紧循环专用: 现读一帧 -> 黄点 -> 路线坐标/平台 (Mdd 同款每步重读)。
    拿不到新帧/锚点 -> 返回上次结果 (导航交回主循环等待)。"""
    with host._dot_lock:
        return host._fresh_route_dot_locked()


def fresh_route_dot_locked(host):
    try:
        frame, _, _ = host.cap.latest()
        if frame is None or host.dec.box is None:
            return host._dot_route, host._dot_plat
        hit = host.ppoint.locate(frame, host.dec)
        host._pick_dot(hit)
        return host._update_dot(frame, hit)
    except Exception:  # noqa: BLE001
        return host._dot_route, host._dot_plat


def dot_loop(host):
    """黄点独立刷新: 30Hz 读最新帧 -> 定位 -> 路线坐标/平台。

    以前只在主循环里更新, 主循环被导航走步/扫描拖到 1s/圈时, 黄点也跟着
    1s 才动一次 (用户: "黄点识别有点延迟, 频率也不够高")。
    """
    while not host._dot_stop.is_set():
        time.sleep(0.03)
        _c0 = time.thread_time()
        try:
            host._fresh_route_dot()
        except Exception:  # noqa: BLE001 — 诊断线程不许把挂机带崩
            pass
        try:
            from core.perfprobe import perf as _perf
            _perf.add("dot", time.thread_time() - _c0)
        except Exception:  # noqa: BLE001
            pass

