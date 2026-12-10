# -*- coding: utf-8 -*-
"""exec_jump: 从 Navigator._exec_jump 机械搬出 (重构 Step 5c)

语句逐字符等价, 只把 self. 换成 nav. 句柄; 生命周期独立成文件。
"""
from __future__ import annotations

import time

from nav.executor import _JUMP_ALIGN_GIVEUP_PX, _JUMP_ALIGN_HI, _JUMP_ALIGN_STUCK_S, _JUMP_ALIGN_TOL, _JUMP_EDGE_TOL, _JUMP_TAKEOFF_GRACE


from nav.executor import TO_X, ACT, WAIT

def exec_jump(nav, now, dot, plat):
    s = nav.steps[nav.si]
    x = dot[0]
    align = min(nav.tol, _JUMP_ALIGN_TOL)
    if nav.phase == TO_X:
        # 起跳对位: 目标 = 贴住平台边沿。容差是**单边窗口**:
        #   -3px(太早跳够不到台阶) ~ +8px(已过起跳点/贴边/被怪打退回弹)
        # 再叠加两条兜底, 治"到不了 ±3px 就一直怼着边沿走":
        #   1) 已到(画出来的)平台边沿 (_JUMP_EDGE_TOL)
        #   2) 0.7s 没更近且离起跳点 ≤6px -> 就地起跳 (边沿上就是该跳的地方)
        # 三条都要求**确实站在起跳平台上**: 站在邻台上起跳必落错平台 (台阶
        # 重叠处 1px 之差就是另一个平台) -> 边被罚 -> "无可达目标"来回蹭。
        _dir_right = s["to_x"] >= s["from_x"]
        _toward = (x - s["from_x"]) if _dir_right else (s["from_x"] - x)
        _d = abs(x - s["from_x"])
        if nav._jx_best is None or _d < nav._jx_best - 1.0:
            nav._jx_best, nav._jx_t = _d, now
        _on_src = plat is not None and plat.id == s["platform"]
        _near = False
        if _on_src:
            _near = -align <= _toward <= _JUMP_ALIGN_HI
            if not _near:
                _edge = plat.x1 if _dir_right else plat.x0
                if abs(x - _edge) <= _JUMP_EDGE_TOL:
                    _near = True
            if (not _near and nav._jx_t
                    and now - nav._jx_t >= _JUMP_ALIGN_STUCK_S
                    and _d <= _JUMP_ALIGN_GIVEUP_PX):
                _near = True
                print(f"[nav] 起跳对位卡住 (x={x:.0f} 目标{s['from_x']} 差{_d:.0f}px "
                      f"{now - nav._jx_t:.1f}s没更近) -> 就地起跳")
        if _near:
            nav.phase, nav._t_act = ACT, now
        elif plat is not None and not _on_src:
            # 站在别的平台 (被怪打退/落到邻台): 计划作废, **从当前位置重找路**。
            # 不要"走回去对位" —— 台阶之间回去常是上一道坎, 会贴着坎一直按方向键
            # (用户说的"怼墙")。软失败: 是"人没站到起跳点", 不是"这条边跳不过去",
            # 不给边记账。
            if not nav._mis_t:
                nav._mis_t = now
            elif now - nav._mis_t >= 0.3:      # 持续 0.3s 才认 (平台判定会抖 1px)
                nav._mis_t = 0.0
                return nav._fail_step(now, dot, plat,
                                       f"起跳前站错平台 p{plat.id}≠p{s['platform']} "
                                       f"(x={x:.0f}) -> 从这里重找路",
                                       count=False)
            nav._release_walk()
            nav._t_next = now + 0.05
            return None
        else:
            r = nav._exec_walk(now, dot, plat, target=s["from_x"],
                                align_tol=align)
            if nav.steps[nav.si] is not s:
                return r
            return r     # 仍在对位(未到起跳点): 本 tick 结束, 勿落入 WAIT
    if nav.phase == ACT:
        dirn = "right" if s["to_x"] >= x else "left"
        nav._t_next = now + 0.05
        nav._air = True
        nav._attempts += 1
        nav.phase, nav._t_act = WAIT, now
        nav._t_grace = now           # 起跳时刻 (宽限期基准, 不被慢 tick 顺延)
        nav._jx_best, nav._jx_t = None, 0.0   # 重跳时重新算对位进展
        print(f"[nav] 起跳 #{nav._attempts} {dirn} "
              f"p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}")
        # 方向按住 (空中保持 -> 跳得远) + 点跳(不阻塞); 落地成功则下一步
        # 无缝续接, 起跳没离地则由下面 short_grace 松手重跳
        nav._walk_start(dirn, force=True)   # 起跳: 导航自持移动权
        time.sleep(0.05)      # 方向提前量: 先按住方向再跳, 原地起跳也跳得远/高
        # 跳键按住时长: 每次重试递增加长 (跳得更高更远) -> 够不到的高台阶
        # 前 3 次都失败的问题 (以前固定 95ms 小跳, 重试等于白试)
        _h = nav.jump_hold_ms * (1.0 + 0.45 * max(0, nav._attempts - 1))
        _h = min(_h, 560.0)      # 560ms 封顶 (再长只是白等落地)
        return nav.prim.jump(_h)
    # WAIT: 等落地确认
    if plat is None:
        if now - min(nav._t_act, nav._t_grace) > nav.step_timeout:
            nav._air = False
            return nav._fail_step(now, dot, plat,
                                   f"落地未确认 {nav.step_timeout:.0f}s (悬空?)")
        dirn = "right" if s["to_x"] >= s["from_x"] else "left"
        nav._t_next = now + 0.05
        # 只在起跳弧窗口内按住方向(跳远); 跳失败时继续按住会一路漂出平台边缘,
        # 落不到任何平台上 -> "落地未确认" 无限等
        if now - nav._t_grace < 0.5:
            nav._walk_start(dirn, force=True)       # 空中持续按住 (跳远)
        else:
            nav._release_walk()
        return None
    if plat.id == s["to"]:
        nav._release_walk()          # 落地先松方向, 免得继续顶边缘
        nav._drop_bx, nav._drop_bt = None, 0.0
        nav._air = False
        print(f"[nav] 步 {nav.si + 1}/{len(nav.steps)} 落地 "
              f"p{plat.id} x={dot[0]:.0f} (尝试{nav._attempts})")
        nav._next_step(now, dot, plat)      # 不松方向: 下一步无缝
        return True
    # 受击打断 (被打回/位移): 快速重试, 不计入边失败 (麦嘟嘟 JUMP_HIT_RETRY)
    if nav._recent_hit(now) and plat.id == s["platform"]:
        nav._last_damage_t = 0.0
        nav._release_walk()
        nav.phase, nav._t_act = TO_X, now
        nav._bx, nav._bn, nav._unstuck, nav._repressed = None, 0, False, False
        nav._air = False        # 人已确认在源平台上, 不再算"预期离地"
        nav._t_next = now + nav.hit_settle_s
        nav.stats["hit_retry"] += 1
        print("[nav] 起跳受击打断 -> 快速重试 (不计边失败)")
        nav.set_combat_suppress(now, nav.hit_retry_suppress_s)
        return None
    if now - nav._t_grace < _JUMP_TAKEOFF_GRACE:
        nav._t_next = now + 0.05            # 起跳瞬间: 仍在原地属正常
        return None
    _took_off = (_JUMP_TAKEOFF_GRACE
                 + float(getattr(host, "jump_hold_ms", 320)) / 1000.0)
    if (plat.id == s["platform"] and nav._attempts <= nav.max_retries
            and now - nav._t_grace >= _took_off):
        print(f"[nav] 落回原平台 p{plat.id} -> 重跳 "
              f"({nav._attempts}/{nav.max_retries})")
        nav._release_walk()                 # 松方向, 免得冲出边缘掉下去
        nav.phase, nav._t_act = TO_X, now
        nav._air = False                    # 落回原平台 = 已在地面
        nav._bx, nav._bn, nav._unstuck = None, 0, False
        nav._best_d = None
        nav._t_next = now + 0.15           # 重跳前短停 (0.3 太慢)
        return None
    nav._air = False
    return nav._fail_step(now, dot, plat,
                           f"落错平台 p{plat.id}≠p{s['to']} "
                           f"(尝试{nav._attempts}/{nav.max_retries})",
                           hard=True)

# ---- 走到 from_x -> 走出边缘 -> 落地确认 ----
