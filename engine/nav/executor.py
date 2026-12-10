# -*- coding: utf-8 -*-
"""M7a 路线执行 — tick 状态机 (借鉴麦嘟嘟 execute_navigation_step 单步循环)

执行语义 (麦嘟嘟审计文档交叉验证 + §15.6 #1/#2/#4/#22/#23):
  1. 站桩点轮巡: 到达换下一站 (round-robin, 从首站沿序找可达站)
  2. 每 tick 至多一个动作 — 段式走/爬爆发 + 组合跳, 段后回视觉闭环
     (小地图黄点 route 坐标校正) — 串行不变式: 无跨迭代并行长按
  3. 动作前先走到 from_x / 梯位 (自校正, 即便寻路假设的落点有偏差)
  4. 三段日志: 规划 / 步 start+confirm+fail (#4); 失败必带原因
  5. 防卡死阶梯: 解卡跳 -> 单步超时 -> 边失败计数 + 惩罚重寻路
     -> 仍绕不开该边则拉黑该站换目标 (#2, navigation_edge_fail_counts 同款)
  6. mid_air: 空中/爬梯段预期离平台 — loop 的 off-route 门禁此间不计数
     (落地确认或超时后 _air 清除, 真离线仍触发 fail-safe 暂停)

tick 返回值: None=本 tick 无动作 / True=已注入且 ACK ok / False=ACK 失败
(交 loop 的 ACK 看门狗)。逻辑失败 (步失败/换路) 不是 ACK 失败, 返回 None。
"""
from __future__ import annotations

import os
import re
import time
from types import SimpleNamespace

from route.model import RouteError, Station
from route.pathfind import find_route, route_text

# 步内阶段
TO_X = "to_x"          # 走到动作起点 (from_x / 梯位)
ACT = "act"            # 触发动作 (组合跳)
EDGE = "edge"          # 走出平台边缘 (下跳)
CLIMB = "climb"        # 爬梯中
WAIT = "wait_land"     # 等落地确认

_STUCK_PX = 4          # 窗口位移小于该值 = 没动 (px)
_STUCK_REPRESS_S = 1.5  # 没动到该秒数 -> 先重按方向 (2026-10-26: 0.7 太敏感,
                         # 黄点 1px≈8~10 游戏px + 抖动, 正常慢走每 0.7s 就被判"卡死"
                         # -> 满屏重按/解卡跳, 用户观感"很不流畅很呆板"
_STUCK_UNSTUCK_S = 2.5  # 没动持续该秒数 -> 解卡跳 (按时间, 不按帧数)
_STUCK_FAIL_S = 3.5     # 仍持续没动该秒数 -> 步失败
_STUCK_BURSTS = 3       # 帧数下限 (配合时间: 两者都满足才判卡)
_STUCK_FAIL = 8
_LADDER_ALIGN_TOL = 3  # 梯位对齐容差 (对齐麦嘟嘟 LADDER_TRIGGER_TOLERANCE=3;
# route.ladder_trigger_px: 离梯口多近就"边走边跳抓" (路线 px, 默认 9)
# 2026-10-27 用户要求连贯: 平台行走时方向键按住, 路过梯口直接跳+抓,
# 不要停下来左右找位置 (那种对位既呆又经常对不上)
_LADDER_TRIGGER_PX = 4.0
                        # 5px 时 x=206 对梯子 x=203 也算"到位", 抓梯抓空)
_LADDER_REGRAB_MAX = 2      # 爬梯无进展 -> 脱离重抓上限 (麦嘟嘟 DETACH_REGRAB)
_LADDER_CLIMB_PER_PX_MS = 12.0   # (仅段式回退路径使用; 正常路径见下)
# 爬梯=按住不放 + 轮询 (对齐麦嘟嘟 _execute_climb 0x1425e7f70):
#   进入 CLIMB 后 key_down(up/down) **一次**, 循环内 sleep(0.04) 重读坐标,
#   到目标平台高度才 key_up。旧版"段式爆发"(每段 60~300ms 松手) 在游戏里
#   抓梯即掉/根本抓不上 -> y 一格不动 -> 3s 超时 -> 每轮巡白绕 17 步。
_LADDER_POLL_S = 0.04        # 麦嘟嘟常量 task_clicker[143]/[152] = 0.04 (★★★)
_CLIMB_TICK_S = 0.2          # 单次 tick 内轮询上限: 到时交回主循环给战斗/喝药/喝药让路
                             # (键保持按住)。原 0.6s 会让主循环在爬梯期间被占住 0.6s/圈 ->
                             # loop 掉到 ~1.3Hz, 用户实测"上爬梯起跳非常卡顿呆傻"。
_CLIMB_MOUNT_INTERVAL = 0.30  # 抓梯尝试间隔: 一次"对位"或一次"按住↑"算一次
_CLIMB_MOUNT_MAX = 6          # 抓梯尝试上限 (站定 2 + 跳抓 4, 超过 -> 脱离重抓)
_CLIMB_STAND_TRIES = 1        # 只站定试 1 次 (正对时), 不行立刻跳抓
_CLIMB_JUMP_RANGE = 8.0       # 离梯子这么近就直接跳抓 (不需要精确站位; 路线 px)
_CLIMB_JUMP_FORCE = 4         # 走到第几次还没靠近也强跳 (只走不跳 = 死循环)
_CLIMB_JUMP_HOLD_MS = 300.0   # 跳抓时跳键按住时长 (95ms 短跳只升 1px, 够不到绳梯)
                              # 2026-10-25 按麦嘟嘟反编译重写: `_execute_climb` 全程
                              # 只 key_down(↑/↓)+0.04s 轮询, **没有任何跳抓**; 我们之前
                              # 7 次站定扫描+4 次跳抓会把人越带越偏 (日志 x=119→132)
_CLIMB_MOUNT_PX = 6          # "挂上了"的位移判据(px): 黄点 y 本身抖 ±2~3px, 4px 会把
_CLIMB_RISE_PX = 2.0         # 有 2px 向上位移就先按住 ↑ 等确认 (别再跳)
_CLIMB_TAKEOFF_OFFSET = 6.0  # 正对梯子时先退到一侧 6px 再朝它跳 (原地跳挂不上)
_CLIMB_MOUNT_HOLD_S = 0.35   # 挂上判定要"保持"这么久: 跳抓的弧线会让黄点瞬间上移几 px,
                             # 1 帧就认"已挂上" -> 松手/把已挂上的自己踢下来/假到达
                             # (实机: '已挂上 y=43' 下一行 '到达爬梯(顶端宽限) y=48')
                             # 抖动/原地小跳误判成"已挂上" -> 不再跳抓、只按住 ↑ ->
                             # 站在平台上永远抓不上, 1.5s 后判停滞再换路 (实测"呆傻")
_CLIMB_ARRIVE_TOL = 2         # 到达判定: |y - 目标平台 y| <= 2 (吸收黄点 ±1~2px 抖动;
                              # 1px 太紧 -> 站立时 y 抖到 33 就永远判不到 -> 触发重跳抓 -> 掉下来)
_CLIMB_STABLE_S = 0.15        # 高度到位后 y 稳定该秒数才认到达 (还在爬不算)
_CLIMB_TOP_BAND = 14          # 距目标 <= 该值 = "顶端区": 停滞时**不跳抓** (跳 = 从梯顶掉下来);
                               # 2026-10-27: 8 -> 14。实测黄点比平台线低 5~7px, 8 时
                               # 人已经在梯顶(按↑不动了)却被判"未到顶" -> 重跳抓 -> 掉下来
                               # -> 再爬 = 用户看到的"卡在绳梯上"
                              # 也只有这个距离内的停滞才允许"宽限到达"
                              # (不加限制会把 y=56/目标26 也判"到达" -> 后续全乱)
_CLIMB_TOP_STALL_S = 1.5      # 顶端区停滞超过该秒数 -> 按到达处理 (多半差几 px/未下梯)
_CLIMB_STALL_S = 0.9          # 未到顶却停滞该秒数 -> **重新跳抓** (假挂上/抓空/滑回);
                              # 比"软失败->换路->走开再走回来"快得多 (实测那样要好几秒)。
                              # 别小于 1.0: 实机爬梯约 5px/s, 0.8s 才 4px, 黄点取整后
                              # 可能"看着没进展" -> 误判停滞 -> 白跳抓一次
_CLIMB_STALL_MAX = 2          # 单次爬梯允许的重抓次数 (超过才软失败, 防死循环)
_BAD_GOAL_RETRY_S = 90.0     # 目标"拉黑"保留秒数: 到期自动重新纳入巡逻
                             # (以前永不过期 -> 少数目标被拉黑后巡逻序越走越少 =
                             #  用户说的"挂久了忘了路线, 只在几级台阶上来回走")
_CLIMB_DISMOUNT_S = 0.25      # 到达后再按住 ↑ 一小会儿: 让游戏完成"梯顶下梯"动作 (0.25s: 0.12 偏短, 常没跨上平台)
_LADDER_TIMEOUT_S = 12.0      # 爬梯步总超时。实机爬梯约 5px/s, 本图梯子高 31px -> 一段
                              # 要 6s 上下, 旧的 6.0 会把"正常但慢"的攀爬判超时 (日志
                              # 反复 "爬梯超时 6s y=40→26" -> 目标被拉黑 -> 上层平台去不了)。
                              # 卡住的情况由 _CLIMB_STALL_S(停滞重抓) 兜, 不会白等 12s。
_JUMP_ALIGN_TOL = 3    # 起跳前对位容差 (太早跳够不到台阶): 允许"早 ≤3px"
_JUMP_ALIGN_HI = 8     # 允许"已过起跳点 ≤8px"也算到位 (贴边/被怪打退后的回弹都在这窗口内)
_JUMP_EDGE_TOL = 4     # 已到(画出来的)平台边沿就算对位完成 (边沿就是起跳点)
_JUMP_ALIGN_STUCK_S = 0.7   # 对位无进展该秒数 -> 就地起跳 (别一直怼着边沿走)
# 走步紧循环 (对齐 Mdd _walk_to_x: 30ms 走一小步 + 每步重读黄点):
# 单次 tick 内最多走这么久就交回主循环 (给战斗/喝药/拾取让路); 小步时长越小越平滑。
_WALK_SEG_MS = 30.0
_WALK_TIGHT_S = 0.45      # 0.45s ≈ 45px, 够一次覆盖到大部分走段/对位; 再长会饿着战斗
# 就地起跳的最大距离: 原来 10px 和"走路到达容差 tol_px=10"撞车 —— 走路把人停在离起跳点
# 9px 处就算"到达", 起跳对位却只收"已过≤8px" -> 于是走不进去就"就地起跳"硬跳 -> 落错平台 ->
# 这条边失败3次被惩罚/4次降级简易巡逻 -> "无可达目标 -> 本平台来回蹭"(= 用户说的"变蠢")。
# 收到 6px: 差得多就继续对位走过去, 别把"离得不算远"当"到地方了"。
_JUMP_ALIGN_GIVEUP_PX = 6
_JUMP_TAKEOFF_GRACE = 0.2  # 起跳后该秒内仍在原平台属正常 (未离地才重跳)


def _shift_goal(goal, x: int):
    """把目标平移到本平台另一端的 x (保持原类型: Station / 平台巡逻点 SimpleNamespace)

    站桩点有 .y, 无站桩时 platform_patrol_points 返回的 SimpleNamespace 没有 .y —
    不能硬造 Station, 否则 AttributeError (曾把整个挂机搞崩)。
    """
    d = dict(vars(goal))
    d["x"] = int(x)
    if isinstance(goal, Station):
        return Station(d["id"], d["platform"], d["x"], d.get("y", 0))
    return SimpleNamespace(**d)


def _step_edge(s):
    """步对应的边 key (walk 平台内步无数据边 -> 用伪 key, 失败照样拉黑换站)"""
    if s.get("edge"):
        return s["edge"]
    if s["op"] in ("walk", "link"):
        return ("walk", s.get("platform"), s.get("to_x"))
    return None


def _step_text(s):
    op = s["op"]
    if op == "walk":
        return f"走 p{s['platform']}→{s['to_x']}"
    if op == "link":
        return f"平接 p{s['platform']}→p{s['to']} ({s['from_x']}→{s['to_x']})"
    if op == "ladder":
        return f"绳梯 p{s['platform']}→p{s['to']} x={s['x']}"
    if op == "jump":
        return f"起跳 p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}"
    return f"下跳 p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}"


class Navigator:
    def __init__(self, rmap, route_cfg, prim, dot_src=None, can_move=None):
        # dot_src: 返回新鲜 (路线坐标, 平台) 的回调 —— 走步紧循环每 30ms 重读一次
        # (对齐 Mdd _walk_to_x)。None = 用调用方传进来的坐标, 走一步就交回主循环
        # (离线测试路径)。
        self._dot_src = dot_src
        self._can_move = can_move
        self.map = rmap
        self.prim = prim            # core.primitives.Primitives (注入原语)
        rt = route_cfg or {}
        self.burst_s = float(rt.get("burst_ms", 100)) / 1000.0
        self.air_ms = float(rt.get("air_ms", 260))
        # 路线起跳的跳键按住时长 (ms): 游戏长按跳更高更远; 95ms 小跳上不了高台阶
        self.jump_hold_ms = float(rt.get("jump_hold_ms", 310))
        self.degraded_until = 0.0    # 路线边反复失败 -> 简易巡逻兜底的截止时刻
        self._dead_ladders = set()   # 连续失败到上限的梯子 (本次会话优先绕开)
        # 爬梯刚上来时小地图吸附会滞后 1~2px, 平台归属可能还是下面那条 ->
        # 先信 ladder 的 to 平台 (信任窗 1.0s), 免得判"站错平台"又走回去
        self._trust_plat_id = None
        self._trust_plat_until = 0.0
        self._hit_mount_ignore = False   # 挂梯扫描中已提示过"挨打也继续"
        self.combat_hold_until = 0.0     # 战斗占移动权/停步打的截止时刻 (此间不判卡死)
        self._aside_n = 0                 # 本轮已经"退到一侧"几次 (>=2 就别再退, 直接跳)
        self._gap = 0.20                  # 抓梯动作间隔: 走位 0.2 / 站定 0.55 / 跳完 ~1.0
        self._climb_side = 0             # 兼容旧字段 (跳抓不再依赖精确左右站位)
        # 连贯跳爬: 离梯口多近就保持方向键直接跳 (0 = 关, 回到"停稳再跳")
        try:
            self.ladder_trigger_px = float(
                rt.get("ladder_trigger_px", _LADDER_TRIGGER_PX) or 0.0)
        except (TypeError, ValueError):
            self.ladder_trigger_px = _LADDER_TRIGGER_PX
        self._climb_mom = None           # 连贯跳抓: 当前按住的方向 (跳完即清)
        try:
            # route.ladder_jump_range: 离梯子多近就直接跳抓 (路线 px, 默认 8)
            self.climb_jump_range = float(
                rt.get("ladder_jump_range", _CLIMB_JUMP_RANGE)
                or _CLIMB_JUMP_RANGE)
        except (TypeError, ValueError):
            self.climb_jump_range = _CLIMB_JUMP_RANGE
        try:
            self.climb_jump_offset = float(
                rt.get('ladder_jump_offset', _CLIMB_TAKEOFF_OFFSET)
                or _CLIMB_TAKEOFF_OFFSET)
        except (TypeError, ValueError):
            self.climb_jump_offset = _CLIMB_TAKEOFF_OFFSET
        try:
            # route.ladder_jump_hold_ms: 跳抓时跳键按住时长 (越长跳越高)
            self.climb_jump_hold_ms = float(
                rt.get("ladder_jump_hold_ms", _CLIMB_JUMP_HOLD_MS) or _CLIMB_JUMP_HOLD_MS)
        except (TypeError, ValueError):
            self.climb_jump_hold_ms = _CLIMB_JUMP_HOLD_MS
        self.tol = float(rt.get("tol_px", 5))
        self.step_timeout = float(rt.get("step_timeout_s", 6.0))
        self.max_retries = int(rt.get("max_retries", 3))
        self.max_edge_fails = int(rt.get("max_edge_fails", 2))
        self.penalty_cost = float(rt.get("penalty_cost", 400))
        # 起跳弧线期容差: air_grace 内非目标平台不认 (起跳初期 y 仍贴原平台
        # 吸附带, 当"落回"处理会误重试)
        self.air_grace = float(rt.get("air_grace_s", 1.0))
        self.portal_key = str(rt.get("portal_key", "up"))
        # 走路卡死是否解卡跳 (false=只重按方向不乱跳; 便于单平台巡逻/排查)
        self.stuck_jump = bool(rt.get("stuck_jump", True))
        self.teleport_key = str(rt.get("teleport_key", "teleport"))
        # ---- 下跳起跳宽限 / 边缘撞墙判定 (2026-12-09) ----
        # ↓+跳 之后 dot 可能还吸附在源平台上 1~2 帧: 以前一看到 plat==源平台
        # 就判"下跳没穿透" -> 误切退回边缘 -> 在墙边反复顶。这里给一段真实起跳宽限。
        self.drop_grace_s = float(rt.get("drop_grace_s", 0.35) or 0.0)
        # 走出/退回边缘时"顶着墙不动"的判定: 超过这个时长 x 没变 -> 提前失败
        self.drop_stall_s = float(rt.get("drop_stall_s", 0.6) or 0.0)
        # 走出边缘(EDGE)期间"禁刀"的时长上限: 超过就恢复出刀 (边缘卡住不至于干挨打)
        self.drop_edge_suppress_s = float(rt.get("drop_edge_suppress_s", 1.5) or 1.5)
        self._drop_bx = None        # EDGE 段 x 参考 (停滞检测)
        self._drop_bt = 0.0
        # 朝向回传: loop 装配时接 self._set_facing, 按住/重按方向成功即刻同步账本
        self.on_direction = None

        # 路线执行状态
        self.state = "IDLE"      # IDLE | WALK | LADDER | JUMP | DROP
        self.phase = None        # TO_X | ACT | EDGE | CLIMB | WAIT
        self.steps: list = []
        self.si = 0              # 当前步下标
        self.goal = None         # 当前目标站桩点
        self.goal_i = -1
        self._bad_goals: set = set()
        self._bad_until: dict = {}   # {目标下标: 到期时刻} — 拉黑带期限, 过期自动重试
        self.penalties: dict = {}    # {("link"|"ladder"|"walk", ...): 附加成本}
        self._edge_fails: dict = {}
        self._air = False        # 空中/爬梯中 (离平台属预期)
        self._attempts = 0       # 当步动作尝试数 (解卡跳/重起跳)
        self._t_act = 0.0        # 当前阶段起始时刻 (可被"门禁暂停"顺延)
        self._t_off = 0.0
        self.paused_hint = False   # 主循环每 tick 置: 这次没跑导航是不是因为门禁暂停        # "有定位但没吸到平台"的起始时刻 (离平台超时用)
        self._t_grace = 0.0      # 动作真正发生的时刻 (永不顺延: 起跳弧线宽限期用它,
                                 #  否则主循环慢到 >1.2s/圈时宽限被每 tick 顺延 -> 永远等不到重跳)
        self._t_next = 0.0       # 下一次允许动作时刻 (爆发节流)
        self._t_last_tick = 0.0
        self._t_penalty_decay = 0.0  # 边惩罚衰减计时 (每 60s 减半)
        self._bx = None          # 上一爆发时的 x (卡死判定; 爬梯中存 y)
        self._bn = 0
        self._best_d = None      # 窗口内离目标最近距离 (抖动免疫的卡死判据)
        self._unstuck = False
        self._repressed = False  # 卡死窗口内是否已重按过方向
        self._t_stuck = 0.0      # 卡死窗口起点时刻 (按时间判卡)
        self._t_off = 0.0        # 离平台起始时刻 (超时重寻路)
        self._ladder_tries = 0
        self._edge_dir = None        # 下跳选定的出边缘方向 (每步复位)   # 爬梯脱离重抓计数
        self._climb_dir = None   # 当前按住的爬梯方向 (跨 tick 保持)
        self._climb_last_y = None    # 上次有进展的 y
        self._climb_progress_t = 0.0  # 上次有进展的时刻
        self._climb_mounted = False  # 是否已挂上梯子 (y 开始变化)
        self._climb_ref_y = None     # 进入 CLIMB 时的 y (判"挂上"基准)
        self._climb_mounts = 0       # 跳抓尝试计数
        self._climb_stalls = 0       # 单次爬梯内"未到顶停滞 -> 重抓"次数 (上限见常量)
        self._t_mount = 0.0          # 上次跳抓时刻
        self._climb_top_y = None     # 顶端区 y 稳定判定
        self._climb_top_t = 0.0
        self._jx_best = None     # 起跳对位: 窗口内离起跳点最近距离 (判"对位卡住")
        self._jx_t = 0.0         # 起跳对位: 最近一次更近的时刻
        self.last_dir = None     # 本 tick 行走方向 (loop 回传 _facing)
        self._warned_nostation = False
        self._warned_noreach = False
        self._dead_end_t: dict = {}   # 死胡同提示节流 {平台id: 上次打印时刻}
        # 起跳/下跳自动补回程 (pathfind 同规则) — 启动提示一条, 免得用户以为"没按路线走"
        if self.map.params.get("auto_reverse", True):
            _rev = sum(1 for l in self.map.links if l.kind in ("jump", "drop"))
            if _rev:
                print(f"[nav] 起跳/下跳自动补回程 {_rev} 条 "
                      f"(只画上跳即可, 回程自动走回边沿/往回跳) "
                      f"— route.auto_reverse: false 可关")
        # 目标 = 巡逻点。**优先用户画的「站桩点」**, 没画才用自动平台端点。
        # patrol_order: id=按平台编号 p0→p1→…→pN→p0 固定循环 (默认, 行为可预期);
        #               auto=沿画好的连接/绳梯 DFS 顺路走 (旧行为)。
        _pmode = str(rt.get("patrol_order", "id") or "id").lower()
        _st = list(self.map.stations)
        if _st:
            from route.patrol import platform_visit_order
            _rank = {pid: i for i, pid in enumerate(
                platform_visit_order(self.map, _pmode))}
            if str(rt.get("station_order", "auto")).lower() != "draw":
                _st.sort(key=lambda s: (_rank.get(s.platform, 10 ** 6), s.x))
            self._goals = _st
            print(f"[nav] 巡逻点序 (站桩点 {len(_st)} 个, 顺序={_pmode}): "
                  + " → ".join(f"p{s.platform}@{s.x}" for s in self._goals[:12])
                  + (" …" if len(self._goals) > 12 else ""))
        else:
            # 无站桩点 -> 自动平台巡逻点序 (每平台按序出点)
            from route.patrol import platform_patrol_points
            self._goals = platform_patrol_points(self.map, mode=_pmode)
            if self._goals:
                print(f"[nav] 巡逻点序 (自动 {len(self._goals)} 个, 顺序={_pmode}"
                      f" — 路线页「站桩」工具点 1~2 个可改成你指定的点): "
                      + " → ".join(f"p{g.platform}@{g.x}" for g in self._goals[:14])
                      + (" …" if len(self._goals) > 14 else ""))
        self.stats = {"arrive": 0, "step_fail": 0, "reroute": 0, "unstuck": 0,
                      "repress": 0, "hit_retry": 0}
        # 受击信号 (loop 检测到 HP 骤降时调 note_damage): 跳跃/下落/爬梯中被
        # 打断 -> 快速重试且不计入边失败 (麦嘟嘟 *_HIT_RETRY / RECENT_DAMAGE)
        self._last_damage_t = 0.0
        self.hit_recent_s = float(rt.get("hit_recent_s", 1.5))
        self.hit_settle_s = float(rt.get("hit_settle_s", 0.4))
        # 攻击刚打过 (游戏里攻击动作会定住角色 ~0.6-0.8s) -> 这段时间的"没动"
        # 不算卡死: 否则边打边走时每 1-2s 就误判卡死 -> 无意义解卡跳 + 步失败换路
        self._last_atk_t = 0.0
        self.atk_settle_s = float(rt.get("atk_settle_s", 0.9))

        self._mis_t = 0.0               # 站错平台的起始时间 (持续一小段才认, 防黄点抖动误判)
        self._soft_key = None           # 软失败活锁检测: 上一次软失败的位置/步
        self._soft_n = 0
        # 过渡动作战斗协同 (对齐麦嘟嘟 nav_combat_suppress_until)
        self.combat_suppress_until = 0.0
        self.hit_retry_suppress_s = float(rt.get("hit_retry_suppress_s", 0.9))

    def _release_walk(self):
        try:
            self.prim.walk_stop()
        except Exception:
            pass

    def _release_direction(self):
        """只松开普通方向键，保留爬梯键（战斗占权时不能把角色拽下梯）。"""
        if not getattr(self.prim, "held_dir", None):
            return
        # 必须走 Primitives 的加锁实现: 直接 inj.key_up + 改 _held_dir 会和
        # 20Hz 攻击线程 (walk_tap/walk_stop) 抢同一份账本 -> 按键与账本失步
        try:
            self.prim.release_direction()
        except AttributeError:           # 测试桩没有该方法
            try:
                self.prim.inj.key_up(self.prim.held_dir)
            finally:
                self.prim._held_dir = None

    def _notify_direction(self, dirn) -> None:
        """按住/重按方向成功后把朝向同步给 loop (avoid _facing 账本与实际脱节)"""
        if dirn not in ("left", "right"):
            return
        if getattr(self, "on_direction", None) is None:
            return
        try:
            self.on_direction(dirn)
        except Exception:                              # noqa: BLE001
            pass

    def _walk_start(self, dirn: str, force: bool = False) -> bool:
        try:
            ok = bool(self.prim.walk_start(dirn, force=force))
        except TypeError:                  # 测试桩没有 force 形参
            ok = bool(self.prim.walk_start(dirn))
        if ok:
            self.last_dir = dirn
            self._notify_direction(dirn)
        return ok

    def _walk_repress(self, dirn: str, force: bool = False) -> bool:
        try:
            ok = bool(self.prim.walk_repress(dirn, force=force))
        except TypeError:                  # 测试桩没有 force 形参
            ok = bool(self.prim.walk_repress(dirn))
        if ok:
            self.last_dir = dirn
            self._notify_direction(dirn)
        return ok

    def _movement_allowed(self):
        """外部（战斗）是否允许导航移动；跨平台动作由导航自己持有移动权。"""
        state = str(self.state).upper()
        if state == "LADDER":
            return True
        # ★ 只有**真的离地**才由导航独占移动权; DROP/to_x|edge|wait 起跳宽限期内
        #   人还踩在平台上, 必须交回外部(can_move)判定, 否则会绕开战斗让路--
        #   - 表现为"刚按完下跳就抢着出刀/转身空挥"
        # JUMP/DROP 是导航自己的跨平台步：无论真空中还是地面边缘段，导航都要能走。
        # 战斗层另有门禁（loop.ground_edge_move 期间不出刀），两者互不冲突。
        if state in ("JUMP", "DROP") and (self.airborne or self.ground_edge_move):
            return True
        if self._can_move is None:
            return True
        try:
            return bool(self._can_move())
        except Exception:
            return True

    def _yield_to_movement_lock(self, now: float) -> bool:
        """导航被战斗占权时只释放方向并冻结当前步，不推进 si / 不重规划。"""
        if self._movement_allowed():
            return False
        self._release_direction()
        self._t_act = now
        self._bx, self._bn, self._unstuck, self._t_stuck = None, 0, False, 0.0
        self._best_d = None
        return True

    def note_damage(self, now: float) -> None:
        """loop 检测到 HP 骤降 -> 记一次受击 (供转移动作做受击重试)"""
        self._last_damage_t = now

    def note_attack(self, now: float) -> None:
        """loop 注入过一次攻击 -> 记时间 (攻击定住角色的期间不判卡死)

        停步打时导航被压制、位置本来就不会变 -> 顺手把卡死窗口重开, 否则恢复后
        会拿"停步打的时长"判卡死 (实测冒出 "卡死 1.2s没动 -> 解卡跳")。
        """
        self._last_atk_t = now
        self._bx, self._bn, self._unstuck, self._repressed = None, 0, False, False
        self._best_d = None
        self._t_stuck = now

    def _recent_hit(self, now: float) -> bool:
        return (self._last_damage_t > 0.0
                and now - self._last_damage_t <= self.hit_recent_s)

    # ---------- 对外 ----------
    @property
    def mid_air(self) -> bool:
        """空中/爬梯段 — loop 据此暂停 off-route 计数 (预期离平台)"""
        return self._air

    @property
    def drop_critical(self) -> bool:
        """**下跳关键瞬间**：走出边缘 / 刚按完 ↓+跳 的起跳宽限。

        只有这两个窗口才值得全禁刀（转身会破坏轨迹）。走向边缘(TO_X)阶段
        人还在地面走路，允许"先转身再打"；否则整段 DROP 全程禁刀 = 在怪堆里干站。
        """
        if str(self.state).upper() != "DROP":
            return False
        _now = getattr(self, "_tick_now", None)
        if _now is None:
            import time as _t
            _now = _t.monotonic()
        if self.phase == EDGE:
            # ★ 只抑制"刚踏出边缘"的一段 (默认 1.5s)。实测边缘顶墙/没穿透时会在 EDGE
            #   往复十几秒, 整段禁刀 = 在怪堆里白挨打 (日志连续几十行"下跳关键瞬间")
            _cap = float(getattr(self, "drop_edge_suppress_s", 1.5) or 0.0)
            if _cap <= 0.0:
                return True
            return (_now - float(getattr(self, "_t_act", 0.0) or 0.0)) < _cap
        return self.ground_edge_move and self.phase == WAIT

    @property
    def airborne(self) -> bool:
        """**真的离地**（跳跃弧线中 / 下跳已离平台），不含地面边缘与起跳宽限期。"""
        if not self._air:
            return False
        if str(self.state).upper() not in ("JUMP", "DROP"):
            return False
        return not self.ground_edge_move

    @property
    def ground_edge_move(self) -> bool:
        """**仍在地面上**走向/走出平台边缘（下跳与走边缘的前半段）。

        与 mid_air 的区别：mid_air 表示"预期离平台"（loop 用来暂停 off-route 计数），
        本属性只关心"脚是不是还踩在平台上"，供战斗层判断能不能安全转身出刀。
        """
        st = str(self.state).upper()
        if st not in ("JUMP", "DROP"):
            return False
        if self.phase not in (TO_X, EDGE, WAIT):
            return False
        # 已按过 ↓+跳 且不是"下跳没穿透退回边缘" -> 真的离地了
        if (self.phase == EDGE and getattr(self, "_drop_jumped", False)
                and not getattr(self, "_drop_walk_fb", False)):
            return False
        # ★ WAIT 起跳宽限期: 刚按完 ↓+跳 的 drop_grace_s 内, dot 可能还没离地,
        #   这段时间仍算"在地面"(战斗不能跳过转身, 导航也不能无条件抢移动权)
        if self.phase == WAIT:
            if not (getattr(self, "_drop_jumped", False)
                    and not getattr(self, "_drop_walk_fb", False)):
                return True                       # 还没按 ↓+跳 / 已退回边缘 -> 地面
            _now = getattr(self, "_tick_now", None)
            if _now is None:
                import time as _t
                _now = _t.monotonic()
            # 起跳宽限内 dot 可能还没离地 -> 仍按地面处理; 宽限过后才是真下跳
            return (_now - float(getattr(self, "_t_grace", 0.0))) < self.drop_grace_s
        return True

    @property
    def in_transition(self) -> bool:
        """当前步是否为跨平台动作 (起跳/下跳/平接) — loop 据此先清怪再执行"""
        if not self.steps or self.si >= len(self.steps):
            return False
        return self.steps[self.si].get("op") in ("jump", "drop", "link")

    # ---------- 过渡动作前后的战斗协同 (对齐麦嘟嘟) ----------
    def set_combat_suppress(self, now: float, seconds: float) -> None:
        """对齐 `set_navigation_combat_suppress`: 通知战斗层"这段时间别打"。

        麦嘟嘟在两种场合用它 (常量 `nav_combat_suppress_until`):
          1) 受击重试后 (`JUMP_HIT_RETRY_COMBAT_SUPPRESS_SEC` /
             `LADDER_HIT_RETRY_COMBAT_SUPPRESS_SEC`) —— 刚被打断又立刻锁怪,
             会"再打再掉";
          2) 过渡动作点附近 (`TRANSITION_ACTION_POINT_ATTACK_SUPPRESS_RANGE`)
             —— 快走到起跳/爬梯点时停步挥空, 永远对不上位。
        """
        until = float(now) + max(0.0, float(seconds))
        if until > self.combat_suppress_until:
            self.combat_suppress_until = until

    def combat_suppressed(self, now: float) -> bool:
        """战斗层查询: 现在是否处于导航要求的"别打"窗口"""
        try:
            return float(now) < float(self.combat_suppress_until)
        except (TypeError, ValueError):
            return False

    @property
    def clear_before_action(self) -> bool:
        """是否处在"过渡动作之前" —— loop 据此先清怪再走。

        跳/下跳/平接: 整段都算 (走到边沿前清怪);
        爬梯: **只在还没上梯的对位阶段**算 —— 挂上以后清怪会打断爬升 (会掉下来);
        传送门/瞬移: 对位阶段同样适用。
        """
        if not self.steps or self.si >= len(self.steps):
            return False
        op = self.steps[self.si].get("op")
        if op in ("jump", "drop", "link", "portal", "teleport"):
            return True
        return op == "ladder" and self.phase == TO_X

    @property
    def action_point_x(self):
        """当前过渡动作的出发点 x (没有则 None) — 动作点附近抑制攻击用"""
        if not self.steps or self.si >= len(self.steps):
            return None
        s = self.steps[self.si]
        if s.get("op") in ("jump", "drop", "ladder", "portal", "teleport"):
            return s.get("from_x")
        return None

    # ------------------------------------------------------------ 只读快照
    def intent(self):
        """-> NavIntent（ActionArbiter 唯一可读入口；本步只读，不接管判定）。"""
        from nav.intent import NavIntent
        st = str(self.state).upper()
        return NavIntent(
            state=st,
            phase=self.phase,
            in_transition=bool(st in ("LADDER", "JUMP", "DROP")),
            mid_air=bool(self._air),
            airborne=bool(self.airborne),
            on_ladder=bool(getattr(self, "_climb_mounted", False)),
            ground_edge=bool(self.ground_edge_move),
            edge_critical=bool(self.drop_critical),
            last_dir=getattr(self, "last_dir", None),
            paused=bool(getattr(self, "paused_hint", False)),
            combat_hold=bool(getattr(self, "combat_hold_until", 0.0)),
            attack_forbidden=bool(st in ("PORTAL", "TELEPORT")
                                 or getattr(self, "_climb_mounted", False)),
            clear_before_action=bool(self.clear_before_action),   # property, 不能调用
        )

    def tick(self, now: float, dot, plat):
        """执行一步 -> None (无动作) | True/False (注入 ACK)"""
        self._tick_now = now          # 本 tick 时间基准 (供地面/空中派生属性用)
        self.last_dir = None
        # 被门禁暂停过 (tick 间隔大) -> 阶段计时重开, 冻结期不计超时
        # 阈值放到 1.2s: 怪物模板扫描会让循环周期到 ~0.4s, 0.5 会把"慢循环"
        # 误当"暂停"->判卡窗口每 tick 被清 -> 永远判不出卡(实机撞墙不跳)
        # 2026-10-24 审查修 P1-7: 光看间隔不够 —— 主循环**持续** >1.2s 时(调试图/
        # 扫描/注入阻塞)每 tick 都在清计时, 步超时与卡死判定永远攒不满。现在要求
        # 主循环显式告诉我们"这次没跑导航是因为暂停"(paused_hint), 慢循环不清计时。
        if self._t_last_tick and now - self._t_last_tick > 1.2:
            self._release_walk()
            if getattr(self, "paused_hint", False):
                self._t_act = now
                # 门禁暂停(丢帧间隙)期间没在走: 卡死窗口重开, 防"暂停时长"被算成卡死
                # (只顺延 _t_act: 起跳宽限期 _t_grace 不顺延, 慢循环也必须能走到重跳)
                self._bx, self._bn, self._unstuck, self._t_stuck = None, 0, False, 0.0
                self._best_d = None
        self._t_last_tick = now

        # 边惩罚随时间衰减 (防"久了不再攀爬"): 每 60s 减半, 失败计数同步递减。
        # 只有加不减时, 梯子/跳跃边失败几次后成本被罚到极高 -> 寻路永久绕开它。
        if now - self._t_penalty_decay >= 60.0:
            self._t_penalty_decay = now
            _nb = len(self.penalties)
            for k in list(self.penalties):
                self.penalties[k] *= 0.5
                if self.penalties[k] < 1.0:
                    del self.penalties[k]
            for k in list(self._edge_fails):
                self._edge_fails[k] -= 1
                if self._edge_fails[k] <= 0:
                    del self._edge_fails[k]
            if _nb and len(self.penalties) != _nb:
                print(f"[nav] 边惩罚衰减: {_nb} -> {len(self.penalties)} 条")

        # 不在爬梯阶段却还按着爬梯键 (换路/到达/受击后的残留) -> 立即松开,
        # 否则角色会一直往上/下爬 ("原地呆住" 的一种)
        if self.phase != CLIMB and self._climb_dir is not None:
            self._climb_release()

        if not self._goals:
            if not self._warned_nostation:
                self._warned_nostation = True
                print("[nav] 路线无平台/站桩 — 改用简易巡逻 (不再干站)")
            # 2026-10-25: 没有站桩点也别站着 —— 交给主循环的简易巡逻 (本平台来回走+打怪)
            self.degraded_until = max(self.degraded_until, now + 20.0)
            return None

        if self.state == "IDLE":
            if dot is None or plat is None:
                return None                     # 等 loop 定位 (门禁负责拦)
            if not self._pick_goal(now, dot, plat):
                # 2026-10-25 修"在梯下面发呆": 站桩点全部不可达 (梯子被绕开/全黑) 时
                # 以前 return None = 站着不动, 用户看到的就是"发呆"。
                # 交给主循环的简易巡逻 (本平台来回走 + 打怪), 20s 后自动再试路线。
                if not self._goals or len(self._bad_goals) >= len(self._goals):
                    self.degraded_until = max(self.degraded_until, now + 20.0)
                return None
        elif not self._air and dot is None:
            self._t_act = now                   # 常规等待: 冻结步超时
            return None
        elif not self._air and plat is None:
            # 2026-10-24 审查修: 原来这里把 _t_act=now 冻结超时, 于是"有定位但没
            # 吸到平台"(跨缝/落点没覆盖/吸附丢失)时该步既不失败也不重规划 -> 停摆。
            # 但也不能直接把 plat=None 丢给 _exec (会让各分支反复解卡)。
            # 折中: 单独累计"离平台"时长, 到 step_timeout 判这一步失败 -> 重规划。
            if self._t_off <= 0.0:
                self._t_off = now
            if now - self._t_off >= self.step_timeout:
                self._t_off = 0.0
                self._t_act = now
                return self._fail_step(now, dot, plat,
                                       f"离平台 {self.step_timeout:.0f}s 未吸附")
            self._t_act = now
            return None
        elif dot is None:
            return None                         # 空中/爬梯丢定位: 超时照走
        self._t_off = 0.0
        if now < self._t_next:
            return None
        return self._exec(now, dot, plat)

    # ---------- 目标与寻路 ----------
    def _pick_goal(self, now, dot, plat) -> bool:
        """round-robin 选下一个可达站桩点并寻路 (惩罚生效); 全不可达 False"""
        n = len(self._goals)
        # 拉黑**带期限**: 过期自动重新纳入巡逻。
        # 【实测 2026-10-14】以前只在"全部拉黑"时才清 -> 少数目标一旦拉黑就永久跳过:
        # 日志里 目标#2..#10 各走了 19~20 次, 而 #0/#1/#11..#17 只走了 1~3 次就被拉黑
        # (下跳落点判定太严/爬梯超时/卡死), 巡逻序越走越少 -> 用户看到"挂久了忘了路线,
        # 只在几级台阶上来回走"。现在每个目标拉黑 N 秒后自动重试。
        _expired = [i for i, t in self._bad_until.items() if t <= now]
        for i in _expired:
            self._bad_until.pop(i, None)
            self._bad_goals.discard(i)
            _st = self._goals[i] if 0 <= i < n else None
            print(f"[nav] 目标#{i} 拉黑到期 -> 重新纳入巡逻"
                  + (f" (p{_st.platform}@{_st.x})" if _st is not None else ""))
        if len(self._bad_goals) >= n:
            print(f"[nav] {n} 个目标都失败过 — 拉黑重置再试 (惩罚保留)")
            self._bad_goals.clear()
            self._bad_until.clear()
        start = (self.goal_i + 1) % n
        for k in range(n):
            i = (start + k) % n
            if i in self._bad_goals:
                continue
            st = self._goals[i]
            # 目标就在当前平台上且已经站在上面 -> 这一轮算它到过, 直接看下一个目标
            # (以前是"改去本平台另一端": 用户只画 2 个站桩点时, 到站后还会莫名横穿
            #  整张平台 -> 看起来"不按我画的路线走"; 全都在脚下时才由下面的
            #  "本平台来回走" 兜底, 不会站桩)
            if st.platform == plat.id and abs(int(dot[0]) - st.x) <= self.tol:
                continue
            res = self._route(plat.id, int(dot[0]), st.platform, st.x)
            if res is None:
                continue
            self.goal, self.goal_i = st, i
            self.steps, self.si = res["steps"], 0
            self._warned_noreach = False
            # 目标落在当前平台 = 该平台无出口边(死胡同): 提示并节流
            _ar = self.map.params.get("auto_reverse", True)
            _has_exit = any(
                l.from_p == plat.id
                or (l.kind == "walk" and l.to_p == plat.id)
                or (_ar and l.kind in ("jump", "drop") and l.to_p == plat.id)
                for l in self.map.links)
            if len(self._goals) > 1 and not _has_exit:
                if now - self._dead_end_t.get(plat.id, 0.0) > 20.0:
                    self._dead_end_t[plat.id] = now
                    print(f"[nav] 平台 p{plat.id} 无出口边(死胡同) — "
                          f"编辑器补一条出去的 连接/起跳")
                self._t_next = now + 2.0
            print(f"[nav] 规划 → 目标#{i} p{st.platform}@{st.x}: {route_text(res)}")
            self._begin_step(now)
            return True
        # 兜底: 没有可达目标(路线断/全拉黑) 也绝不站桩 -> 就在本平台来回走
        # (巡逻优先: 站着不动 = 完全没输出)
        if dot is not None and plat is not None:
            _lo, _hi = int(getattr(plat, "x0", 0)), int(getattr(plat, "x1", 0))
            if _hi > _lo:
                _far = _hi if abs(dot[0] - _lo) < abs(dot[0] - _hi) else _lo
                if abs(_far - int(dot[0])) > self.tol:
                    _res = self._route(plat.id, int(dot[0]), plat.id, int(_far))
                    if _res is not None:
                        if not self._warned_noreach:
                            self._warned_noreach = True
                            print(f"[nav] 无可达目标 (共{n}个) -> 本平台来回走 "
                                  f"p{plat.id} {int(dot[0])}→{int(_far)}")
                        self.goal = SimpleNamespace(platform=plat.id, x=int(_far))
                        self.goal_i = -1
                        self.steps, self.si = _res["steps"], 0
                        self._begin_step(now)
                        return True
        if not self._warned_noreach:
            self._warned_noreach = True
            _hint = ""
            if self.map.ladders and not any(l.kind == "drop" for l in self.map.links):
                _hint = " — 绳梯只上不下: 下行请在路线页画「下跳」线"
            print(f"[nav] 无可达目标 (共{n}个, 拉黑{len(self._bad_goals)}个) "
                  f"— 原地待命{_hint}")
        self._t_next = now + 2.0                # 2s 后再试 (防日志刷屏)
        return False

    def _route(self, sp, sx, gp, gx):
        try:
            return find_route(self.map, sp, sx, gp, gx, penalties=self.penalties)
        except RouteError:
            return None

    def _replan(self, now, dot, plat, why: str):
        """步失败后同目标重寻路; 仍绕不开失败边 -> 拉黑该站换目标"""
        key = _step_edge(self.steps[self.si]) if self.si < len(self.steps) else None
        self.steps, self.si = [], 0
        if self.goal is None:
            return
        if plat is None:
            # 悬空 (落地超时/落错后仍在空中): 没法算路 -> 回 IDLE 等落地,
            # 边失败计数与惩罚已在 _fail_step 记下, 落地后重新选路生效
            print(f"[nav] 位置未知 (悬空) — 等落地后重新选路 ({why})")
            self.goal = None
            self.state, self.phase = "IDLE", None
            return
        res = self._route(plat.id, int(dot[0]), self.goal.platform, self.goal.x)
        loop_edge = (key is not None
                     and self._edge_fails.get(key, 0) >= self.max_edge_fails
                     and res is not None
                     and any(_step_edge(s) == key for s in res["steps"]))
        if res is None or loop_edge:
            if self.goal_i is not None and self.goal_i >= 0:
                self._bad_goals.add(self.goal_i)
                self._bad_until[self.goal_i] = now + _BAD_GOAL_RETRY_S
                print(f"[nav] 换目标: 目标#{self.goal_i} {why} — 拉黑跳过 "
                      f"({_BAD_GOAL_RETRY_S:.0f}s 后自动重试)")
            else:
                # 兜底伪目标(-1, 本平台往返) 不进站桩点黑名单: 否则会污染
                # 索引空间, 让"所有目标都失败过"的判定提前成立, 90s 退避失效
                print(f"[nav] 本平台往返失败 ({why}) -> 重新挑目标")
            self.goal = None
            self.steps, self.si = [], 0
            self.state, self.phase = "IDLE", None
            self._pick_goal(now, dot, plat)
            return
        self.stats["reroute"] += 1
        print(f"[nav] 换路 ({why}): {route_text(res)}")
        self.steps, self.si = res["steps"], 0
        self._begin_step(now)

    # ---------- 当前步 ----------
    def _begin_step(self, now: float):
        s = self.steps[self.si]
        # 只有爬梯步先松方向 (段式微调对位); 其余步保持按住 ->
        # 走路方向不变时不松开, 消除步与步之间的停顿
        if s["op"] == "ladder":
            self._release_walk()
        self.state = {"walk": "WALK", "link": "WALK", "ladder": "LADDER",
                      "jump": "JUMP", "drop": "DROP", "portal": "PORTAL",
                      "teleport": "TELEPORT"}.get(s["op"], "WALK")
        self.phase = TO_X
        self._t_act = now
        self._t_next = now                      # 新步立即开始
        self._attempts = 0
        self._climb_hits = 0          # 同一步内"挂梯被打断"次数 (>=2 绕开该梯)
        self._bx, self._bn, self._unstuck = None, 0, False
        self._best_d = None
        self._t_stuck = 0.0
        self._t_off = 0.0
        # 软失败判定必须**以步为界**: 跨步累积会把一条好边误升级成真失败
        self._soft_key, self._soft_n = None, 0
        self._mis_t = 0.0
        self._ladder_tries = 0
        self._jx_best, self._jx_t = None, 0.0
        self._air = False
        # 下跳: ↓+跳 (麦嘟嘟 _execute_down_jump)。先下跳, 不落地再退回"走出边缘"
        self._drop_jumped = False
        self._drop_walk_fb = False
        print(f"[nav] 步 {self.si + 1}/{len(self.steps)} {_step_text(s)}")

    def _next_step(self, now, dot, plat):
        # 成功走完一步 -> 这条边是好的: 清掉它的失败计数与惩罚
        # (以前只加不减 -> 时间久了梯子/跳跃边被罚死 = "久了不再攀爬")
        if self.si < len(self.steps):
            key = _step_edge(self.steps[self.si])
            if key is not None:
                self._edge_fails.pop(key, None)
                self.penalties.pop(key, None)
        self.si += 1
        if self.si >= len(self.steps):
            self._finish_goal(now)
            return
        # 每条边做完就重新规划 (对齐 Mdd: plan_path -> 只执行首条边 -> 重新观察):
        # 计划永远从"人现在实际在哪"出发, 不会拿着过期清单继续走。
        if self._replan_edge(now, dot, plat):
            return                              # 已切到新计划并 _begin_step
        self._begin_step(now)

    def _finish_goal(self, now):
        # 到站: 不再松方向键 (松了 = 停一下; 巡逻要连贯, 下一步的 walk_start 会接管)
        st = self.goal
        self.stats["arrive"] += 1
        print(f"[nav] 到达目标#{self.goal_i} p{st.platform}@{st.x} — 下一站")
        self.goal, self.steps, self.si, self.state = None, [], 0, "IDLE"
        self.phase = None
        self._t_next = now + 0.02               # 立刻选下一站 (不站桩)

    def _step_arrived(self, s, x, y, plat) -> bool:
        """本步是否已到位 —— **与 _exec_walk 的到达判定同源** (活锁根治)。

        重规划时用同一个判定跳过"已经到位"的首步: 两边口径一旦不一致
        (执行器判到了、重规划又推出同一步) 就会无限刷 "到达/换边规划", 人原地卡死。
        2026-10-14 实机: 平接 p2→p3 (152→154) 在 x=152(±1 台阶容差) 就判到达, 而
        重规划只跳 walk 不跳 link -> 又推同一条 link -> 刷屏卡死 (只能靠打怪把角色
        挤过去)。target 模式(动作前对位)不走这里。
        """
        if s.get("op") == "link" and s.get("to") is not None:
            # 2026-10-24 审查修 P1-6b: 只看"x 落在目标区间"在**两块平台 x 重叠且
            # 有高差**时会把"人还站在上层/下层、只是走到重叠区"判成已到达 ->
            # 提前清计数并重规划 -> 下一步按目标平台走 -> 判"站错平台" -> 又推回
            # 这条 link = 原地软失败活锁 (野猪 p3[65,132]→p0[17,69], x=65)。
            # 只在这种"重叠+高差"的歧义几何上收紧；真正的跨缝隙 link 保持原判据。
            sp = self.map.platform(s.get("platform"))
            tp = self.map.platform(s["to"])
            if (plat is not None and sp is not None and tp is not None
                    and plat.id == s.get("platform")):
                _ov = min(sp.x1, tp.x1) - max(sp.x0, tp.x0)
                if _ov > 1 and abs(sp.y - tp.y) > 9:
                    return False
            if tp is not None and (tp.x0 - 1 <= x <= tp.x1 + 1):
                return True
            return plat is not None and plat.id == s["to"]
        if s.get("op") != "walk":
            return False
        if abs(x - s["to_x"]) > self.tol:
            return False
        if plat is None:
            return False
        if s.get("platform") is None:
            return True
        return self._on_step_plat(plat, s, x, y)

    def _replan_edge(self, now, dot, plat) -> bool:
        """每条边执行完 -> 用当前位置重算路线, 只执行新的首条边 (Mdd 同款闭环)。

        只有"新的首条边 != 旧计划的下一条"才打印 —— 正常前进时新旧一致(静默),
        只有真的过冲/被打退导致路线变了才刷一行, 避免每条边都刷屏。
        """
        st = self.goal
        if st is None or plat is None or dot is None or self._dot_src is None:
            return False                       # 离线测试路径保持老的"整条清单执行"
        _next = self.steps[self.si] if self.si < len(self.steps) else None
        res = self._route(plat.id, int(dot[0]), st.platform, st.x)
        if res is None or not res["steps"]:
            return False                       # 算不出新路 -> 继续走旧的下一条
        steps = res["steps"]
        # 【活锁修复, 2026-10-14 实机 p8→203 / 平接 p2→p3 原地不动】: 跳过"已经到位"的
        # 首步 (walk 与 link 都算), 判定用 **与执行器同一个** _step_arrived:
        # 执行器说"到了"、重规划又推出同一步 -> 无限刷 到达/换边规划, 一个键都不按。
        # (walk: 规划器要求落点精确等于锚点 px, 执行器容差 5px; link: 执行器带 ±1 台阶
        #  容差, 重规划此前只跳 walk -> 平接必卡。) 后面的 jump/ladder/drop/门/瞬 都自带
        # 同容差的自主对位, 这段粗走/平接不需要精确补足。
        i = 0
        while i < len(steps) and self._step_arrived(steps[i], dot[0], dot[1], plat):
            i += 1
        if i:
            steps = steps[i:]
            if not steps:
                # 唯一的 goal walk/link 也已在容差内 = 人已经站到目标点上
                self._finish_goal(now)
                return True
        self.steps, self.si = steps, 0
        if _next != self.steps[0]:
            print(f"[nav] 换边规划 (位置变了, 只执行首条): "
                  f"{route_text({**res, 'steps': self.steps})}")
        self._begin_step(now)
        return True

    def _fail_step(self, now, dot, plat, reason: str, count=True, hard=False):
        self._release_walk()
        """步失败 -> 记边失败+惩罚 -> 重寻路/换站 (逻辑失败, 不算 ACK)

        记账规则 (2026-10-13 "寻路又变蠢" 回归):
          - count=False (软失败) 不记账;
          - **人不在本步的起跳/出发平台上也不记账** —— 那是定位/计划对不上(被怪打退到
            邻台、台阶重叠处 1px 之差判成别的平台), 不是"这条边跳不过去"。以前这种
            误判会把好边罚到寻路绕开, 最后"无可达目标 -> 本平台来回蹭"。
          - 人在原平台上仍没跳过去 (落回原平台) 才是这条边的锅 -> 照常记账/惩罚。
        """
        self.stats["step_fail"] += 1
        print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 失败: {reason}")
        self._air = False
        s = self.steps[self.si] if self.si < len(self.steps) else {}
        key = _step_edge(s) if s else None
        _misplaced = (plat is not None and s.get("platform") is not None
                      and plat.id != s["platform"])
        # 软失败活锁保护: 同一位置/同一步连续 3 次"站错平台"类软失败 = 计划与定位对不上
        # (台阶重叠/画偏) -> 无限重规划 = 用户看到的"在一个平台来回走"。升级成真失败,
        # 让边失败计数/惩罚生效, 寻路换一条路 (或目标拉黑换点)。
        if not count:
            _sk = (int((dot[0] if dot else 0) // 4), int((dot[1] if dot else 0) // 4),
                   self.si, s.get("op"))
            if _sk == self._soft_key:
                self._soft_n += 1
            else:
                self._soft_key, self._soft_n = _sk, 1
            if self._soft_n >= 3:
                print(f"[nav] 同一位置连续软失败 {self._soft_n} 次 -> 升级为边失败换路")
                count, _misplaced = True, False
                self._soft_key, self._soft_n = None, 0
        else:
            self._soft_key, self._soft_n = None, 0
        # ★ 同一失败原因高频重复 = 计划/定位死循环 (实测 2026-12-10: "下跳前站错平台
        #   p1≠p2" 连续几十次, 每次换路都生成不同的步序 -> 上面"同一位置连续 3 次软失败"
        #   永远凑不齐, 角色被钉在台阶交界处十几分钟打不到怪)。
        #   这里按"原因签名(数字归一)"计数: 6 次升级硬失败, 10 次拉黑当前目标 + 简易巡逻。
        # ★ N2: "站错平台 pA≠pB" 的一对平台 id 排序归一, 让 p10≠p1 / p1≠p10 变成同一签名
        #   (否则两句交替 -> 签名每次变 -> 下面的"连续 6 次/10 次"活锁保护永远不触发 ->
        #    该图实测 10 分钟 站错平台 500+ 次 / 换路 260+ 次, 角色原地打转)
        _r = str(reason)
        _m = re.search(r"站错平台\s*p(\d+)\s*≠\s*p(\d+)", _r)
        if _m:
            _a, _b = sorted((int(_m.group(1)), int(_m.group(2))))
            _r = f"站错平台 p{_a}≠p{_b}" + _r[_m.end():]
        _sig = "".join(ch if not ch.isdigit() else "#" for ch in _r)[:60]
        _tn = now if isinstance(now, (int, float)) else time.monotonic()
        if _sig == getattr(self, "_rep_sig", None) and _tn - getattr(self, "_rep_t", 0.0) <= 20.0:
            self._rep_n = int(getattr(self, "_rep_n", 0)) + 1
        else:
            self._rep_sig, self._rep_n, self._rep_t = _sig, 1, _tn
        if self._rep_n >= 6 and not count:
            print(f"[nav] 同一失败原因连续 {self._rep_n} 次 -> 升级为硬失败 (换路/惩罚)")
            count, _misplaced = True, False
        if self._rep_n >= 10:
            _gi = int(getattr(self, "goal_i", -1) or -1)
            _goals = getattr(self, "_goals", None) or []
            if 0 <= _gi < len(_goals):
                self._bad_until[_gi] = _tn + _BAD_GOAL_RETRY_S
                self._bad_goals.add(_gi)
                print(f"[nav] 目标#{_gi} 反复失败({self._rep_n} 次) -> 拉黑 "
                      f"{_BAD_GOAL_RETRY_S:.0f}s 换点")
            self.degraded_until = max(float(getattr(self, "degraded_until", 0.0) or 0.0),
                                      _tn + 30.0)
            self._rep_sig, self._rep_n = None, 0
        if key is not None and count and (hard or not _misplaced):
            self._edge_fails[key] = self._edge_fails.get(key, 0) + 1
            n = self._edge_fails[key]
            if n >= self.max_edge_fails:
                self.penalties[key] = n * self.penalty_cost
                print(f"[nav] 边{key} 失败{n}次 -> 惩罚+{self.penalties[key]:.0f} "
                      f"换路 (麦嘟嘟边失败计数)")
            else:
                print(f"[nav] 边{key} 失败{n}/{self.max_edge_fails} 次 -> 重寻路重试")
            # 2026-10-25 修"经常卡在跳爬、在梯下发呆": 梯子连续失败 = 画偏了/这个角色
            # 抓不上。只加 +1200 的话寻路还可能绕回来再试 (每次 10~20s 站在梯下)。
            # 达到上限就把它压到极高成本, 本次会话优先绕开 (惩罚每 60s 减半, 会自愈)。
            if n == self.max_edge_fails and key[0] == "ladder":
                # key[1] 是 Ladder.id, 不是列表下标 (删过梯子后 id 会稀疏)
                _lx = next((l.x for l in self.map.ladders
                            if getattr(l, "id", None) == key[1]), None)
                self.penalties[key] = 1e6
                self._dead_ladders.add(key[1])
                print(f"[nav] 梯子 x={_lx} 连续失败{n}次 -> 本次会话优先绕开 "
                      f"(抓不上/画偏了, 到路线页用微调工具核对)")
            if n >= self.max_edge_fails + 1:
                # 同一条边反复失败 (多半是画错了/这条跳根本过不去): 别再死循环,
                # 降级为"简易巡逻"兜底 (至少还在打怪), 并提示去检查/重画这条连接
                self.degraded_until = now + 30.0
                print(f"[nav] 边{key} 累计失败{n}次 -> 改用简易巡逻兜底 30s "
                      f"(这条连接多半跳不过去/画错了, 请到路线页检查)")
        self._replan(now, dot, plat, reason)
        return None

    def _exec(self, now, dot, plat):
        if self._yield_to_movement_lock(now):
            return None
        if not self.steps or self.si >= len(self.steps):
            # 兜底: 无步可执行 (放弃/空规划) -> 回 IDLE 等重新选目标
            self.state, self.phase, self.steps, self.si = "IDLE", None, [], 0
            return None
        op = self.steps[self.si]["op"]
        if op in ("walk", "link"):
            return self._exec_walk(now, dot, plat)
        if op == "ladder":
            return self._exec_ladder(now, dot, plat)
        if op == "jump":
            return self._exec_jump(now, dot, plat)
        if op == "drop":
            return self._exec_drop(now, dot, plat)
        if op == "portal":
            return self._exec_portal(now, dot, plat)
        if op == "teleport":
            return self._exec_teleport(now, dot, plat)
        return self._fail_step(now, dot, plat, f"未知步 op={op}")

    # ---- 走 (平台内 + 平接) ----
    # target 非 None = 动作前对位 (走到 from_x/梯位, 到位返回 True 不换步)
    #
    # 【紧循环, 对齐 Mdd 的 _walk_to_x】: 一小段一小段走, **每段都重新读黄点** 再判
    # 到达/站错平台/卡死, 走到位就回主循环。原来是"走一段 -> 等下一圈主循环(0.6s)
    # -> 再走一步", 过冲了也得等半秒才知道 -> 过冲->回头->又过冲 = "走路呆傻"。
    # 没有 dot_src (离线测试/无采集) 时退回老行为: 走一步就交回主循环。
    def _exec_walk(self, now, dot, plat, target=None, align_tol=None):
        s = self.steps[self.si]
        tx = target if target is not None else s["to_x"]
        atol = self.tol if align_tol is None else align_tol
        _tight = self._dot_src is not None
        _deadline = time.monotonic() + _WALK_TIGHT_S if _tight else 0.0
        while True:
            if self._yield_to_movement_lock(now):
                return None
            x = dot[0]
            y = dot[1]
            # 站错平台 (人不在本步的平台上) -> **绝不走回去**: 台阶之间"回去"常是上一道坎
            # (猪的海岸 p2→p1 就是 3px 台阶), 走不上去就贴着坎一直按方向键 = "怼墙"。
            # 直接从当前位置重找路 (软失败, 不给这条边记账 —— 不是边跳不过去)。
            # 平接步(link, 用户画的「连接」): 意思就是"两个平台可以直接走过去" ——
            # **到达 = 已经走进 to 平台的 x 范围**(不是站在 from 平台上 x 接近就算到)。
            # 【实测 bug 修复】旧判定只认"站在 from 平台 + |x-to_x|<=tol": 用户把
            # from_x/to_x 画得只差 5px(≤tol) 时, 人还在 from 平台上就被判"到达" ->
            # 下一步重规划又推出同一条 link -> 无限刷 "平接p1→p2 / 到达 / 换边规划",
            # 角色原地卡死 (只能靠 watchdog 随机跳出来)。
            # 【台阶交界容差】黄点归属在相邻台阶交界会 ±1px 抖动 (p4 159..164,y64 与
            # p5 165..184,y68 交界 x=164: y 抖 3px 就从 p4 翻 p5) -> 直接比 id 会判
            # "站错平台" -> 软失败 -> 重规划又推回原路 = 在两级台阶之间来回乱走
            # (实测日志"站错平台"332 次 / "换路" 256 次)。见 _on_step_plat。
            _link = (s.get("op") == "link" and s.get("to") is not None)
            _to_p = self.map.platform(s["to"]) if _link else None
            _in_to = bool(_to_p is not None and (_to_p.x0 - 1 <= x <= _to_p.x1 + 1))
            _okp = self._on_step_plat(plat, s, x, y)
            if (target is None and plat is not None and s.get("platform") is not None
                    and not _okp and not _in_to):
                if not self._mis_t:
                    self._mis_t = now
                elif now - self._mis_t >= 0.3:      # 持续 0.3s 才认 (黄点平台判定会抖 1px)
                    self._mis_t = 0.0
                    return self._fail_step(now, dot, plat,
                                           f"站错平台 p{plat.id}≠p{s['platform']} "
                                           f"(x={x:.0f}) -> 从这里重找路",
                                           count=False)
                self._release_walk()
                self._t_act = now
                self._t_next = now + 0.05
                return None
            self._mis_t = 0.0
            # 到达判定: target 模式(动作前对位)只看"离 tx 够近且在平台上";
            # 步模式统一走 _step_arrived —— **与 _replan_edge 的跳过判定同一函数**,
            # 防止"执行器判到了、重规划又推同一步"的活锁 (见 _step_arrived 注释)。
            if target is not None:
                _arrived = (abs(x - tx) <= atol and plat is not None)
            else:
                _arrived = self._step_arrived(s, x, y, plat)
            if _arrived:
                self._release_walk()   # 到位就停手: 否则按着方向键会冲过目标点
                if target is not None:
                    return True
                print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 到达 x={x:.0f} "
                      f"(目标{tx})")
                self._next_step(now, dot, plat)
                return True
            if plat is None:
                self._release_walk()
                self._t_act = now
                # 丢定位/离平台导致停手: 不计入卡死 (否则恢复后误判卡死->乱跳)
                self._bx, self._bn, self._unstuck, self._t_stuck = None, 0, False, 0.0
                # 离平台超时: 下落/落点没被平台覆盖时别永久呆立 -> 重寻路
                if not self._t_off:
                    self._t_off = now
                elif now - self._t_off > self.step_timeout:
                    self._t_off = 0.0
                    return self._fail_step(now, dot, plat,
                                           f"离平台超时 {self.step_timeout:.0f}s "
                                           f"(落点未被平台覆盖?)")
                return None
            self._t_off = 0.0
            if self._yield_to_movement_lock(now):
                return None
            if self._stuck(now, dot, plat, x, tx, target is not None):
                return None                 # 解卡跳/步失败 -> 下次再续
            dirn = "right" if tx > x else "left"
            if self._yield_to_movement_lock(now):
                return None
            # 按住 (不是爆发)。direction_guard 在 Primitives._lk 内再校验一次:
            # 这里若被挡下(战斗刚抢到方向权)不当作失败, 直接交回主循环重新判让路
            if not self._walk_start(dirn):
                if getattr(self.prim, "last_direction_blocked", False):
                    # 没按出去的方向绝不能回传朝向 (否则 _facing 反、下一刀背对怪)
                    self.last_dir = None
                    self._t_next = now + 0.02
                    return None
            if not _tight:                  # 老行为: 交回主循环
                self._t_next = now + 0.05
                return True
            # 走一小段 (Mdd: 30ms) -> 重读黄点 -> 回循环顶重新判定
            time.sleep(_WALK_SEG_MS / 1000.0)
            _fresh = self._dot_src()
            if _fresh[0] is None:
                self._t_next = time.monotonic() + 0.05
                return True                # 丢定位: 交回主循环等恢复
            dot, plat = _fresh
            now = time.monotonic()
            if time.monotonic() >= _deadline:
                self._t_next = now + 0.05
                return True                # 预算用完: 交回主循环 (给战斗/喝药让路)

    def _on_step_plat(self, plat, s, x, y) -> bool:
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
        if (self._trust_plat_id is not None and pid == self._trust_plat_id
                and time.monotonic() < self._trust_plat_until):
            return True
        p = self.map.platform(pid)
        if p is None:
            return False
        if not (p.x0 - 1 <= x <= p.x1 + 1):
            return False
        return abs(float(y) - float(p.y)) <= 9

    def _stuck(self, now, dot, plat, x, tx, aligning) -> bool:
        """卡死判定: 一段时间内没能更接近目标 -> 重按方向 / 解卡跳 / 步失败。

        抖动免疫: 原版按 |x-_bx|>=4 刷新窗口, 但角色顶着台阶/墙原地抖 ±2px
        达不到 4px -> 窗口永不刷新也就永不判卡(实机"一直撞墙不跳")。改看
        "离目标的距离有没有实质变小"(best_d 记窗口内最近距离): 抖动来回不算
        进展, 只有真在靠近(>=3px)或大跳(>=14px, 传送/落地)才重开窗口。
        """
        # 2026-10-25: 战斗正停步打怪/占着移动权时不算卡死 —— 否则每 0.7s 就刷一条
        # "卡死 -> 重按方向"(实机日志满屏), 还会把好步判成失败 (麦嘟嘟走位时不会被
        # 战斗抢方向, 我们边走边打必然走走停停)。
        if now < getattr(self, "combat_hold_until", 0.0):
            self._best_d = abs(x - tx)
            self._bx = x
            self._bn, self._unstuck, self._repressed = 0, False, False
            self._t_stuck = now
            return False
        d = abs(x - tx)
        # 进展阈值 2px (不是 3px): 边打边走时角色前进本来就慢, 3px 会误判"没进展"
        if (self._best_d is None or d <= self._best_d - 2
                or (self._bx is not None and abs(x - self._bx) >= 14)):
            self._best_d = d
            self._bx = x
            self._bn, self._unstuck, self._repressed = 0, False, False
            self._t_stuck = now
        else:
            self._best_d = min(self._best_d, d)
            self._bn += 1
            if not self._t_stuck:
                self._t_stuck = now
        el = now - self._t_stuck
        # 攻击动作把角色定住的那段时间不算卡死 (边走边打本来就会走走停停)
        _atk = (self._last_atk_t > 0.0
                and now - self._last_atk_t < self.atk_settle_s)
        # 阶梯1: 先重按方向 (按键可能丢失), 再谈跳 (麦嘟嘟 WALK_STUCK_REPRESS)
        if (el >= _STUCK_REPRESS_S and not self._repressed and not aligning
                and self._bn >= 2):
            self._repressed = True
            dirn = "right" if tx > x else "left"
            print(f"[nav] 卡死: x={x:.0f} 目标{tx} {el:.1f}s没动 -> 重按方向{dirn}")
            try:
                self._walk_repress(dirn, force=True)   # 解卡重按: 必须能盖过战斗保护窗
            except Exception:
                pass
            self._t_next = now + 0.05
            return True
        if _atk:
            return False        # 刚攻击过: 再等等, 别解卡跳/别判失败
        if el >= _STUCK_FAIL_S and self._bn >= _STUCK_FAIL:
            self._fail_step(now, dot, plat,
                            f"卡死 x={x:.0f}→{tx} {el:.1f}s 位移<{_STUCK_PX}px"
                            + ("" if not self._unstuck else " (解卡跳无效)"))
            return True
        if (el >= _STUCK_UNSTUCK_S and self._bn >= _STUCK_BURSTS
                and not self._unstuck and not aligning and self.stuck_jump):
            self._unstuck = True
            self.stats["unstuck"] += 1
            # 朝目标方向跳 (原地跳不位移 -> 上台阶无效)
            dirn = "right" if tx > x else "left"
            print(f"[nav] 卡死: x={x:.0f} 目标{tx} {el:.1f}s没动 -> 解卡跳{dirn}")
            self.prim.jump_move(dirn, self.air_ms)
            self._t_next = now + 0.4
            return True
        return False

    # ---- 绳梯: 对齐梯位 (±5px 微调) -> 段式爬 -> 落位确认 ----
    def _exec_ladder(self, now, dot, plat):
        s = self.steps[self.si]
        ld = next((l for l in self.map.ladders
                   if l.x == s["x"] and s["platform"] in (l.up, l.down)), None)
        if ld is None:
            return self._fail_step(now, dot, plat, f"绳梯 x={s['x']} 已被删除")
        goal_p = self.map.platform(s["to"])
        if goal_p is None:
            return self._fail_step(now, dot, plat, f"目标平台 {s['to']} 不存在")

        if self.phase == TO_X:
            x = dot[0]
            # ★ N3: 走向梯位要有时间预算(被墙挡住时否则无限等; 实测 9 分钟原地不动)
            _to0 = float(getattr(self, "_lad_to_x0", 0.0) or 0.0)
            if _to0 <= 0.0:
                self._lad_to_x0 = now
            elif now - _to0 > 8.0:
                self._lad_to_x0 = 0.0
                self._release_walk()
                return self._fail_step(now, dot, plat,
                                       f"爬梯前走不到梯位 x={x:.0f}→{s['x']:.0f} "
                                       f"{now - _to0:.0f}s 无进展", count=False)
            # 站错平台 (被怪打退/脱离重抓后掉到别层): 继续朝梯位走 = 怼墙 ——
            # 实测 p8 的梯子 (x=201) 在 p6 上按右按了 3.6s 一动不动, 只能等卡死超时。
            # 直接从当前位置重找路 (软失败, 不给这条边记账 —— 不是梯子爬不上去)。
            if (plat is not None and s.get("platform") is not None
                    and not self._on_step_plat(plat, s, x, dot[1])):
                if not self._mis_t:
                    self._mis_t = now
                elif now - self._mis_t >= 0.3:      # 持续 0.3s 才认 (归属会抖 1px)
                    self._mis_t = 0.0
                    self._air = False
                    return self._fail_step(now, dot, plat,
                                           f"爬梯前站错平台 p{plat.id}≠p{s['platform']} "
                                           f"(x={x:.0f}) -> 从这里重找路",
                                           count=False)
                self._release_walk()
                self._t_act = now
                self._t_next = now + 0.05
                return None
            self._mis_t = 0.0
            # 连贯跳爬: 路过梯口 (trigger 内) 就**保持方向键**直接跳, 不停下对位
            _trig = max(float(_LADDER_ALIGN_TOL),
                        float(getattr(self, "ladder_trigger_px", 0.0) or 0.0))
            if abs(x - ld.x) <= _trig:
                if _trig > _LADDER_ALIGN_TOL:
                    _d = ("right" if ld.x > x + 0.5 else
                          ("left" if ld.x < x - 0.5 else None))
                    if _d is not None:
                        # 只记方向, 不当场按住: 按住会继续往前走 -> 起跳点过冲
                        # (climb_mount 内部会按方向 320ms, 效果就是边走边跳)
                        self._climb_mom = _d
                self.phase, self._t_act = CLIMB, now
                self._lad_to_x0 = 0.0
                self._bx, self._bn = None, 0
                self._air = True                # 抓梯即视为空中段 (离平台预期)
                return None                     # 下 tick 起爬
            if self._stuck(now, dot, plat, x, ld.x, aligning=True):
                return None
            dirn = "right" if ld.x > x else "left"
            # 微调短爆发 (对齐用 60% 段长, 防过冲振荡)
            self._t_next = now + self.burst_s * 0.6
            ok = self.prim.walk(dirn, max(45.0, self.burst_s * 600.0))
            if ok:                       # 只在真的按出去之后才写朝向
                self.last_dir = dirn
                self._notify_direction(dirn)
            return ok

        # CLIMB —— 抓梯 (实测姿势): 游戏(怀旧服)**站着按住 ↑ 不抓梯** ——
        #    必须"在梯子下方左侧/右侧, 朝梯子方向跳 + 同时按 ↑"才挂得上。
        #    ① 挂上后 (y 开始变化) 按住 ↑/↓ ② **到达判定按高度** (麦嘟嘟: 到目标
        #    平台高度才 break; 梯顶附近平台归属会误报 -> 早停会挂在梯上"原地呆住")
        #    ③ 挂上后滑落/停滞 -> 重新跳抓
        # 到达判定统一在内层 0.04s 轮询里做 (需 y 稳定判定; 见下)
        # 受击打断: 松手重对齐再爬 (麦嘟嘟 LADDER_HIT_RETRY)
        climb_timeout = max(self.step_timeout, _LADDER_TIMEOUT_S)
        if self._recent_hit(now):
            if self._climb_hit_should_reset():
                _s0 = self.steps[self.si]
                self._climb_release()
                self._last_damage_t = 0.0
                self._air = False
                self.phase, self._t_act = TO_X, now
                self._bx, self._bn = None, 0
                self.stats["hit_retry"] += 1
                self._climb_hits = int(getattr(self, "_climb_hits", 0) or 0) + 1
                # ★ 同一条梯连续被打断 >=2 次: 别再来回撞梯了, 本次会话绕开它换目标
                if self._climb_hits >= 2:
                    _eid = (_s0.get("edge") or (None, None))[1]
                    if _eid is not None:
                        self._dead_ladders.add(int(_eid))
                        # find_route 只认 penalties: 不压成本的话重规划还会选这条梯
                        self.penalties[("ladder", int(_eid))] = 1e6
                    return self._fail_step(
                        now, dot, plat,
                        f"爬梯连续受击 {self._climb_hits} 次 -> 本次会话绕开该梯",
                        hard=True)
                # ★ 先退一步再抓: 刚被打断就贴着梯子抓 = 再被打 (实测梯下反复挨打)
                _lx = None
                _eid = (_s0.get("edge") or (None, None))[1]
                if _eid is not None:
                    _lx = next((l.x for l in self.map.ladders
                                if getattr(l, "id", None) == _eid), None)
                if _lx is not None:
                    _side = "right" if float(dot[0]) >= float(_lx) else "left"
                    try:
                        self.prim.walk(_side, 140.0)
                    except Exception:              # noqa: BLE001
                        pass
                    self._climb_side = 1 - int(getattr(self, "_climb_side", 0))
                print(f"[nav] 爬梯受击打断 -> 先退一步({self._climb_hits}次) 再重新对齐")
                # 刚被打断又立刻锁怪 = 再打再掉 (麦嘟嘟 LADDER_HIT_RETRY_COMBAT_SUPPRESS)
                self.set_combat_suppress(now, self.hit_retry_suppress_s)
                return None
            # 还没挂上/还在站定扫描: 吃下这次受击继续扫 —— 梯下挨打是常态,
            # 每挨一下就重来 => 永远扫不完 (用户"经常卡在跳爬"的根因之一)
            self._last_damage_t = 0.0
            # 但"抑制攻击"照旧: 刚挨打又立刻锁怪 = 再打再掉
            self.set_combat_suppress(now, self.hit_retry_suppress_s)
            if not self._hit_mount_ignore:
                self._hit_mount_ignore = True
                print("[nav] 挂梯未上时挨打 -> 忽略, 继续扫描 (不重来)")
        if now - self._t_act > climb_timeout:
            self._climb_release()
            self._air = False
            return self._fail_step(now, dot, plat,
                                   f"爬梯超时 {climb_timeout:.0f}s "
                                   f"y={dot[1]:.0f}→{goal_p.y}")
        # ★ N3: 爬梯段被推离梯位/走错 -> 判失败, 不再傻走
        _ladd = abs(float(dot[0]) - float(ld.x))
        if _ladd > 24.0:
            _far0 = float(getattr(self, "_lad_far0", 0.0) or 0.0)
            if _far0 <= 0.0:
                self._lad_far0 = now
            elif now - _far0 > 3.0:
                self._lad_far0 = 0.0
                self._climb_release()
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"爬梯中离梯位 {_ladd:.0f}px -> 重新找路")
        else:
            self._lad_far0 = 0.0
        y = dot[1]
        # **方向锁**: 一旦开始朝目标爬 (up_t 有值) 或已确认挂上, 就固定方向, 不再按
        # 当前 y 重算 —— 短梯子黄点会越过目标 y, 一重算就翻成 "down" -> 人自己往下
        # 爬 (用户实测"爬到一半自己下跳"), 然后 y 回到目标下方 -> 翻回 up -> 震荡。
        # 注意不能只锁"已确认挂上": 短梯子 0.6s 内就爬到顶, 确认还没来, 方向就先翻了。
        # 2026-10-26 加强: 这一步定过方向就**整段不变**。
        # 以前要"mounted / up_t 有值"才锁 -> 还没确认挂上时, 黄点只要越过目标 1~2px
        # 就翻成 "down" -> 人开始往下爬 ("爬完绳梯又自己退回来一段", 日志里的
        # [climb] down 就是这一下)。梯子这一步的上下由 from/to 平台高度唯一决定。
        _locked = self._climb_dir if self._climb_dir in ("up", "down") else None
        dirn = _locked or ("up" if goal_p.y < y else "down")
        # 对齐麦嘟嘟 `pathfinder.is_ladder_action_available(action, curr_y)`:
        # 到了梯子端点之外, 这个方向已经"爬不动" —— 他会直接拒绝/改路, 不要硬按。
        _ly0, _ly1 = sorted((float(ld.y0), float(ld.y1)))
        # 刚做过跳抓 (climb_mount 是 300ms 跳 + 640ms 滞空) 时人本来就在梯顶上方,
        # 这时判"已在梯顶上方"会把每一次正常跳抓都算失败 (实测日志反复出现)。
        _jump_win = now - float(getattr(self, "_t_mount", 0.0) or 0.0) < 1.1
        if not self._climb_mounted and not _jump_win:
            if dirn == "up" and y < _ly0 - 2:
                # 已经爬到梯顶(甚至更高): **这步的目的已经达到了**。
                # 以前一律判失败 -> 人明明上去了却被拉回重走 (实测日志
                # "已在梯顶上方 y=29 (梯 63~74) -> 改路" 反复出现)。
                # 黄点会跳跃采样 (爬梯动作是阻塞的 0.3~0.9s), ±2px 的到达窗口
                # 很容易被一跳跨过, 所以这里必须按"越顶"判定成功。
                self._climb_release()
                self._air = False
                _reached = (plat is not None and plat.id == s["to"]) \
                    or abs(float(goal_p.y) - float(y)) <= 15.0   # 已在目标高度附近
                if _reached:
                    print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 到达爬梯"
                          f"(越顶) y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                          f"-> 视为到顶, 继续下一步")
                    self._next_step(now, dot, plat)
                    return True
                return self._fail_step(now, dot, plat,
                                       f"已在梯顶上方 y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                                       f"但目标平台更低 -> 改路", count=False)
            if dirn == "down" and y > _ly1 + 2:
                self._climb_release()
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"已在梯底下方 y={y:.0f} (梯 {_ly0:.0f}~{_ly1:.0f}) "
                                       f"-> 改路", count=False)
        # 阈值按梯子高度缩放: 7px 的短梯子用 6px 判"挂上"= 几乎整条梯子, 永远判不到
        _ladder_h = abs(float(ld.y1) - float(ld.y0))
        # 原来算出来没用 (值是历史遗留); 保留表达式作为"可上梯高度"的说明
        _ = max(2.0, min(float(_CLIMB_MOUNT_PX), _ladder_h * 0.5))
        # 顶端区带宽: 至少 9px (黄点比平台线低 5~7px 是系统性偏移), 短梯子按 1.2 倍梯高放宽
        top_band = min(float(_CLIMB_TOP_BAND), max(9.0, _ladder_h * 1.2))

        # —— 无闭环坐标源 (离线/老路径): 退回段式爆发 ——
        if self._dot_src is None:
            # 到目标高度就算到达 (老路径没有 0.04s 轮询)。**没有这个判定会一直
            # 上/下振荡**: y 一到目标 dirn 就翻转 (60→down→100→up→60...),
            # 只能等 6s 超时 -> 偶发"悬空重找路" -> 离线回归随机失败。
            if self._bx is not None and abs(y - goal_p.y) <= _CLIMB_ARRIVE_TOL:
                self._climb_release()
                self._air = False
                print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 到达爬梯 "
                      f"y={y:.0f} p{goal_p.id}")
                self._trust_plat_id = goal_p.id
                self._trust_plat_until = now + 2.0
                self._next_step(now, dot, plat)
                return True
            if self._bx is not None and abs(y - self._bx) < _STUCK_PX:
                self._bn += 1
            else:
                self._bn = 0
            self._bx = y
            if self._bn >= _STUCK_BURSTS + 2:
                return self._climb_regrab(now, dot, plat, s, ld, y, goal_p)
            rem = abs(goal_p.y - y)
            ms = max(280.0, min(500.0, rem * _LADDER_CLIMB_PER_PX_MS))
            self._t_next = now + ms / 1000.0
            ok = self.prim.climb(dirn, ms)
            self.last_dir = None
            return ok

        # —— 抓梯 (实测姿势): 游戏(怀旧服)**站着按住 ↑ 不抓梯** ——
        #    必须"在梯子下方左侧/右侧, 朝梯子方向跳 + 同时按 ↑"才挂得上。
        #    ① 挂上后 (y 开始变化) 按住 ↑/↓ 到目标高度 (跨 tick 保持)
        #    ② 未挂上则按间隔重复"跳抓" (方向+↑+跳), 超上限 -> 脱离重抓
        if self._climb_ref_y is None:
            self._climb_ref_y = y
            self._climb_mounted = False
            self._climb_mounts = 0
            self._climb_stalls = 0
            self._t_mount = 0.0
            self._climb_up_t = 0.0
            self._climb_best_y = None
            self._climb_dir = None      # 新的一段爬梯: 方向锁作废 (否则沿用上条梯的方向)
            self._hit_mount_ignore = False
            self._climb_side = 0
            self._aside_n = 0
            self._gap = 0.20            # 下一次抓梯动作的最短间隔 (按动作类型设)
        x = dot[0]
        # 同上: 只认朝目标方向的位移 (往上爬=y 变小), 免得原地小跳被当成"已挂上"
        _up0 = goal_p.y < self._climb_ref_y
        _d0 = (self._climb_ref_y - y) if _up0 else (y - self._climb_ref_y)
        # 挂上判定 (2026-10-26 "只跳不爬"): 以前"上升判据"用的是 mount_px(≥4~6px),
        # 而跳抓间隔 0.3s < 保持确认 0.6s —— 就算真挂上了、正在慢慢爬, 也来不及确认,
        # 0.3s 后又跳一次 -> 把刚挂上的自己踹下来, 表现就是"只跳不爬"。
        # 现在: 只要有 2px 的向上位移就先按住 ↑ 等确认 (不再跳), 间隔也拉长到
        # air + 确认时间 + 余量。
        if _d0 >= _CLIMB_RISE_PX:
            if not self._climb_up_t:
                self._climb_up_t = now
        else:
            self._climb_up_t = 0.0
        if (self._climb_mounted
                or (self._climb_up_t and now - self._climb_up_t >= _CLIMB_MOUNT_HOLD_S)):
            self._climb_mounted = True
            self._climb_mounts = 0                  # 已挂上: 重置跳抓预算
            if self._climb_dir != dirn or self.prim.held_climb != dirn:
                self.prim.climb_start(dirn)         # 挂上后: 按住升降 (门禁松手则重按)
                self._climb_dir = dirn
            self._climb_last_y = y
        elif _d0 >= _CLIMB_RISE_PX:
            # 正在上升 (可能已挂上, 还没确认): **继续按住等确认, 绝不跳**
            if self.prim.held_climb != dirn:
                self.prim.climb_start(dirn)
                self._climb_dir = dirn
        elif now - self._t_mount >= self._gap:
            self._t_mount = now
            if not self._climb_mounted:
                self._climb_mounts += 1
            self._climb_dir = dirn
            # 2026-10-26 流畅性: 之前"站定/退到一侧/跳"共用 1.0s 间隔 -> 到位后还要
            # 干等 ~4s 才跳 (用户: "跳爬前要呆很久")。现在按动作给不同间隔:
            #   走位 0.2s / 站定 0.55s / 跳完 air+确认 (约 1.0s, 防把自己踹下来)。
            _dz = abs(x - ld.x)
            if os.environ.get("KS_CLIMB_DBG"):
                try:
                    _upd = (now - self._climb_up_t) if self._climb_up_t else 0.0
                    print(f"[climb-dbg] x={x:.0f} y={y:.0f} ld.x={ld.x:.0f} dz={_dz:.1f} "
                          f"dir={dirn} mounted={self._climb_mounted} "
                          f"held={getattr(self.prim, 'held_climb', None)} "
                          f"mounts={self._climb_mounts} up_t={_upd:.2f} "
                          f"goal_y={goal_p.y:.0f}")
                except Exception:                # noqa: BLE001
                    pass
            _ = float(getattr(self, "climb_jump_offset", 6.0) or 6.0)
            if self._climb_mom is not None:
                # 连贯跳抓 (用户要求): 方向键**还按着**, 直接跳 + ↑, 不停不找位置
                _jd, self._climb_mom = self._climb_mom, None
                self._release_walk()       # 只松一次 (随后 climb_mount 自己按住方向)
                try:
                    self.prim.climb_mount(_jd, self.air_ms + 120, climb_key=dirn,
                                          hold_ms=self.climb_jump_hold_ms,
                                          jitter=0)
                except TypeError:      # 兼容老签名 (测试桩)
                    try:
                        self.prim.climb_mount(_jd, self.air_ms, climb_key=dirn,
                                              hold_ms=self.climb_jump_hold_ms)
                    except TypeError:
                        self.prim.climb_mount(_jd, self.air_ms, climb_key=dirn)
                self._gap = self._mount_interval()
                print(f"[nav] 爬梯连贯跳抓 #{self._climb_mounts} {_jd}+{dirn} "
                      f"(x={x:.0f} 梯x={ld.x} Δ{_dz:.0f} y={y:.0f}→{goal_p.y} "
                      f"方向键未松)")
            elif _dz <= 1.0 and self._climb_mounts <= _CLIMB_STAND_TRIES:
                # ① 正对梯子: 站定按住 ↑ 试一次 (有的梯子直接挂)
                self._release_walk()
                self.prim.climb_start(dirn)
                self._gap = 0.55
                print(f"[nav] 爬梯站定按{dirn} #{self._climb_mounts}/"
                      f"{_CLIMB_MOUNT_MAX} (x={x:.0f} 梯x={ld.x} Δ{_dz:.0f} "
                      f"y={y:.0f}→{goal_p.y})")
            elif _dz <= max(self.climb_jump_range, _CLIMB_JUMP_RANGE) or \
                    (self._climb_mounts >= _CLIMB_JUMP_FORCE
                     and _dz <= self.climb_jump_range * 2):
                # ③ 朝梯子跳抓 + 按住 ↑ (Δ<0.5 时原地跳)。
                #    2026-10-27: 去掉"退到一侧"—— 多走一步反而把起跳点拉远,
                #    实测同一梯子"有时一次挂上, 有时连跳 6 次不挂"。
                #    跳高改用固定值 (climb_mount(jitter=0)), 不再随机。
                jump_dir = ("right" if ld.x > x + 0.5
                            else ("left" if ld.x < x - 0.5 else None))
                self._release_walk()
                try:
                    self.prim.climb_start(dirn)
                except Exception:       # noqa: BLE001 — 测试桩可能没有
                    pass
                if jump_dir is not None and self._climb_mounts % 3 == 2:
                    # 双保险: 每隔一次换成"按住 ↑ 朝梯子走进去"
                    # (有的梯子跳抓死活挂不上, 走进去反而直接挂)
                    try:
                        self.prim.walk(jump_dir, 320.0)
                    except Exception:   # noqa: BLE001
                        self.prim.climb_mount(jump_dir, self.air_ms,
                                              climb_key=dirn)
                    self._gap = 0.45
                    print(f"[nav] 爬梯走近抓 #{self._climb_mounts} "
                          f"{jump_dir}+{dirn} (x={x:.0f} 梯x={ld.x} "
                          f"Δ{_dz:.0f} y={y:.0f}→{goal_p.y})")
                else:
                    try:
                        self.prim.climb_mount(jump_dir, self.air_ms + 120,
                                              climb_key=dirn,
                                              hold_ms=self.climb_jump_hold_ms,
                                              jitter=0)
                    except TypeError:      # 兼容老签名 (测试桩)
                        try:
                            self.prim.climb_mount(jump_dir, self.air_ms,
                                                  climb_key=dirn,
                                                  hold_ms=self.climb_jump_hold_ms)
                        except TypeError:
                            self.prim.climb_mount(jump_dir, self.air_ms,
                                                  climb_key=dirn)
                    # 跳完必须给 air + 挂上确认的时间, 否则刚挂上就被下一跳踹下来
                    self._gap = self._mount_interval()
                    print(f"[nav] 爬梯跳抓 #{self._climb_mounts} "
                          f"{jump_dir or '原地'}+{dirn} (x={x:.0f} 梯x={ld.x} "
                          f"Δ{_dz:.0f} y={y:.0f}→{goal_p.y})")
            else:
                # ④ 还太远: 朝梯子走一步
                self._step_aside(x, ld, None)
                self._gap = 0.20
        # 本 tick 内 0.04s 轮询: 检测挂上 / 到达 / 受击 / 超时 / 跳抓上限
        tick_deadline = min(time.monotonic() + _CLIMB_TICK_S,
                            self._t_act + climb_timeout)
        while time.monotonic() < tick_deadline:
            time.sleep(_LADDER_POLL_S)
            if self._recent_hit(time.monotonic()):
                if self._climb_hit_should_reset():
                    self._climb_release()
                    self._last_damage_t = 0.0
                    self._air = False
                    self.phase, self._t_act = TO_X, time.monotonic()
                    self._bx, self._bn = None, 0
                    self.stats["hit_retry"] += 1
                    print("[nav] 爬梯受击打断 -> 重新对齐")
                    self.set_combat_suppress(time.monotonic(),
                                             self.hit_retry_suppress_s)
                    return None
                self._last_damage_t = 0.0      # 未挂上时挨打: 吃掉继续扫
                continue
            fr = self._dot_src()
            if fr is None or fr[0] is None:
                continue
            dot2, plat2 = fr
            y2 = dot2[1]
            # 爬梯期间: 离梯子 x 很远的"黄点"是误检 (实测 (78,56) 平台=8 会把爬梯
            # 判成"停滞/到达" -> 整段乱套), 直接忽略, 继续按住
            if abs(dot2[0] - ld.x) > 25:
                continue
            # 最远爬到过哪 (朝向目标): 顶端宽限只看"曾经到过", 防止滑回底部被当成到顶
            if (self._climb_best_y is None
                    or (dirn == "up" and y2 < self._climb_best_y)
                    or (dirn == "down" and y2 > self._climb_best_y)):
                self._climb_best_y = y2
            # —— 到达/顶端判定 (对齐"黄点站立位置=平台 y"的画法) ——
            # 到位: |y - 平台y| <= 2 (吸收黄点抖动); 再要求 y 稳定 _CLIMB_STABLE_S
            # (还在爬不算); 顶端区(<=6px)停滞时**绝不跳抓** —— 跳 = 从梯顶掉下来。
            near_goal = abs(y2 - goal_p.y) <= _CLIMB_ARRIVE_TOL
            if near_goal:
                if self._climb_top_y is None or abs(y2 - self._climb_top_y) > 1:
                    self._climb_top_y = y2
                    self._climb_top_t = time.monotonic()      # 还在动 -> 重置稳定计时
                elif time.monotonic() - self._climb_top_t >= _CLIMB_STABLE_S:
                    time.sleep(_CLIMB_DISMOUNT_S)             # 再按住 ↑: 完成梯顶下梯
                    self._climb_release()
                    self._air = False
                    print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 到达爬梯 "
                          f"y={y2:.0f} p{goal_p.id}")
                    self._trust_plat_id = goal_p.id
                    self._trust_plat_until = time.monotonic() + 2.0
                    self._next_step(time.monotonic(), dot2, plat2)
                    return True
                continue        # 顶端区: 不判滑落/不跳抓
            self._climb_top_y = None
            self._climb_top_t = 0.0
            if not self._climb_mounted:
                # ⚠ 只认"**朝着目标方向**"的位移: 往上爬必须 y **变小**。
                # 原来用 abs(y2-ref) >= 6 -> **原地小跳**也会让 y 变 ≥6px, 被误判成
                # "已挂上" -> 傻按 ↑(其实人还在平台上) -> 1.2s 后判停滞 -> 又跳 ->
                # 反复几轮才碰巧真抓上 (用户实测"爬到绳上了又跳下来重试")。
                _up = goal_p.y < self._climb_ref_y
                _delta = (self._climb_ref_y - y2) if _up else (y2 - self._climb_ref_y)
                # 2026-10-26 "只跳不爬": 判据从 mount_px(4~6px) 降到 2px ——
                # 刚挂上的头 0.3s 只爬 1~2px, 用 6px 判会判不到, 然后在间隔到点时
                # 又跳一次, 把已经挂上的人踹下来。
                if _delta >= _CLIMB_RISE_PX:
                    if not self._climb_up_t:
                        self._climb_up_t = time.monotonic()
                    if time.monotonic() - self._climb_up_t >= _CLIMB_MOUNT_HOLD_S:
                        self._climb_mounted = True      # 挂上了 (位移保持住了)
                        if self.prim.held_climb != dirn:
                            self.prim.climb_start(dirn)
                        self._climb_dir = dirn
                        self._climb_last_y = y2
                        self._climb_progress_t = time.monotonic()
                        self._climb_mounts = 0          # 挂上成功 -> 重置跳抓预算
                        print(f"[nav] 爬梯已挂上 y={y2:.0f} -> 按住{dirn}到 {goal_p.y}")
                else:
                    self._climb_up_t = 0.0
                    if self._climb_mounts >= _CLIMB_MOUNT_MAX:
                        self._climb_release()
                        return self._climb_regrab(time.monotonic(), dot2, plat2, s, ld, y2, goal_p)
            else:
                # 挂上后: **只按住升降, 绝不跳** (实测: 在梯顶跳抓会直接跳出梯外摔下去)
                # 进度精度 1px (4px 会把慢爬误判成停滞 -> 触发重跳抓 -> 摔)
                improved = (y2 <= self._climb_last_y - 1) if dirn == "up" \
                    else (y2 >= self._climb_last_y + 1)
                regressed = (y2 >= self._climb_last_y + 8) if dirn == "up" \
                    else (y2 <= self._climb_last_y - 8)
                if improved:
                    self._climb_last_y = y2
                    self._climb_progress_t = time.monotonic()
                elif regressed:
                    # 真掉下去了 (回退 >=8px): 允许重新跳抓 (此时在低处, 跳是安全的)
                    print(f"[nav] 爬梯滑落 y={y2:.0f} (目标 {goal_p.y}) -> 重新跳抓")
                    self._climb_mounted = False
                    self._climb_ref_y = y2
                    self._climb_up_t = 0.0
                    self._t_mount = 0.0
                elif (time.monotonic() - self._climb_progress_t > _CLIMB_STALL_S):
                    # 顶端宽限: 必须"曾经爬到过顶端区"且现在没滑回去 >3px; 否则是滑落/假挂
                    _best = self._climb_best_y if self._climb_best_y is not None else y2
                    _at_top = (abs(_best - goal_p.y) <= top_band
                               and abs(y2 - _best) <= 3)
                    if _at_top:
                        # 顶端停滞 (多半是画线比实际黄点高几 px): **不跳**, 按到达处理,
                        # 接着正常巡逻 (用户实测: 在梯顶跳 = 直接掉下去)
                        time.sleep(_CLIMB_DISMOUNT_S)
                        self._climb_release()
                        self._air = False
                        print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 到达爬梯(顶端宽限) "
                              f"y={y2:.0f} p{goal_p.id}")
                        self._trust_plat_id = goal_p.id
                        self._trust_plat_until = time.monotonic() + 2.0
                        self._next_step(time.monotonic(), dot2, plat2)
                        return True
                    # 还没到顶就停滞/滑回来了: 多半是"假挂上"(跳抓弧线)或抓空 ——
                    # **重新跳抓**。终结"软失败->换路->走开再走回来"的"爬梯很呆"。
                    if self._climb_stalls < _CLIMB_STALL_MAX:
                        self._climb_stalls += 1
                        print(f"[nav] 爬梯停滞 y={y2:.0f}→{goal_p.y} (未到顶, "
                              f"最好 {_best:.0f}) -> 重新跳抓 "
                              f"({self._climb_stalls}/{_CLIMB_STALL_MAX})")
                        self._climb_release()
                        self._climb_dir = None
                        self._climb_mounted = False
                        self._climb_ref_y = y2
                        self._climb_up_t = 0.0
                        self._t_mount = 0.0
                    else:
                        self._climb_release()
                        self._air = False
                        return self._fail_step(
                            time.monotonic(), dot2, plat2,
                            f"爬梯停滞 y={y2:.0f}→{goal_p.y} (抓空/黄点误检?)")
            if time.monotonic() - self._t_act > climb_timeout:
                self._climb_release()
                self._air = False
                return self._fail_step(time.monotonic(), dot2, plat2,
                                       f"爬梯超时 {climb_timeout:.0f}s "
                                       f"y={y2:.0f}→{goal_p.y}")
        self.last_dir = None
        self._t_next = time.monotonic() + 0.02    # 保持按住/继续跳抓, 下一 tick 继续
        return None

    def _climb_release(self):
        """松开爬梯键 + 复位跳抓状态 (到达/受击/超时/重抓/换路 任一退出路径都必须调)"""
        if self._climb_dir is not None:
            self.prim.climb_stop()
            self._climb_dir = None
        self._climb_last_y = None
        self._climb_progress_t = 0.0
        self._climb_mounted = False
        self._climb_ref_y = None
        self._climb_mounts = 0
        self._climb_stalls = 0
        self._t_mount = 0.0
        self._climb_top_y = None
        self._climb_top_t = 0.0

    def _mount_interval(self) -> float:
        """两次抓梯尝试至少等 air + 确认时间 + 余量 (2026-10-26 "只跳不爬")。

        以前固定 0.3s，而"挂上确认"要 0.35~0.6s：就算真挂上了、正在慢慢爬，
        0.3s 后又跳一次，把自己踹下来。现在 = 空中时间 + 确认时间 + 余量。
        """
        return max(float(_CLIMB_MOUNT_INTERVAL),
                   self.air_ms / 1000.0 + float(_CLIMB_MOUNT_HOLD_S) + 0.1)

    def _step_aside(self, x, ld, offset) -> None:
        """offset=None -> 朝梯子走近；否则退到 梯x±offset 的一侧当跳抓起跳位。"""
        if offset is None:
            tx = float(ld.x)
        else:
            # 人在左边就从左边起跳，反之从右边 (原地跳是挂不上的)
            sign = -1.0 if x <= ld.x else 1.0
            tx = float(ld.x) + sign * float(offset)
        side = "right" if tx > x else "left"
        self._release_walk()
        try:
            self.prim.walk(side, max(45.0, self.burst_s * 0.6))
        except Exception:  # noqa: BLE001
            pass
        _what = "退到一侧" if offset else "靠近"
        print(f"[nav] 爬梯{_what} #{self._climb_mounts}: "
              f"x={x:.0f} 目标{tx:.0f} 梯x={ld.x} -> {side}")

    def _climb_hit_should_reset(self) -> bool:
        """挂梯中挨打要不要"松手重来" (2026-10-25)。

        抓梯阶段只"对齐 + 按住 ↑"(对齐麦嘟嘟 `_execute_climb`, 全程不跳),
        没挂上时挨打继续按住即可; 只有**已挂上**被打断 (会掉下来) 才值得松手重对齐。
        """
        return bool(self._climb_mounted)

    def _climb_regrab(self, now, dot, plat, s, ld, y, goal_p):
        """爬梯无进展 -> 脱离重抓 (麦嘟嘟 DETACH_REGRAB); 超上限才判失败"""
        if self._ladder_tries < _LADDER_REGRAB_MAX:
            self._ladder_tries += 1
            self._air = False
            self.phase, self._t_act = TO_X, now
            self._bx, self._bn = None, 0
            self._climb_up_t = 0.0
            self._climb_best_y = None
            p = self.map.platform(s["platform"])
            if p is not None:                   # 朝远离梯子方向走点, 脱离后重对齐
                away = "left" if ld.x <= (p.x0 + p.x1) / 2 else "right"
                try:
                    self.prim.walk(away, max(80.0, self.burst_s * 800.0))
                except Exception:
                    pass
            self._climb_side = 1 - int(getattr(self, "_climb_side", 0))
            print(f"[nav] 爬梯无进展 -> 脱离重抓(换边) "
                  f"({self._ladder_tries}/{_LADDER_REGRAB_MAX})")
            return None
        self._air = False
        return self._fail_step(now, dot, plat,
                               f"爬梯无进展 y={y:.0f}→{goal_p.y} (受击/抓空?)")

    # ---- 走到 from_x -> 组合跳 -> 落地确认 (落错/落回重试/超时) ----
    def _exec_jump(self, now, dot, plat):
        s = self.steps[self.si]
        x = dot[0]
        align = min(self.tol, _JUMP_ALIGN_TOL)
        if self.phase == TO_X:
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
            if self._jx_best is None or _d < self._jx_best - 1.0:
                self._jx_best, self._jx_t = _d, now
            _on_src = plat is not None and plat.id == s["platform"]
            _near = False
            if _on_src:
                _near = -align <= _toward <= _JUMP_ALIGN_HI
                if not _near:
                    _edge = plat.x1 if _dir_right else plat.x0
                    if abs(x - _edge) <= _JUMP_EDGE_TOL:
                        _near = True
                if (not _near and self._jx_t
                        and now - self._jx_t >= _JUMP_ALIGN_STUCK_S
                        and _d <= _JUMP_ALIGN_GIVEUP_PX):
                    _near = True
                    print(f"[nav] 起跳对位卡住 (x={x:.0f} 目标{s['from_x']} 差{_d:.0f}px "
                          f"{now - self._jx_t:.1f}s没更近) -> 就地起跳")
            if _near:
                self.phase, self._t_act = ACT, now
            elif plat is not None and not _on_src:
                # 站在别的平台 (被怪打退/落到邻台): 计划作废, **从当前位置重找路**。
                # 不要"走回去对位" —— 台阶之间回去常是上一道坎, 会贴着坎一直按方向键
                # (用户说的"怼墙")。软失败: 是"人没站到起跳点", 不是"这条边跳不过去",
                # 不给边记账。
                if not self._mis_t:
                    self._mis_t = now
                elif now - self._mis_t >= 0.3:      # 持续 0.3s 才认 (平台判定会抖 1px)
                    self._mis_t = 0.0
                    return self._fail_step(now, dot, plat,
                                           f"起跳前站错平台 p{plat.id}≠p{s['platform']} "
                                           f"(x={x:.0f}) -> 从这里重找路",
                                           count=False)
                self._release_walk()
                self._t_next = now + 0.05
                return None
            else:
                r = self._exec_walk(now, dot, plat, target=s["from_x"],
                                    align_tol=align)
                if self.steps[self.si] is not s:
                    return r
                return r     # 仍在对位(未到起跳点): 本 tick 结束, 勿落入 WAIT
        if self.phase == ACT:
            dirn = "right" if s["to_x"] >= x else "left"
            self._t_next = now + 0.05
            self._air = True
            self._attempts += 1
            self.phase, self._t_act = WAIT, now
            self._t_grace = now           # 起跳时刻 (宽限期基准, 不被慢 tick 顺延)
            self._jx_best, self._jx_t = None, 0.0   # 重跳时重新算对位进展
            print(f"[nav] 起跳 #{self._attempts} {dirn} "
                  f"p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}")
            # 方向按住 (空中保持 -> 跳得远) + 点跳(不阻塞); 落地成功则下一步
            # 无缝续接, 起跳没离地则由下面 short_grace 松手重跳
            self._walk_start(dirn, force=True)   # 起跳: 导航自持移动权
            time.sleep(0.05)      # 方向提前量: 先按住方向再跳, 原地起跳也跳得远/高
            # 跳键按住时长: 每次重试递增加长 (跳得更高更远) -> 够不到的高台阶
            # 前 3 次都失败的问题 (以前固定 95ms 小跳, 重试等于白试)
            _h = self.jump_hold_ms * (1.0 + 0.45 * max(0, self._attempts - 1))
            _h = min(_h, 560.0)      # 560ms 封顶 (再长只是白等落地)
            return self.prim.jump(_h)
        # WAIT: 等落地确认
        if plat is None:
            if now - min(self._t_act, self._t_grace) > self.step_timeout:
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"落地未确认 {self.step_timeout:.0f}s (悬空?)")
            dirn = "right" if s["to_x"] >= s["from_x"] else "left"
            self._t_next = now + 0.05
            # 只在起跳弧窗口内按住方向(跳远); 跳失败时继续按住会一路漂出平台边缘,
            # 落不到任何平台上 -> "落地未确认" 无限等
            if now - self._t_grace < 0.5:
                self._walk_start(dirn, force=True)       # 空中持续按住 (跳远)
            else:
                self._release_walk()
            return None
        if plat.id == s["to"]:
            self._release_walk()          # 落地先松方向, 免得继续顶边缘
            self._drop_bx, self._drop_bt = None, 0.0
            self._air = False
            print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 落地 "
                  f"p{plat.id} x={dot[0]:.0f} (尝试{self._attempts})")
            self._next_step(now, dot, plat)      # 不松方向: 下一步无缝
            return True
        # 受击打断 (被打回/位移): 快速重试, 不计入边失败 (麦嘟嘟 JUMP_HIT_RETRY)
        if self._recent_hit(now) and plat.id == s["platform"]:
            self._last_damage_t = 0.0
            self._release_walk()
            self.phase, self._t_act = TO_X, now
            self._bx, self._bn, self._unstuck, self._repressed = None, 0, False, False
            self._air = False        # 人已确认在源平台上, 不再算"预期离地"
            self._t_next = now + self.hit_settle_s
            self.stats["hit_retry"] += 1
            print("[nav] 起跳受击打断 -> 快速重试 (不计边失败)")
            self.set_combat_suppress(now, self.hit_retry_suppress_s)
            return None
        if now - self._t_grace < _JUMP_TAKEOFF_GRACE:
            self._t_next = now + 0.05            # 起跳瞬间: 仍在原地属正常
            return None
        _took_off = (_JUMP_TAKEOFF_GRACE
                     + float(getattr(self, "jump_hold_ms", 320)) / 1000.0)
        if (plat.id == s["platform"] and self._attempts <= self.max_retries
                and now - self._t_grace >= _took_off):
            print(f"[nav] 落回原平台 p{plat.id} -> 重跳 "
                  f"({self._attempts}/{self.max_retries})")
            self._release_walk()                 # 松方向, 免得冲出边缘掉下去
            self.phase, self._t_act = TO_X, now
            self._air = False                    # 落回原平台 = 已在地面
            self._bx, self._bn, self._unstuck = None, 0, False
            self._best_d = None
            self._t_next = now + 0.15           # 重跳前短停 (0.3 太慢)
            return None
        self._air = False
        return self._fail_step(now, dot, plat,
                               f"落错平台 p{plat.id}≠p{s['to']} "
                               f"(尝试{self._attempts}/{self.max_retries})",
                               hard=True)

    # ---- 走到 from_x -> 走出边缘 -> 落地确认 ----
    def _exec_drop(self, now, dot, plat):
        s = self.steps[self.si]
        x = dot[0]
        if self.phase == TO_X:
            # 2026-10-24 审查修 P1-6: 先确认站在**本步源平台**再走位。
            # 被怪打退/吸附到邻台时, 从错平台下跳 = 落错/空放 (jump/ladder 早就有这个检查)
            if (plat is not None and s.get("platform") is not None
                    and plat.id != s["platform"]):
                if not self._mis_t:
                    self._mis_t = now
                elif now - self._mis_t >= 0.3:
                    self._mis_t = 0.0
                    return self._fail_step(
                        now, dot, plat,
                        f"下跳前站错平台 p{plat.id}≠p{s['platform']}",
                        count=False)
                self._release_walk()
                self._t_next = now + 0.05
                return None
            # 到位容差放宽到 8px: 下跳点常画在台阶交界/吸附带边缘, 卡 5px 会在
            # 附近来回微调直到 1.5s 判卡死 -> 迟迟不执行 ↓+跳
            if abs(x - s["from_x"]) <= max(self.tol, 8.0):
                self.phase, self._t_act = EDGE, now
                self._drop_bx, self._drop_bt = float(x), now
                self._air = True    # 走边缘段: 预期即将离平台 (放行 plat=None)
            else:
                r = self._exec_walk(now, dot, plat, target=s["from_x"])
                if self.steps[self.si] is not s:
                    return r
                return r     # 仍在走向边缘: 本 tick 结束, 勿落入 EDGE
        if self.phase == EDGE:
            # 受击打断 (被打回/位移) -> 快速重试 (麦嘟嘟 DOWN_JUMP_HIT_ABORT)
            if (self._recent_hit(now) and plat is not None
                    and plat.id == s["platform"]):
                self._last_damage_t = 0.0
                self._release_walk()
                self.phase, self._t_act = TO_X, now
                self._air = False        # 人在源平台上
                self._bx, self._bn, self._unstuck, self._repressed = None, 0, False, False
                self._t_next = now + self.hit_settle_s
                self.stats["hit_retry"] += 1
                print("[nav] 下跳受击打断 -> 快速重试")
                self.set_combat_suppress(now, self.hit_retry_suppress_s)
                return None
            if plat is not None and plat.id == s["to"]:
                # 高差 ≤ 2*吸附: 直接吸附到下层平台 (从未显式离平台)
                print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 落地 "
                      f"p{plat.id} x={x:.0f}")
                self._release_walk()        # 落地立刻松方向, 免得继续顶边缘
                self._air = False
                self._drop_bx, self._drop_bt = None, 0.0
                self._next_step(now, dot, plat)
                return True
            if plat is None:
                self.phase, self._t_act = WAIT, now
                self._t_grace = now           # 下落时刻 (宽限期基准, 不被慢 tick 顺延)
                self._t_next = now + 0.05
                return None
            if plat.id != s["platform"]:
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"未按预期下落 (在 p{plat.id})")
            # 下跳 = ↓+跳 (对齐麦嘟嘟 `_execute_down_jump`): 从平台**任意位置**
            # 都能穿透落到下层。旧实现只会"朝 to_x 走出边缘" -> 画在平台中间的
            # 下跳点永远不触发 (用户: "下跳是↓+跳跃键, 你似乎没做进去")。
            if not self._drop_jumped:
                self._drop_jumped = True
                self._release_walk()
                self.prim.down_jump()
                # ★ 用"这一 tick 的 now"重记起跳: 主循环慢 tick 时 now 已过期,
                #   若沿用 EDGE 进入时刻, 起跳宽限会被提前耗掉 -> 误判"没穿透"
                #   (不用 time.monotonic: 离线测试走注入时钟, 混用会让超时判定失效)
                self._t_grace = now
                self._drop_bx, self._drop_bt = None, 0.0
                self.phase, self._t_act = WAIT, now
                self._t_next = now + 0.05
                return None
            fp = self.map.platform(s["platform"])   # 已在 EDGE 时 fp 必在
            if now - self._t_act > self.step_timeout:
                self._air = False
                return self._fail_step(
                    now, dot, plat,
                    f"走不出边缘 {self.step_timeout:.0f}s "
                    f"(x={x:.0f}→{s['to_x']}, 平台[{fp.x0},{fp.x1}])")
            if fp.x0 <= s["to_x"] <= fp.x1:
                # to_x 落在起点平台范围内 = "上下叠放平台直落" (用户实测: 下跳 p14(67..85)
                # -> p0(35..121), to_x=67 就在 p14 自己范围内)。走到 to_x **不会**掉下去,
                # 但继续朝 to_x 那一侧**走出平台边缘**照样会落到下层 —— 所以不再一律判
                # "重画边失败" (旧逻辑把这种边直接判死 -> 目标被拉黑 -> 看起来"忘了路线")。
                # 只校验"走出边缘的位置"确实被 to 平台覆盖, 否则才是真画错。
                tp = self.map.platform(s["to"])
                _dir_left = s["to_x"] < s["from_x"]
                _ = (fp.x0 - 1) if _dir_left else (fp.x1 + 1)
                # 走出边缘的位置允许一个吸附容差: 实测边缘点 64 与目标平台
                # x0=65 只差 1px, 严格区间会把整条边判死 (然后目标被拉黑 90s)。
                _tol = max(3.0, float(getattr(self, "snap", 10.0) or 10.0))
                # 两侧边都算一遍, 选"落点确实在目标平台内"的那一侧:
                # 实测 p4[65,121] 下跳 p3[65,132] 画在左侧 (to_x=66), 走左边缘
                # x=64 会落空穿过 p3 掉到底层; 从右边缘 x=122 走反而正落在 p3 上。
                _pref = "left" if _dir_left else "right"
                _order = [_pref, "right" if _pref == "left" else "left"]
                _edge = {"left": fp.x0 - 1, "right": fp.x1 + 1}
                _pick = None
                for _d in _order:
                    if tp is None or (tp.x0 - _tol <= _edge[_d] <= tp.x1 + _tol):
                        _pick = _d
                        break
                if _pick is None:
                    self._air = False
                    return self._fail_step(
                        now, dot, plat,
                        f"下跳落点不成立: to_x={s['to_x']} 在起点平台内 "
                        f"[{fp.x0},{fp.x1}], 两侧边缘 "
                        f"x={_edge['left']}/{_edge['right']} 都不在目标平台 "
                        f"[{getattr(tp, 'x0', '?')},{getattr(tp, 'x1', '?')}] "
                        f"— 重画边")
                self._edge_dir = _pick        # 下面 EDGE 段按这一侧走出平台
            # 方向: 优先用"落点被目标平台覆盖"的那一侧 (见上), 否则退回按 to_x 判
            dirn = getattr(self, "_edge_dir", None) or (
                "right" if s["to_x"] >= s["from_x"] else "left")
            self._edge_dir = None
            self._t_next = now + 0.05
            # ★ 撞墙/停滞: 顶着墙按方向 x 不变 (以前要等 step_timeout 3~6s)
            if self._drop_bx is None:
                self._drop_bx, self._drop_bt = float(x), now
            elif abs(float(x) - self._drop_bx) >= 2.0:
                self._drop_bx, self._drop_bt = float(x), now
            elif (self.drop_stall_s > 0
                  and now - self._drop_bt >= self.drop_stall_s):
                self._release_walk()
                self._drop_bx, self._drop_bt = None, 0.0
                self._air = False
                return self._fail_step(
                    now, dot, plat,
                    f"走出边缘卡住 {self.drop_stall_s:.1f}s (x={x:.0f} 没动, 可能顶墙)",
                    count=False)
            # 连续按住方向走出边缘 (段式爆发走一停一顿 -> 肉眼蠕动)
            return self._walk_start(dirn, force=True)
        # WAIT: 等落地确认
        if plat is None:
            if now - min(self._t_act, self._t_grace) > self.step_timeout:
                if self._drop_jumped and not self._drop_walk_fb:
                    # 下跳没落下去 (脚下不是可穿透平台/位置不对) -> 退回"走出边缘"
                    print("[nav] 下跳未落地 -> 退回走出边缘")
                    self._release_walk()
                    self._drop_walk_fb = True
                    self.phase, self._t_act = EDGE, now
                    self._drop_bx, self._drop_bt = float(dot[0]), now
                    return None
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"下落未落地 {self.step_timeout:.0f}s")
            # 下落中保持朝落点方向 (保住水平动量跨过间隙落到 to_x)
            dirn = "right" if s["to_x"] >= s["from_x"] else "left"
            self._t_next = now + 0.05
            self._walk_start(dirn, force=True)
            return None
        if plat.id == s["to"]:
            self._air = False
            print(f"[nav] 步 {self.si + 1}/{len(self.steps)} 落地 "
                  f"p{plat.id} x={dot[0]:.0f}")
            self._next_step(now, dot, plat)
            return True
        if (self._drop_jumped and not self._drop_walk_fb
                and plat.id == s["platform"]):
            # ★ 起跳宽限内 dot 还吸附源平台是正常现象: 这段时间不许判"没穿透"
            if (self.drop_grace_s > 0 and now - float(getattr(self, "_t_grace", 0.0))
                    < self.drop_grace_s):
                self._t_next = now + 0.05
                return None
            # 下跳按了但没穿透 (脚下是实体平台/要站在边缘才行) -> 退回走出边缘
            print("[nav] 下跳没穿透 -> 退回走出边缘")
            self._release_walk()          # 别带着方向键去撞边缘
            self._drop_walk_fb = True
            self.phase, self._t_act = EDGE, now
            self._drop_bx, self._drop_bt = float(x), now
            return None
        self._air = False
        return self._fail_step(now, dot, plat,
                               f"下落落错 p{plat.id}≠p{s['to']}",
                               hard=True)

    # ---- 传送门: 走到 from_x -> 按上键 -> 目标平台确认 ----
    def _exec_portal(self, now, dot, plat):
        return self._exec_action_edge(now, dot, plat, self.portal_key, "传送门")

    # ---- 瞬移: 走到 from_x -> 按瞬移技能键 -> 目标平台确认 ----
    def _exec_teleport(self, now, dot, plat):
        return self._exec_action_edge(now, dot, plat, self.teleport_key, "瞬移")

    def _exec_action_edge(self, now, dot, plat, key, label):
        """传送门/瞬移通用: TO_X 走到 from_x -> ACT 按键 -> WAIT 目标平台确认"""
        s = self.steps[self.si]
        x = dot[0]
        if self.phase == TO_X:
            # 2026-10-24 审查修 P1-6: 站在错的平台上按传送键就是空放 (还可能误记边失败)
            if (plat is not None and s.get("platform") is not None
                    and plat.id != s["platform"]):
                if not self._mis_t:
                    self._mis_t = now
                elif now - self._mis_t >= 0.3:
                    self._mis_t = 0.0
                    return self._fail_step(
                        now, dot, plat,
                        f"{label}前站错平台 p{plat.id}≠p{s['platform']}",
                        count=False)
                self._release_walk()
                self._t_next = now + 0.05
                return None
            if abs(x - s["from_x"]) <= self.tol:
                self.phase, self._t_act = ACT, now
            else:
                r = self._exec_walk(now, dot, plat, target=s["from_x"])
                if self.steps[self.si] is not s:
                    return r
                return r     # 仍在走向动作起点: 本 tick 结束, 勿落入 WAIT
        if self.phase == ACT:
            self._t_next = now + 0.12
            self._air = True
            self._attempts += 1
            self.phase, self._t_act = WAIT, now
            print(f"[nav] {label} #{self._attempts} key={key} "
                  f"p{s['platform']}@{s['from_x']}→p{s['to']}@{s['to_x']}")
            return self.prim.key_tap(key)
        # WAIT: 等到达目标平台
        if plat is None:
            if now - self._t_act > self.step_timeout:
                self._air = False
                return self._fail_step(now, dot, plat,
                                       f"{label}未到达 {self.step_timeout:.0f}s")
            self._t_next = now + 0.05
            return None
        if plat.id == s["to"]:
            self._air = False
            print(f"[nav] 步 {self.si + 1}/{len(self.steps)} {label}到达 "
                  f"p{plat.id} x={dot[0]:.0f}")
            self._next_step(now, dot, plat)
            return True
        if now - self._t_act < self.air_grace:
            self._t_next = now + 0.05
            return None
        self._air = False
        return self._fail_step(now, dot, plat,
                               f"{label}落错 p{plat.id}≠p{s['to']}")


