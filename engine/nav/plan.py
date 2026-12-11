# -*- coding: utf-8 -*-
"""路线规划/步进（Step 9 从 Navigator 搬出，逐字符等价）

已搬入:
  · on_step_plat(nav, plat, s, x, y)   黄点归属是否可算作"在本步平台"(台阶交界容差 9px)
  · finish_goal(nav, now)              目标到达收尾
  · next_step(nav, now, dot, plat)     推进到下一步
  · begin_step(nav, now)               开始当前步(日志/相位初始化)

约定: nav = Navigator 实例；本步不改任何判定/顺序/阈值。
"""


import time

from nav.executor import TO_X, _step_edge, _step_text

def begin_step(nav, now: float):
    s = nav.steps[nav.si]
    # 只有爬梯步先松方向 (段式微调对位); 其余步保持按住 ->
    # 走路方向不变时不松开, 消除步与步之间的停顿
    if s["op"] == "ladder":
        nav._release_walk()
    nav.state = {"walk": "WALK", "link": "WALK", "ladder": "LADDER",
                  "jump": "JUMP", "drop": "DROP", "portal": "PORTAL",
                  "teleport": "TELEPORT"}.get(s["op"], "WALK")
    nav.phase = TO_X
    nav._t_act = now
    nav._t_next = now                      # 新步立即开始
    nav._attempts = 0
    nav._climb_hits = 0          # 同一步内"挂梯被打断"次数 (>=2 绕开该梯)
    nav._bx, nav._bn, nav._unstuck = None, 0, False
    nav._best_d = None
    nav._t_stuck = 0.0
    nav._t_off = 0.0
    # 软失败判定必须**以步为界**: 跨步累积会把一条好边误升级成真失败
    nav._soft_key, nav._soft_n = None, 0
    nav._mis_t = 0.0
    nav._ladder_tries = 0
    nav._jx_best, nav._jx_t = None, 0.0
    nav._air = False
    # 下跳: ↓+跳 (麦嘟嘟 _execute_down_jump)。先下跳, 不落地再退回"走出边缘"
    nav._drop_jumped = False
    nav._drop_walk_fb = False
    print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} {_step_text(s)}")


def next_step(nav, now, dot, plat):
    # 成功走完一步 -> 这条边是好的: 清掉它的失败计数与惩罚
    # (以前只加不减 -> 时间久了梯子/跳跃边被罚死 = "久了不再攀爬")
    if nav.si < len(nav.steps):
        key = _step_edge(nav.steps[nav.si])
        if key is not None:
            nav._edge_fails.pop(key, None)
            nav.penalties.pop(key, None)
    nav.si += 1
    if nav.si >= len(nav.steps):
        nav._finish_goal(now)
        return
    # 每条边做完就重新规划 (对齐 Mdd: plan_path -> 只执行首条边 -> 重新观察):
    # 计划永远从"人现在实际在哪"出发, 不会拿着过期清单继续走。
    if nav._replan_edge(now, dot, plat):
        return                              # 已切到新计划并 _begin_step
    nav._begin_step(now)


def finish_goal(nav, now):
    # 到站: 不再松方向键 (松了 = 停一下; 巡逻要连贯, 下一步的 walk_start 会接管)
    st = nav.goal
    nav.stats["arrive"] += 1
    print(f"[nav] 到达目标#{nav.goal_i} p{st.platform}@{st.x} — 下一站")
    nav.goal, nav.steps, nav.si, nav.state = None, [], 0, "IDLE"
    nav.phase = None
    nav._t_next = now + 0.02               # 立刻选下一站 (不站桩)


def on_step_plat(nav, plat, s, x, y) -> bool:
    """黄点归属是否可算作"在本步的平台上" (带**台阶交界容差**)。

    相邻台阶交界处黄点归属会 ±1px 抖动 (p4 159..164,y64 与 p5 165..184,y68 交界
    x=164: 黄点 y 抖 3px 就从 p4 翻到 p5), 直接比 id 会判"站错平台" -> 软失败 ->
    重规划又推回原路 -> 在两级台阶之间来回乱走 (实测"站错平台"332 次)。
    容差: x 落在本步平台 x 范围(±1px) **且** 归属平台与本步平台同层 (|dy|<=9,
    排除"上下叠放"的平台: 如 p9 y=26 与 p8 y=57 差 31px 仍严格分开)。
    9px 是为了 7~8px 的真实台阶 (地铁图 p1/p2 只差 7px, 6px 容差下永远判"站错平台"
    -> 同一位置无限重规划 -> 用户看到的"在一个平台来回走")。
    """
    pid = s.get("platform") if s else None
    if plat is None or pid is None:
        return True
    if plat.id == pid:
        return True
    # 刚爬完梯子: 小地图平台归属会滞后, 先信 ladder 的 to 平台 (1.0s)
    if (nav._trust_plat_id is not None and pid == nav._trust_plat_id
            and time.monotonic() < nav._trust_plat_until):
        return True
    p = nav.map.platform(pid)
    if p is None:
        return False
    if not (p.x0 - 1 <= x <= p.x1 + 1):
        return False
    return abs(float(y) - float(p.y)) <= 9
