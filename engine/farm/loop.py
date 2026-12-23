"""M4 挂机主循环: 视觉事件(门禁/喝药) x 宏定时器(走跳攻) x 随机化

单线程串行注入 -> 任何时刻最多一个键被按住, 杜绝组合键重叠
(Windows Ctrl+Alt+方向=旋转屏幕热键, 串行化从结构上排除该组合)

优先级: 喝药 > 休息 > 走 > 跳 > 攻击; 门禁/采集异常 -> 暂停注入
"""
import os
import random
import threading
import time

from core.pause import PauseHolders
from vision.cursor import cursor_at, cursor_like, diff_blobs


# 黄点抗丢失 (2026-10-27): 角色标记偶尔被怪物/特效挡住 -> 单帧判丢会触发
# OFF_ROUTE 暂停注入; 装饰黄块被选中时坐标又会突然跳到图外。
_DOT_HOLD_S = 0.8        # 丢失后沿用上次位置的时间 (秒)
_DOT_JUMP_PX = 26.0      # 一帧跳这么远先当噪声 (路线坐标/原生裁剪同尺度)
_DOT_JUMP_GRACE_S = 1.5  # 跳变保护的有效窗口 (超时说明真传送/被击飞)
_DOT_JUMP_N = 3          # 连续这么多帧都跳这么远才认

def _changed(a, b, min_px: int = 3000) -> bool:
    """委托 farm.login_flow.changed（Step 8c）。"""
    from farm.login_flow import changed as _impl
    return _impl(a, b, min_px)

from core.primitives import Primitives
from combat.controller import CombatController


def route_len(x) -> int:
    try:
        return len(x)
    except Exception:                                  # noqa: BLE001
        return 0


class FarmLoop:
    def __init__(self, injector, capture, decision, cfg: dict, stop=None):
        self.inj = injector
        self.cap = capture
        self.dec = decision
        self._stop = stop          # threading.Event: UI 停止信号 (None=不受控, 行为不变)
        p, m, s = cfg["potion"], cfg["macro"], cfg["safety"]
        self.hp_t = float(p["hp_threshold"])
        self.mp_t = float(p["mp_threshold"])
        self.pot_cd = int(p.get("cooldown_ms", 1000)) / 1000.0
        # 看门狗
        _wd = cfg.get("watchdog") or {}
        self.wd_enable = bool(_wd.get("enable", True))
        self.wd_range = float(_wd.get("range", 10))
        self.wd_timeout = float(_wd.get("timeout", 10))
        self._wd_ref = None        # (x, y, t)
        self._wd_until = 0.0
        # 战斗↔导航互斥: 攻击后短暂压制导航 (麦嘟嘟 COMBAT_NAVIGATION_HOLD_SEC)
        self._combat_until = 0.0
        self._chase_until = 0.0
        self.combat_nav_hold = float((cfg.get("mob") or {}).get("combat_nav_hold_s", 0.8))
        self.monster_clear = bool((cfg.get("route") or {}).get("monster_clear", True))
        # 过渡动作协同 (对齐麦嘟嘟):
        #   clear_wait_s          —— 过渡前清怪最多等多久 (等不到就先走, 防卡死)
        #   transition_suppress_px —— 走到过渡出发点这么近时别停下打 (动作点抑制范围)
        #   use_route_attack_range —— 用每图 attack_range_pixels/height 覆盖全局攻击框
        #   use_route_minimap_rect —— 用每图 minimap_rect 裁小地图
        #   close_threat_px        —— 近身威胁: 这么近的怪先打完再走 (战斗优先)
        _rt_cfg = cfg.get("route") or {}
        self.clear_wait_s = float(_rt_cfg.get("clear_wait_s", 3.0) or 0.0)
        # ---- 战斗优先 1+2+3 ----
        self.combat_first = bool(_rt_cfg.get("combat_first", True))
        self.confirm_kill_frames = int((cfg.get("mob") or {}).get("confirm_frames", 2) or 2)
        self.clear_max_wait_s = float(_rt_cfg.get("clear_max_wait_s", 60.0) or 0.0)
        self.no_dps_release_s = float(_rt_cfg.get("no_dps_release_s", 15.0) or 0.0)
        self.max_fight_hold_s = float(_rt_cfg.get("max_fight_hold_s", 20.0) or 0.0)
        self.fight_cooldown_s = float(_rt_cfg.get("fight_cooldown_s", 3.0) or 0.0)
        self.transition_suppress_px = float(
            _rt_cfg.get("transition_suppress_px", 40.0) or 0.0)
        self.use_route_attack_range = bool(_rt_cfg.get("use_route_attack_range", True))
        self.use_route_minimap_rect = bool(_rt_cfg.get("use_route_minimap_rect", True))
        self.close_threat_px = float((cfg.get("mob") or {}).get("close_threat_px", 130) or 0)
        self._supp_log_t = 0.0
        self._supp_n = 0
        self.jump_every = tuple(m["jump_every_s"])
        self.walk_every = m.get("walk_every_s")
        self.walk_ms = int(m.get("walk_ms", 550))
        self.break_every = tuple(m["break_every_s"])
        self.break_s = tuple(m["break_s"])
        self.min_fps = float(s.get("min_fps", 10))
        self.stale_s = float(s.get("stale_s", 0.6))
        self.max_ack_fail = int(s.get("max_ack_fail", 5))
        # ---- 官方几何世界坐标（Step W1，零接线：只写状态/日志，不参与判定）----
        _wcfg = cfg.get("world") or {}
        self._world_on = bool(_wcfg.get("enabled", False))
        self._world_dir = str(_wcfg.get("data_dir") or "D:/mxd-map-full")
        self._world_map_id = str(_wcfg.get("map_id") or "")
        self._world_foot_off = float(_wcfg.get("foot_offset", 45.0) or 0.0)
        self._world_log_s = float(_wcfg.get("log_s", 5.0) or 0.0)
        self._world_omap = None
        self._world_loc = None
        self._world_view = None
        self._world_log_t = 0.0
        self._world_n = 0
        self._world_gate = bool(_wcfg.get("gate", True))
        self._world_gate_tol = float(_wcfg.get("gate_tol", 60.0) or 60.0)
        self._world_gate_logged = False
        self._world_calibrate = bool(_wcfg.get("calibrate", True))
        self._world_cal_max = float(_wcfg.get("calibrate_max_px", 12.0) or 12.0)
        self._world_cal_done = False
        self._world_cal_dy = 0.0
        # W5: 一维位置校验（量化区间观测）
        self._fx_on = bool(_wcfg.get("stabilize", True))
        self._fx_cell = float(_wcfg.get("cell_px", 1.0) or 1.0)
        self._fx_rea = float(_wcfg.get("reanchor_px", 3.75) or 3.75)
        self._fx_prev = None
        self._fx_hold_n = 0
        self._fx_rea_n = 0
        # W6: 平台归属改用官方台沿
        self._world_attr = bool(_wcfg.get("attr", True))
        self._world_attr_tol = float(_wcfg.get("attr_tol", 6.0) or 6.0)
        self._world_attr_strict = bool(_wcfg.get("attr_strict", False))
        self._world_attr_n = None
        self._world_attr_hit = 0
        self._world_attr_miss = 0
        # ---- G3-3: 官方图执行器（A/B 开关，默认关）----
        self._onav_on = bool((cfg.get("nav") or {}).get("official", False))
        # ★ 单源模式：路线坐标/平台/门禁/规划全部走官方数据，停用底图对齐等旧路径
        self._single_src = bool((cfg.get("world") or {}).get("single_source", True))
        self._patrol_src = str((cfg.get("nav") or {}).get("patrol_source", "route"))
        self._path_src = str((cfg.get("nav") or {}).get("path_source", "route"))
        # ---- 完整 Kalman（文档 01 第 7 节）----
        self._kf = None
        try:
            if bool(_wcfg.get("kalman", True)):
                from world.kalman import InputAwareHorizontalKalman
                self._kf = InputAwareHorizontalKalman()
                print("[world] 一维位置滤波: InputAwareHorizontalKalman 已启用")
        except Exception as _e:                        # noqa: BLE001
            print(f"[world] Kalman 初始化失败(退回死区稳定器): {_e!r}")
        self._graph_planner = None
        self._graph_order_log = None
        self._onav = None
        self._onav_targets = []
        self._onav_ti = 0
        self._onav_t0 = 0.0
        self._onav_logged = 0.0

        self._world_pad = None      # 裁剪相对 minimap_rect 的 pad（px）
        self._mm_pad = 0            # set_roi_rect 用的 pad（显式记录）
        self._world_scale = None    # 裁剪内容 -> 官方 canvas 的缩放
        # 保命阈值: 0 = 关闭该级
        try:
            self.hp_low = float(s.get("low_hp", 0.32) or 0.0)
        except (TypeError, ValueError):
            self.hp_low = 0.32
        try:
            self.hp_crit = float(s.get("crit_hp", 0.18) or 0.0)
        except (TypeError, ValueError):
            self.hp_crit = 0.18
        self.resume_delay = tuple(s.get("resume_delay_s", (0.5, 1.5)))
        # P1-2: update_ms 是**毫秒**。配 10 = 10ms(≈每圈都跑, 受主循环 ~30fps 限制),
        # 配 100 = 10Hz(文档默认)。兜一个下限防 0/负数把主循环变成空转。
        self.vis_period = max(0.02, float(
            cfg.get("vision", {}).get("update_ms", 100)) / 1000.0)

        self.rng = random.Random()
        # 暂停来源登记 (对齐 KING pause(holder)/resume(holder)): 任一来源活跃 -> 不许注入。
        # 来源示例: gate(门禁丢帧/离路线/安全) / both_sides(左右夹怪原地打) / 以后加拟人化冷却。
        # 用"来源"而不是一个 bool: 多个来源互不覆盖, 谁暂停的谁恢复。
        self.holds = PauseHolders()
        self.gate_fn = lambda: (not self.holds.is_paused()
                                and bool(self.st.get("gate", False)),
                                self.st.get("conf", 0.0))
        self.prim = Primitives(injector, self.gate_fn)
        try:
            self.prim.up_guard = self._up_blocked_now
        except Exception:                      # noqa: BLE001
            pass
        # ★ 方向锁接线: 战斗转身保护窗 / 停步打期间禁止导航抢方向键
        #   (以前这个回调一直是 None -> 20Hz 攻击线程与导航线程抢同一份按键账本)
        self.prim.direction_guard = self._direction_guard
        self.um_bridge = None
        self.stats = {"atk": 0, "aoe": 0, "jump": 0, "walk": 0,
                      "hp_pot": 0, "mp_pot": 0,
                      "break": 0, "turn": 0}
        self.st = {"conf": 0.0, "gate": False, "state": "INIT",
                   "hp": None, "mp": None, "exp": None}
        # 统计 (等级/经验 · 金币 · 消耗): 只读 st, 不增加采集/识别开销
        try:
            from stats.tracker import StatsTracker
            self.stats_tracker = StatsTracker(self.cfg)
        except Exception:  # noqa: BLE001
            self.stats_tracker = None
        self._pot_cd = {"hp": 0.0, "mp": 0.0}
        # 2026-10-27: 回血优先级最高 -> 独立线程 (主循环慢/导航紧循环时也能按)
        self._pot_lock = threading.RLock()
        self._pot_stop = threading.Event()
        self._pot_thread = None
        self._pot_interval = 0.02       # 50Hz 轮询 (只读快照, 开销可忽略)
        # ---- V106: 拾取 / 加buff / 掉线检测 各自独立线程 ----
        self._loot_lock = threading.RLock()
        self._loot_stop = threading.Event()
        self._loot_thread = None
        self._loot_interval = 0.05      # 20Hz
        self._buff_lock = threading.RLock()
        self._buff_stop = threading.Event()
        self._buff_thread = None
        # 2026-11-23: 宠物自动喂食 (独立线程: 到点按一次喂食键, 与其它动作互不等待)
        self._pet_stop = threading.Event()
        self._pet_thread = None
        self._mgw_stop = threading.Event()   # 后台看门狗（只检测+举手）
        self._mgw_thread = None
        self._pet_next = 0.0
        self._pet_cfg = dict((cfg.get("pet") or {}))
        self._buff_interval = 0.10      # 10Hz
        self._disc_lock = threading.RLock()
        self._disc_stop = threading.Event()
        self._disc_thread = None
        self._disc_interval = 0.25      # 4Hz (层2 模板确认有 8s 限流, 够用)
        self._disc_cache = None         # (hit dict|None, 时刻)
        self._disc_cache_t = 0.0
        # ---- 喝药状态机 (对齐 ADS 的 latch/rearm/retry/warmup) ----
        # 为什么需要: 服务端生效有延迟 (~0.5-1s), 只看"低于阈值"会在延迟期内
        # 反复按 -> 药水白喝/连喝, 血量却还在掉; 首帧未渲染又会读成 0% 误喝。
        self.pot_warmup = int(p.get("warmup_reads", 0) or 0)      # 前 N 次有效读数不喝
        self.pot_retry = {                                        # 闩住后多久强制重喝
            "hp": float(p.get("hp_retry_ms", 2000) or 2000) / 1000.0,
            "mp": float(p.get("mp_retry_ms", 1500) or 1500) / 1000.0,
        }
        self._pot_rearm = {                                       # 回到这条线才算本轮完成
            "hp": float(p.get("rearm_hp", 0) or 0),
            "mp": float(p.get("rearm_mp", 0) or 0),
        }
        self._pot_latched = {"hp": False, "mp": False}
        self._pot_at = {"hp": 0.0, "mp": 0.0}
        self._pot_reads = {"hp": 0, "mp": 0}
        self._pot_last = {}        # 上次按药时的 hp/mp 值 (判"连按没回血")
        self._pot_flat = {}        # 连按但没回升的次数
        self._prev_hp = None                       # 上一帧 HP (检测受击掉血)
        self.dmg_hp_drop = float(p.get("damage_hp_drop", 0.03))
        self._ack_fail = 0
        self._ack_resync_seen = 0      # injector.resync_serial 的上次值 (变化=已自救 -> 清零)
        self._ack_heal_until = 0.0     # ACK 自救冷却截止 (期间不再重复释放/resync)
        self._survive_hold_until = 0.0  # 低血保命窗口 (期间不出刀, 优先撤离)
        self._emerg_cd = 0.0           # 门禁期间保命喝药的最小间隔
        self.holds.pause("gate")     # 启动即暂停注入, 等第一帧门禁通过再恢复
        self._break_until = 0.0
        self._deadlines = {}
        # 诊断页运行时开关 (features 段, 与 UI 共享同一 dict -> 即时生效)
        self._feat = cfg.get("features") or {}
        self.cfg = cfg                  # 宠物喂食等线程要读整份配置 (原实现只存切片)
        # 简易巡逻 (对齐 Mdd/KING): 走到屏幕边缘掉头, 不依赖路线/小地图/跳跃
        _pt = cfg.get("patrol") or {}
        self.patrol_on = bool(_pt.get("enabled", False))
        from nav.patrol_fsm import DegradedPatrol
        self._degraded_patrol = DegradedPatrol(_pt, self.prim, self.rng)
        self._t_end = None
        self._t_status = 0.0
        self._loop_n = 0
        self._t_status0 = 0.0
        # 分段耗时累计 (诊断"主循环慢": 每圈各段用了多少秒)
        self._sec = {"vis": 0.0, "combat": 0.0, "nav": 0.0, "dbg": 0.0}
        # 攻击独立高频线程 (解耦慢主循环: 怪进攻击框的第一时间就打)
        self._atk_stop = threading.Event()
        self._atk_thread = None
        self._atk_lock = threading.Lock()
        self._fight_until = 0.0     # 有怪在攻击框 -> 暂停巡逻(站桩打) 的截止时刻
        self._last_atk_t = 0.0      # 最近一次注入攻击的时刻 (攻击定住角色: 看门狗/判卡要放行)
        # ---- AOE 群攻 (对齐 ADS 的 aoe_monster_count) ----
        # 攻击框内怪 >= aoe_min_mobs 且配置了 aoe_key -> 改放群攻键 (清群怪提速)
        self.aoe_key = str((cfg.get("mob") or {}).get("aoe_key", "") or "").strip()
        self.aoe_min_mobs = int((cfg.get("mob") or {}).get("aoe_min_mobs", 3) or 3)
        self.aoe_cd = float((cfg.get("mob") or {}).get("aoe_cooldown_s", 1.5) or 1.5)
        self._next_aoe = 0.0
        # 黄点更新速率统计 (诊断用: 状态行显示 dot=xxHz)
        self._dot_n = 0
        self.dot_hz = 0.0
        self._dot_t0 = 0.0
        # 2026-10-27: 黄点独立刷新线程 —— 主循环一卡(1s/圈)黄点就停更,
        # 导航/诊断页看到的位置就是旧的。这里 30Hz 自己读帧+定位, 与主循环解耦。
        # 黄点抗丢失状态: 上次确认的位置/时刻, 以及连续跳变计数
        self._dot_hold = None
        self._dot_last_ok_t = 0.0
        self._dot_jump_n = 0
        self._dot_lock = threading.RLock()
        self._dot_stop = threading.Event()
        self._dot_thread = None
        # 打怪↔巡逻优先级 (用户定: 有怪打怪, 无怪巡逻):
        #   stand_and_attack=true -> 怪进攻击框就松方向键停步打, 怪没了立刻恢复巡逻
        #   false -> 边走边打, 只有左右夹怪才站住 (both_sides_stand_attack)
        # 实现: 只压制"导航移动"(_stand_until), 不压制攻击 -> 不是暂停来源
        self.stand_and_attack = bool((cfg.get("mob") or {}).get(
            "stand_and_attack", False))
        self.both_sides_stand = bool((cfg.get("mob") or {}).get(
            "both_sides_stand_attack", True))
        # 停步打的高度带(px): 只有"同层够得着"的怪才值得停下打; 上下台阶的怪
        # (|dy| 超过此值)照旧边走边打/继续巡逻, 免得站着挥空(0=沿用检测带)
        self.stand_band_y = float((cfg.get("mob") or {}).get("stand_band_y", 70) or 0)
        # 先转身再打（怪在身后先转身；朝向由视觉引擎确认，无模板时退回注入意图）
        _mo_f = cfg.get("mob") or {}
        self.face_turn_ms = float(_mo_f.get("face_turn_ms", 110) or 110)
        self.face_dead_zone_px = float(
            _mo_f.get("face_dead_zone_px", 4) or 0)
        self.face_retry_s = max(0.02, float(
            _mo_f.get("face_retry_ms", 120) or 120) / 1000.0)
        self.facing_lock_s = max(0.0, float(
            _mo_f.get("facing_lock_ms", 450) or 450) / 1000.0)
        self._face_log_t = 0.0
        # 射程/高度带「以感知页设置为准」(2026-10-24 修用户报的"设置了不生效"):
        # 逐图 attack_range 会在路线加载时把 combat.engage/band_y 覆盖掉，
        # 用户在感知页填的 150/80 一开跑就变成图里的 250/70 —— 看起来就是"设置没用"。
        # range_explicit=true 时跳过逐图覆盖；想回到"逐图自动框"就设 false。
        self.range_explicit = bool((cfg.get("mob") or {}).get("range_explicit", False))
        self._range_explicit_logged = False
        self._stand_until = 0.0
        self._stand_logged = False
        self._hold_t = 0.0             # 本次停步打从何时开始 (4s 上限, 防站着打空气)
        self._last_lock_serial = -1    # 新锁定目标 -> 立刻打第一下

        # 自动拾取: 勾选 UI「自动拾取」开启; 键位 = keybinds 的 pickup (Z)
        # mode=tap (默认, 用户要的): 每 0.3~0.7s 随机点按一次拾取键
        # mode=hold: KING 原版, 长按拾取键由游戏连捡
        _pk = cfg.get("pickup") or {}
        self.pickup_mode = str(_pk.get("mode", "tap")).lower()      # tap | hold
        _te = _pk.get("tap_every_s", [0.15, 0.35]) or [0.15, 0.35]
        try:
            self.pickup_tap_every = (float(_te[0]), float(_te[1]))
        except (TypeError, ValueError, IndexError):
            self.pickup_tap_every = (0.15, 0.35)
        self.pickup_release_on_mob = bool(_pk.get("release_on_monster", False))
        self._pickup_on = False
        self._pickup_logged = False
        self._next_pick = 0.0

        # 战斗/怪物控制 (抽出到 combat/controller.py)
        self.combat = CombatController(cfg, injector, self.prim, self.rng)
        from combat.fsm import CombatFSM
        self.fsm = CombatFSM(log=print)      # 05 P1：只读聚合状态，不参与控制
        self._loot_until = 0.0               # P5: 击杀后短暂 LOOTING 窗口
        self._fsm_prev_target_status = ""
        self._startup_jump_done = False
        self._frame = None
        self._facing_lock = threading.RLock()
        self._turn_guard_until = 0.0
        self._facing = "right"       # 注入意图账本；视觉有效时 _get_facing 取视觉
        # P3 自动卖装 / P4 任务自动化 (配置启用才构建)
        self.autosell = None
        self.task = None
        _as = cfg.get("autosell") or {}
        if _as.get("enabled"):
            from vision.autosell import SellAssistant
            self.autosell = SellAssistant(_as, self.inj)
        _tk = cfg.get("task") or {}
        if _tk.get("enabled"):
            from vision.taskclicker import TaskClicker
            self.task = TaskClicker(_tk, self.inj)
        # 安全守卫 (验证码/死亡血条 -> fail-safe 停手)
        self.safety = None
        self._safety_logged = False
        self._next_safety = 0.0
        _sw = cfg.get("safety_watch") or {}
        if _sw.get("enabled", True):
            try:
                from vision.safety import SafetyWatch
                _s = SafetyWatch(_sw)
                if _s.ready():
                    self.safety = _s
            except Exception:
                pass

        # 地图身份门禁 (借鉴麦嘟嘟"地图匹配"): 有模板即校验, 无模板静默跳过
        self.mapgate = None
        self._mm_miss = 0
        self._nav_freeze_until = 0.0     # 意外切图兜底: 冻结导航到该时刻
        self._map_guard_miss = 0         # 连续可疑帧
        self._map_guard_sig = None       # 小地图尺寸基线
        self._dot_prev_y = None          # 上一帧黄点 canvas y
        self._map_guard_log_t = 0.0
        mm = cfg.get("minimap") or {}
        if mm.get("enabled", True):
            from vision.minimap import MapGate
            gate = MapGate(mm)
            if gate.exists:
                self.mapgate = gate
                print(f"[map] 地图门禁: thr={gate.thr} "
                      f"{'enforce=中止' if gate.enforce else 'pause=只暂停'} {gate.path}")
            else:
                print(f"[map] 地图门禁: 无模板 ({gate.path}), 跳过 — UI 感知页可播种")

        # 掉线自动检测+点确定 (三层: HP/MP/EXP 冻住 -> 疑似 -> 模板确认 -> 点【确定】)
        self.discdet = None
        rc = cfg.get("reconnect") or {}
        if rc.get("enabled", True):
            from vision.disconnect import DisconnectDetector
            dd = DisconnectDetector(rc)
            if dd.exists:
                self.discdet = dd
                self._recon_on = True
                self._recon_freeze_s = float(rc.get("freeze_s", 4.0))
                self._recon_gap = float(rc.get("check_gap_s", 2.0))
                self._recon_next = 0.0
                self._recon_stage = None
                self._recon_until = 0.0
                self._recon_last = None
                self._recon_t = 0.0
                self._recon_warned = False
                # 自动登录 (第2步): 账号密码交给**游戏内「自动登录」**, 本工具不打字
                self._rl_on = bool(rc.get("auto_login", False))
                self._rl_enter = bool(rc.get("login_enter", False))
                self._rl_pwd_delay = float(rc.get("pwd_delay_s", 3.0))
                self._rl_timeout = float(rc.get("login_timeout_s", 90.0))
                self._rl_record = bool(rc.get("record_login", False))
                # 大区/频道/角色 三步 (键盘选择: 方向键×(序号-1) + 回车; 0/空=跳过该步)
                def _idx(k):
                    try:
                        return max(0, int(float(rc.get(k, 0) or 0)))
                    except (TypeError, ValueError):
                        return 0
                self._rl_server = _idx("server_idx")
                self._rl_channel = _idx("channel_idx")
                self._rl_char = _idx("char_idx")
                _dirs = ("up", "down", "left", "right")
                def _dir(k, d):
                    v = str(rc.get(k, d) or d).strip().lower()
                    return v if v in _dirs else d
                self._rl_keys = {
                    "大区": _dir("server_key", "down"),
                    "频道": _dir("channel_key", "down"),
                    "角色": _dir("char_key", "down"),
                }
                self._rl_step_wait = float(rc.get("step_wait_s", 1.5) or 1.5)
                # 「连接」按钮 (登录界面那块木牌): 有模板优先模板匹配, 否则用固定坐标
                _cc = rc.get("connect_click") or [0, 0]
                try:
                    self._rl_conn_xy = ((int(_cc[0]), int(_cc[1]))
                                        if (int(_cc[0]) or int(_cc[1])) else None)
                except (TypeError, ValueError, IndexError):
                    self._rl_conn_xy = None
                self._rl_conn_thr = float(rc.get("connect_thres", 0.8) or 0.8)
                self._rl_conn_tries = max(1, int(rc.get("connect_tries", 3) or 3))
                self._rl_hp_back = float(rc.get("hp_back_min", 0.005) or 0.005)
                # 登录怎么"按"按钮: 鼠标点击在 A 端可能被**指针加速/指针速度**缩放
                # (实测相对移动被缩放 0.5~0.7 倍且非线性 -> 绝对定位点不准),
                # 所以支持退回**键盘** (回车/Tab+回车), 键盘不受坐标影响。
                self._rl_input = str(rc.get("login_input", "auto") or "auto").strip().lower()
                _plan = {"keyboard": ["enter", "tab_enter", "enter"],
                         "mouse": ["click", "click", "click"]}.get(
                             self._rl_input, ["enter", "tab_enter", "click"])
                # auto: **回车优先** (实测最稳), 再 Tab+回车, 最后才试鼠标点击。
                # 为什么不让鼠标排第一: 鼠标点击可能落在账号下拉/勾选框上, 把焦点带跑,
                #   之后回车就不生效了 (实测"连接"反而点不动了)。
                self._conn_plan = _plan
                # 键盘选频道: 4 列网格 -> 先 RIGHT 到列, 再 DOWN 到行 (channel_cols=0 用线性↓)
                self._rl_chan_cols = max(0, int(rc.get("channel_cols", 4) or 0))
                # 闭环点击: 从画面找光标 -> 修正到误差 <= tol 再点
                self._rl_cursor_tol = int(rc.get("cursor_tol_px", 6) or 6)
                self._rl_cursor_tries = max(1, int(rc.get("cursor_tries", 4) or 4))
                # 闭环是否**按误差修正**: 默认 false = 只报不修 (开环已够准, 修正会被
                # 场景动画块带偏 -> 震荡)
                self._rl_cursor_fix = bool(rc.get("cursor_fix", False))
                self._rl_click_settle = float(rc.get("click_settle_s", 1.0) or 1.0)
                self._rl_click_lead = float(rc.get("click_lead_s", 0.4) or 0.0)
                # 每次点击前是否重新撞角定原点 (true=绝对可靠但每步飞一次; false=记账相对移动)
                self._rl_home_each = bool(rc.get("home_each_click", True))
                # 层0: 人已经在登录界面(【连接】按钮可见)时, 直接开跑登录流程
                self._rl_at_login = bool(rc.get("login_when_at_login", True))
                self._login_auto_next = 0.0
                self._login_auto_cnt = 0
                self._rl_conn_tpl = None
                _ctp = str(rc.get("connect_template") or "").strip()
                if _ctp:
                    try:
                        import cv2 as _cv2
                        from core.imgio import imread_u
                        self._rl_conn_tpl = imread_u(_ctp, _cv2.IMREAD_COLOR)
                    except Exception:  # noqa: BLE001
                        self._rl_conn_tpl = None
                self._login_seq = []
                # 大区/频道/角色: 有坐标列表就**按坐标点击**(比键盘准); 否则退回键盘方向键
                def _clicks(key):
                    out = []
                    for it in (rc.get(key) or []):
                        try:
                            out.append((int(it[0]), int(it[1])))
                        except (TypeError, ValueError, IndexError):
                            pass
                    return out
                self._rl_clicks = {"大区": _clicks("server_click"),
                                   "频道": _clicks("channel_click"),
                                   "角色": _clicks("char_click")}
                # 每步选完之后的"确认/进入"按钮 (如频道界面的「到选择的世界去」)
                def _one(key):
                    v = rc.get(key) or None
                    try:
                        return (int(v[0]), int(v[1])) if v and (int(v[0]) or int(v[1])) else None
                    except (TypeError, ValueError, IndexError):
                        return None
                self._rl_confirms = {"大区": _one("server_confirm_click"),
                                     "频道": _one("channel_confirm_click"),
                                     "角色": _one("char_confirm_click")}
                self._login_i = 0
                self._rl_rec_n = 0
                self._rl_rec_t = 0.0
                self._ok_cnt = 0
                _rl_txt = (f"; 自动登录={'开' if self._rl_on else '关'}"
                           + (" (账号密码由游戏内「自动登录」记住)" if self._rl_on else ""))
                if self._rl_on:
                    _picks = [f"{n}第{i}个" for n, i in
                              (("大区", self._rl_server), ("频道", self._rl_channel),
                               ("角色", self._rl_char)) if i > 0]
                    _rl_txt += ("; 登录后选择: " + "→".join(_picks)
                                if _picks else "; 登录后不选(直接等进游戏)")
                print(f"[reconnect] 掉线检测: 模板={dd.path} conf={dd.conf} "
                      f"冻住{self._recon_freeze_s}s -> 疑似 -> 限流{self._recon_gap}s "
                      f"查一次{_rl_txt}")
            else:
                print(f"[reconnect] 掉线检测: 无模板 ({dd.path}), 跳过 — "
                      f"UI 感知页「> 截取掉线对话框」")
        else:
            self._recon_on = False

        # M6c 小地图角色点 (黄点): 定位 + 两帧确认 + 路线平台门禁
        # (借鉴麦嘟嘟 pathfinder "启动前重新识别黄点 / 黄点不在路线平台上")
        self.ppoint = None
        self._dot_hit = None        # 最近一次命中 (观察/日志)
        self._dot = None            # 两帧确认后的黄点 (ROI 裁剪坐标)
        self._dot_route = None      # 对齐到路线坐标的黄点 (原样位置, 落地等待也用)
        self._dot_plat = None       # 黄点吸附到的平台 (None=离平台)
        self._dot_ys = None         # 黄点纵向 EMA (平台归属平滑, 防几 px 抖来抖去)
        self._dot_excl = {}         # 拉黑候选桶 -> 解禁时刻 (按下方向仍不动=静态干扰)
        self._dot_lock_pos = None   # 上一次「候选不动」判定的位置
        self._dot_lock_bucket = None
        self._dot_lock_t = 0.0
        self._off_route = 0         # 连续离线计数 (>=3 -> 暂停注入)
        self._off_logged = False
        self.nav = None             # M7a 路线导航 (route+底图+站桩点齐才装配)
        self.cl = None              # 颜色线导航 (nav.mode=colorline 时装配)
        # nav 段配置 (原来从未定义 -> _assemble_colorline 里 self.cfg_nav 必抛
        # AttributeError, 被 except 吞掉 -> 颜色线整条链路成了死代码)
        self.cfg_nav = cfg.get("nav") or {}
        self._mapid_result = None   # 后台认图的结果 (主循环只读这个)
        self._mapid_busy = False
        rp = dict(cfg.get("route_point") or {})
        # player 段里的黄点参数 (dot_stuck_seconds / dot_max_jump_px) 也要生效
        _pl = cfg.get("player") or {}
        for _k in ("dot_stuck_seconds", "dot_max_jump_px"):
            if _k in _pl and _k not in rp:
                rp[_k] = _pl[_k]
        if rp.get("enabled", True):
            from vision.marker import PlayerPoint
            self.ppoint = PlayerPoint(rp)
            print(f"[dot] 角色点: HSV{rp.get('hsv_lo', [18, 60, 80])}-"
                  f"{rp.get('hsv_hi', [35, 255, 255])} 面积{rp.get('min_area', 4)}-"
                  f"{rp.get('max_area', 400)} 两帧确认 tol={rp.get('tol_px', 6)}px")

        # 路线载入 (route.enabled 才读; 平台门禁与 M7 执行共用)
        self.route_map = None
        self.route_base = None
        self._base_yellow = None
        rt = cfg.get("route") or {}
        self.rt_cfg = rt
        self.route_name = str(rt.get("file") or "")
        # 地图自动识别 (人在哪张图就用哪张图): 启动时由 Session 认一次, 运行中每 3s
        # 再看一眼小地图 —— 换了图就结束本图循环, 由 Session 按新图重建
        self.auto_map = bool(rt.get("auto_map", True))
        self.mapid = None
        self.map_changed = None
        self._map_hits = 0
        self._t_mapid = 0.0
        if self.auto_map:
            try:
                from vision.mapid import MapIdentifier
                self.mapid = MapIdentifier()
            except Exception as _e:  # noqa: BLE001
                print(f"[mapid] 地图识别不可用: {_e!r}")
        self.route_debug = bool(rt.get("debug", False))
        # 调试图落盘 (debug_minimap/debug_frame): 默认关 — 主循环里写 1920x1080
        # 调试图每圈要几百 ms, 会把导航循环拖到 1s+ (判卡误报/起跳等不到重试)
        self._dbg_img = bool(rt.get("debug_img", False))
        self._t_dbg = 0.0
        self._t_dbgimg = 0.0
        # ★ P0-1：新路线（config/routes_new/<map_id>.json）优先于旧 routes/*.json
        _nm_loaded = False
        if rt.get("enabled") and rt.get("file"):
            try:
                _nm_loaded = self._load_newmap_route(rt)
            except Exception as _e:                    # noqa: BLE001
                print(f"[route] 新路线加载异常(回退旧路线): {type(_e).__name__}: {_e}")
                _nm_loaded = False
        if rt.get("enabled") and rt.get("file") and not _nm_loaded:
            import os as _os
            from route import RouteMap
            _p = _os.path.join("routes", f"{rt['file']}.json")
            if _os.path.exists(_p):
                _m = RouteMap.load(_p)
                # 起跳/下跳自动补回程 (默认开): 用户只画"要跳上去"的方向也能整圈巡逻
                _m.params["auto_reverse"] = bool(rt.get("auto_reverse", True))
                if _m.base_image and not getattr(self, "_single_src", True):
                    from core.imgio import imread_u
                    self.route_base = imread_u(
                        _os.path.join("routes", _m.base_image))
                if getattr(self, "_single_src", True):
                    # 单源模式：底图不再参与定位（坐标/平台/门禁都由官方图给）
                    self.route_map = _m
                    self.route_base = None
                    self._dot_ys = None
                    self._dot_plat = None
                    if self.ppoint is not None:
                        if _m.coord_size:
                            self.ppoint.coord = tuple(_m.coord_size)
                        _cw = int((_m.coord_size or [250, 99])[0])
                        _ch = int((_m.coord_size or [250, 99])[1])
                        self.ppoint.set_roi_size(_cw, _ch)
                        if self.use_route_minimap_rect and _m.minimap_rect:
                            self.ppoint.set_roi_rect(_m.minimap_rect, pad=6)
                            self._mm_pad = 6
                            _rr = self.ppoint.map_rect_info()
                            print(f"[roi] 逐图小地图裁剪 rect=({_rr[0]},{_rr[1]},"
                                  f"{_rr[2]},{_rr[3]}) pad={_rr[4]} (单源: 来自 {rt['file']})")
                    if self.mapgate is not None:
                        print("[map] 单源模式: 门禁改用官方台沿命中, 停用模板门禁")
                        self.mapgate = None
                    try:
                        from route.audit import audit_route, format_findings
                        _fnd = audit_route(_m)
                        if _fnd:
                            print("[route-audit] " + format_findings(
                                getattr(_m, "name", "路线"), _fnd, limit=6))
                    except Exception:                  # noqa: BLE001
                        pass
                    print(f"[route] 路线加载(单源): {rt['file']}  {_m.counts_text()}"
                          f"  底图=不使用(官方图代)")
                    self.apply_route_combat_params(rt, _m)
                    if _m.stations or _m.platforms:
                        from nav.executor import Navigator
                        self.nav = Navigator(_m, rt, self.prim,
                                             dot_src=self._fresh_route_dot,
                                             can_move=self._nav_can_move)
                        self.nav.on_direction = self._set_facing
                        if getattr(self, "_path_src", "route") == "graph":
                            self._install_graph_planner()
                        if getattr(self, "_patrol_src", "route") == "graph":
                            self._apply_graph_patrol_order()
                        print(f"[nav] 路线导航就绪(单源): burst={rt.get('burst_ms', 100)}ms "
                              f"air={rt.get('air_ms', 260)}ms tol={rt.get('tol_px', 10)}px")
                elif self.route_base is None:
                    # 单源/无底图: 用官方小地图 PNG 当"静态黄块"参照（黄点识别更准）
                    try:
                        import cv2 as _cv
                        import numpy as _np
                        from world.mapdata import resolve_data_dir
                        _mid = str(getattr(self, "_world_map_id", "") or "")
                        _png = os.path.join(resolve_data_dir(
                            getattr(self, "_world_dir", "") or "data/world"),
                            "maps", f"{_mid}.png") if _mid else None
                        if _png and os.path.exists(_png) and self.ppoint is not None:
                            from core.imgio import imread_u
                            _im = imread_u(_png)
                            if _im is not None:
                                _cs = getattr(self.route_map, "coord_size", None) or \
                                    [_im.shape[1], _im.shape[0]]
                                _im = _cv.resize(_im, (int(_cs[0]), int(_cs[1])))
                                _bh = _cv.cvtColor(_im, _cv.COLOR_BGR2HSV)
                                _lo = _np.array(self.ppoint.hsv_lo, _np.uint8)
                                _hi = _np.array(self.ppoint.hsv_hi, _np.uint8)
                                self._base_yellow = _cv.inRange(_bh, _lo, _hi) > 0
                                print(f"[dot] 静态黄块参照=官方小地图 {_mid}.png "
                                      f"({int(_cs[0])}x{int(_cs[1])})")
                    except Exception as _e:            # noqa: BLE001
                        print(f"[dot] 官方小地图黄域掩膜失败(忽略): {_e!r}")
                    # 无底图则黄点无法映射路线坐标 -> 门禁/执行一律不武装
                    # (否则永远 off-route 误停), 先在路线页截取底图
                    print(f"[route] 路线 {rt['file']} 无底图 "
                          f"— 平台门禁停用 (先在路线页「手动框选截取」)")
                else:
                    self.route_map = _m
                    # 路线体检 (route/audit.py): 导航开始前把"画歪了/断链"的地方量出来。
                    # 原来这个模块只有 tools/route_audit.py 在用 -> 应用启动前从不做体检。
                    try:
                        from route.audit import audit_route, format_findings
                        _fnd = audit_route(_m)
                        if _fnd:
                            print("[route-audit] " + format_findings(
                                getattr(_m, "name", "路线"), _fnd, limit=6))
                        else:
                            print("[route-audit] 路线体检通过, 无异常")
                    except Exception as _e:  # noqa: BLE001
                        print(f"[route-audit] 体检失败(不阻塞导航): {_e!r}")
                    self._dot_ys = None       # 换图: 纵向平滑与平台滞后重来
                    self._dot_plat = None
                    # 底图黄域掩膜: 用于把"底图同位置也是黄的静态块(装饰/蘑菇)"
                    # 降权, 只认"底图处不是黄"的活标记 (小地图本就静止,
                    # 角色标记是唯一会移动的黄点)
                    try:
                        import cv2 as _cv
                        import numpy as _np
                        _bh = _cv.cvtColor(self.route_base, _cv.COLOR_BGR2HSV)
                        _lo = _np.array(self.ppoint.hsv_lo, _np.uint8)
                        _hi = _np.array(self.ppoint.hsv_hi, _np.uint8)
                        self._base_yellow = _cv.inRange(_bh, _lo, _hi) > 0
                    except Exception:  # noqa: BLE001
                        self._base_yellow = None
                    if self.ppoint is not None:
                        # 坐标空间: 优先路线 coord_size; 缺失则用底图尺寸兜底
                        # (否则实时裁剪与底图尺寸不符 -> 对齐失败 off-route)
                        if _m.coord_size:
                            self.ppoint.coord = tuple(_m.coord_size)
                        else:
                            self.ppoint.coord = (self.route_base.shape[1],
                                                 self.route_base.shape[0])
                            print(f"[route] coord_size 缺失 — 用底图尺寸 "
                                  f"{self.ppoint.coord[0]}x{self.ppoint.coord[1]} "
                                  f"当坐标空间 (建议路线页重截底图对齐小地图)")
                        # 小地图裁剪宽高按本路线底图尺寸 (不同地图小地图大小不同;
                        # 全局固定一个尺寸会裁掉大图右侧的角色标记 -> 锁到装饰)
                        self.ppoint.set_roi_size(self.route_base.shape[1],
                                                 self.route_base.shape[0])
                        # 逐图 minimap_rect (对齐麦嘟嘟: 每张图自带小地图矩形,
                        # 换图/换分辨率不用重标全局 ROI; 四周留 pad 交给 align_base 纠偏)
                        if self.use_route_minimap_rect and _m.minimap_rect:
                            self.ppoint.set_roi_rect(_m.minimap_rect, pad=6)
                            self._mm_pad = 6
                            _rr = self.ppoint.map_rect_info()
                            print(f"[roi] 逐图小地图裁剪 rect=({_rr[0]},{_rr[1]},"
                                  f"{_rr[2]},{_rr[3]}) pad={_rr[4]} "
                                  f"(来自 {rt['file']})")
                        else:
                            self.ppoint.clear_roi_rect()
                    if self.mapgate is not None:
                        # 已加载路线底图 -> 用底图对齐(align_base asc)做地图门禁
                        # (逐路线、尺寸自动对), 停用全局模板门禁: 单一模板文件在
                        # 换图时必然对不上, 会造成"换了图就 MAP_MISMATCH 不前"
                        print("[map] 已加载路线底图 — 改用底图对齐(asc)做地图门禁, "
                              "停用全局模板门禁")
                        self.mapgate = None
                    print(f"[route] 路线加载: {rt['file']}  "
                          f"{_m.counts_text()}  底图=有")
                    # 逐图攻击框 (对齐麦嘟嘟 map.json 的 attack_range_pixels/height):
                    # 每张图射程不同, 用全局 ±150×±80 打所有图 -> 有的图打不着/隔层乱打
                    self.apply_route_combat_params(rt, _m)
                    # M7a 导航装配: 底图 (定位前提) + 站桩点 (目标) 都在才跑
                    if _m.stations or _m.platforms:
                        from nav.executor import Navigator
                        self.nav = Navigator(_m, rt, self.prim,
                                             dot_src=self._fresh_route_dot,
                                             can_move=self._nav_can_move)
                        # 导航按住/重按方向成功 -> 立刻回传朝向, 消除账本滞后
                        self.nav.on_direction = self._set_facing
                        # ★ G8-1: 巡逻顺序改用官方图闭环（执行仍是旧 Navigator）
                        # ★ G8-2: 规划改用官方图 A*（执行仍是旧技能），失败回落旧规划
                        if getattr(self, "_path_src", "route") == "graph":
                            try:
                                self._install_graph_planner()
                            except Exception as _e:        # noqa: BLE001
                                print(f"[nav] 图规划安装失败(用旧规划): {type(_e).__name__}: {_e}")
                        if getattr(self, "_patrol_src", "route") == "graph":
                            try:
                                self._apply_graph_patrol_order()
                            except Exception as _e:        # noqa: BLE001
                                print(f"[nav] 图巡航顺序应用失败(保持原序): {type(_e).__name__}: {_e}")
                        print(f"[nav] 路线导航就绪: {len(_m.stations)} 站桩轮巡  "
                              f"burst={rt.get('burst_ms', 100)}ms  "
                              f"air={rt.get('air_ms', 260)}ms  "
                              f"tol={rt.get('tol_px', 10)}px  "
                              f"超时={rt.get('step_timeout_s', 6.0)}s")
                        # 颜色线导航 (nav.mode=colorline): 另一条实验通道,
                        # 原来从没被调用过 -> self.cl 永远是 None(死代码)
                        if str((self.cfg_nav or {}).get("mode", "")).lower() == "colorline":
                            self.cl = self._assemble_colorline()
                            if self.cl is None:
                                print("[nav] 颜色线导航装配失败, 回退平台导航")
                    else:
                        print("[route] 路线无站桩点 — 只门禁+战斗, 不移动 "
                              "(路线页画站桩点)")
            else:
                print(f"[route] 路线文件缺失: {_p} — 按路线移动停用")

    def apply_route_combat_params(self, rt, rmap) -> list:
        """逐图攻击框 (麦嘟嘟 map.json 的 attack_range_pixels/height) -> combat。

        每张图射程不同, 一直用全局 ±150×±80 会出现"这图打不着/隔层乱打"。
        夹在 [60,420]×[20,180]: 导入图若出现离谱值也不会把框放到整屏。
        返回变更说明 (供测试断言); 有变化时打一行日志。
        """
        chg = []
        if not self.use_route_attack_range or self.combat is None or rmap is None:
            return chg
        if self.range_explicit:
            # 感知页显式设置优先: 不再被逐图 attack_range 覆盖 (只提示一次)
            if not self._range_explicit_logged:
                self._range_explicit_logged = True
                print(f"[mob] 射程/高度带以感知页设置为准 "
                      f"(±{self.combat.engage:.0f}×±{self.combat.band_y:.0f}px, "
                      f"跳过逐图 attack_range; 想用逐图框请把 "
                      f"mob.range_explicit 设为 false)")
            return chg
        params = getattr(rmap, "params", None) or {}
        try:
            arx = float(params.get("attack_range_pixels") or 0)
            ary = float(params.get("attack_range_height_pixels") or 0)
        except (TypeError, ValueError):
            return chg
        if arx >= 60:
            v = min(max(arx, 60.0), 420.0)
            if abs(v - self.combat.engage) > 0.5:
                chg.append(f"横向 {self.combat.engage:.0f}→{v:.0f}")
                self.combat.engage = v
        if ary >= 20:
            v = min(max(ary, 20.0), 180.0)
            if abs(v - self.combat.band_y) > 0.5:
                chg.append(f"纵向 {self.combat.band_y:.0f}→{v:.0f}")
                self.combat.band_y = v
                if self.stand_band_y > 0:
                    self.stand_band_y = v
        if chg:
            _name = rt.get("file", "?") if isinstance(rt, dict) else "?"
            print(f"[mob] 逐图攻击框: {' '.join(chg)} (来自 {_name} 的 attack_range)")
        return chg

    def _why_off_route(self, dot, rx, ry, asc) -> str:
        """离线原因三选一 (fail-safe 日志/状态): 丢点 / 对齐失败 / 不在平台

        rx=None 是对齐失败分支 — 曾直接格式化 {rx:.0f} 会 TypeError 崩循环,
        三分支显式覆盖, preflight [5] 锁定。
        """
        if dot is None:
            return "黄点丢失/未确认"
        if rx is None:
            return (f"底图对齐失败 (asc={asc:.2f}) — 无法映射路线坐标"
                    f" [小地图框/底图不一致: 感知页重标小地图后, 到路线页"
                    f"「保存(含底图)」重截一次本图底图]")
        near = ""
        if self.route_map is not None and self.route_map.platforms:
            p = min(self.route_map.platforms, key=lambda q: abs(q.y - ry))
            if p.x0 <= rx <= p.x1:
                dxp = 0.0
            else:
                dxp = min(abs(rx - p.x0), abs(rx - p.x1))
            near = (f" [最近平台 {p.id} x[{p.x0},{p.x1}] y={p.y} "
                    f"Δy={ry - p.y:+.0f} Δx={dxp:.0f} snap={self.route_map.snap}]")
        return f"黄点 ({rx:.0f},{ry:.0f}) 不在路线平台上{near}"


    def _pick_dot(self, hit):
        from farm.dot_track import pick_dot as _impl
        return _impl(self, hit)


    # ------------------------------------------------------------ 官方几何/世界坐标(W1)
    def _world_init(self) -> bool:
        """懒加载官方地图 + 视口定位（用官方 canvas 做模板匹配，1:1 定位）。"""
        if getattr(self, "_world_loc", None) is not None:
            return True
        if not getattr(self, "_world_on", False) or not self._world_map_id:
            return False
        try:
            from world.mapdata import load_map
            omap = load_map(self._world_dir, self._world_map_id)
            if omap is None or not omap.calibratable:
                print(f"[world] 官方数据缺失/不可换算: {self._world_map_id} @ {self._world_dir}")
                self._world_on = False
                return False
            self._world_omap = omap
            # 视口定位（用当前帧 + 官方底图）
            from world.minimap import locate_view_by_canvas
            fr = getattr(self, "_frame", None)
            view = locate_view_by_canvas(fr, omap.canvas) if fr is not None else {}
            self._world_view = view
            self._world_view_matched = bool((view or {}).get("matched"))
            self._world_pad = None                # 初始化后一律重算（避免沿用旧值）
            self._world_pad_locked = False
            if not self._world_view_matched:
                print("[world] 视口暂未匹配：等首帧就绪后自动补测（pad 将按实测重算）")
            base = getattr(self, "route_base", None)
            rs = ((base.shape[1], base.shape[0]) if base is not None
                  else (248.0, 100.0))
            scale = (omap.canvas_w / float(rs[0]), omap.canvas_h / float(rs[1]))
            from world.locator import WorldLocator
            self._world_loc = WorldLocator(omap, foot_offset=self._world_foot_off,
                                           canvas_scale=scale)
            _box = (view or {}).get("box")
            print(f"[world] 官方几何已接入 map={self._world_map_id} "
                  f"canvas={omap.canvas_w}x{omap.canvas_h} "
                  f"world={omap.world_w:.0f}x{omap.world_h:.0f} "
                  f"center=({omap.center_x:.0f},{omap.center_y:.0f}) "
                  f"台沿{len(omap.footholds)}/绳梯{len(omap.ladders)}/门{len(omap.portals)} "
                  f"| 视口定位 box={_box} scale={(view or {}).get('scale')} "
                  f"score={(view or {}).get('score', -1):.3f} "
                  f"matched={(view or {}).get('matched')}")
            self._world_calibrate_platforms()
            if self._world_attr:
                self._world_attr_build()
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[world] 初始化失败（已降级为无官方数据）: {type(e).__name__}: {e}")
            self._world_on = False
            return False

    def _world_locate_retry(self) -> dict:
        """启动时帧未就绪 -> 有画面后补一次视口定位（并允许重算 pad）"""
        try:
            fr = getattr(self, "_frame", None)
            omap = getattr(self, "_world_omap", None)
            if fr is None or omap is None or getattr(omap, "canvas", None) is None:
                return {}
            from world.minimap import locate_view_by_canvas
            v = locate_view_by_canvas(fr, omap.canvas) or {}
            if v.get("matched"):
                self._world_view = v
                self._world_pad = None            # 有实测 -> 允许重算
                self._world_pad_locked = False
                print(f"[world] 视口对齐(补测): box={v.get('box')} "
                      f"scale={v.get('scale')} score={v.get('score', -1):.3f}")
            return v
        except Exception as e:                    # noqa: BLE001
            print(f"[world] 视口补测失败(忽略): {e!r}")
            return {}

    def _world_pad_from_view(self):
        """由视口定位结果算 (pad, scale)；不匹配返回 (None, None)"""
        rect = self.route_map.minimap_rect if self.route_map is not None else None
        omap = getattr(self, "_world_omap", None)
        if not rect or omap is None:
            return None, None
        view = getattr(self, "_world_view", None) or {}
        if not view.get("matched"):
            _lr = getattr(self, "_world_locate_retry", None)
            view = _lr() if callable(_lr) else {}
        box = view.get("box")
        if not view.get("matched") or not box:
            return None, None
        cfg_pad = int(getattr(self, "_mm_pad", 0) or 0)
        # δ = 视口在画面上的真实起点 - 我们记录的矩形起点
        # 真实 pad = 配置 pad + δ（crop_origin=rect-cfg，canvas=(frame-box)*k）
        dx = int(box[0]) - int(rect[0])
        dy = int(box[1]) - int(rect[1])
        if abs(dx) <= 2 and abs(dy) <= 2:
            pad = (cfg_pad, cfg_pad)              # 视口与矩形对齐 -> 用配置 pad
            src = "配置(视口对齐)"
        else:
            pad = (max(-8, min(16, cfg_pad + dx)),
                   max(-8, min(16, cfg_pad + dy)))
            src = f"配置{cfg_pad}+实测delta=({dx},{dy})"
        mx, my = int(rect[0]) - int(box[0]), int(rect[1]) - int(box[1])
        scale = None
        bw, bh = float(box[2]), float(box[3])
        vw, vh = float(rect[2]), float(rect[3])
        base_sc = (omap.canvas_w / vw, omap.canvas_h / vh)
        if bw > 8 and bh > 8:
            meas = (omap.canvas_w / bw, omap.canvas_h / bh)
            if (abs(meas[0] - base_sc[0]) <= base_sc[0] * 0.12
                    and abs(meas[1] - base_sc[1]) <= base_sc[1] * 0.12):
                scale = meas
                src += "/缩放实测"
        return pad, (scale, src, (mx, my), (bw, bh))

    def _world_geom(self) -> bool:
        """算出 pad 与缩放：裁剪内容 -> 官方 canvas。

        只有"已按实测锁定"才早退；否则至少每 1s 允许重算一次，
        以便拿到视口定位后把配置 pad 升级成实测 pad。
        """
        try:
            import time as _t
            _now = _t.monotonic()
        except Exception:                              # noqa: BLE001
            _now = 0.0
        if self._world_pad is not None:
            if getattr(self, "_world_pad_locked", False):
                return True
            if (_now - float(getattr(self, "_world_geom_t", 0.0))) < 1.0:
                return True
        self._world_geom_t = _now
        try:
            omap = self._world_omap
            rect = self.route_map.minimap_rect if self.route_map is not None else None
            if rect and omap is not None:
                _p = int(getattr(self, "_mm_pad", 0) or 0)
                _pad, _extra = self._world_pad_from_view()
                if _pad is not None:
                    self._world_pad = _pad
                    _scale_pack, _src, _mxy, _bwh = _extra
                    self._world_pad_locked = True
                else:
                    self._world_pad = (_p, _p)     # 还没匹配到视口 -> 用配置值
                    _scale_pack, _src, _mxy, _bwh = None, "配置(未匹配视口)", (0, 0), (0, 0)
                vw, vh = float(rect[2]), float(rect[3])
                self._world_scale = (_scale_pack
                                     or (omap.canvas_w / vw, omap.canvas_h / vh))
                _sig = (self._world_pad, tuple(round(v, 4) for v in self._world_scale))
                if getattr(self, "_world_chain_sig", None) != _sig:
                    self._world_chain_sig = _sig
                    print(f"[world] 坐标链: pad={self._world_pad}({_src}) "
                          f"scale=({self._world_scale[0]:.4f},{self._world_scale[1]:.4f}) "
                          f"view={int(vw)}x{int(vh)} canvas={omap.canvas_w}x{omap.canvas_h} "
                          f"| 实测 rect-box={_mxy} box={_bwh}")
            else:
                self._world_pad = (0, 0)
                self._world_scale = (1.0, 1.0)
            return True
        except Exception:                              # noqa: BLE001
            self._world_pad = (0, 0)
            self._world_scale = (1.0, 1.0)
            return False

    def _world_update_px(self, px, py) -> None:
        """小地图裁剪坐标 -> 世界坐标（不依赖 route 底图对齐）。"""
        if not getattr(self, "_world_on", False):
            return
        if not self._world_init():
            return
        if not self._world_geom():
            return
        loc = self._world_loc
        if loc is None or px is None:
            return
        padx, pady = self._world_pad
        sx, sy = self._world_scale
        loc.scale = (sx, sy)
        loc.off_x, loc.off_y = -padx, -pady
        r = loc.update(px, py)
        if not r:
            return
        st = self.st
        st["wx"], st["wy"] = r["world"]
        st["wsnap"] = r["snapped"]
        st["wfh"] = r["foothold"]
        # ★ P2-9: 画布坐标（已含 pad 偏移与 view->canvas 缩放），供 UI 画黄点
        st["wc"] = r["canvas"]
        self._world_n += 1
        try:
            import time as _t
            now = _t.monotonic()
        except Exception:                              # noqa: BLE001
            now = 0.0
        if (now - self._world_log_t) >= max(1.0, self._world_log_s):
            self._world_log_t = now
            cx, cy = r["canvas"]
            wx, wy = r["world"]
            swx, swy = r["snapped"]
            fh = r["foothold"]
            _f = "-" if fh is None else f"{fh.get('prev')}->{fh.get('next')}"
            print(f"[world] canvas=({cx:.0f},{cy:.0f}) world=({wx:.0f},{wy:.0f}) "
                  f"snap=({swx:.0f},{swy:.0f}) "
                  f"dy={0 if r['dy_snap'] is None else round(r['dy_snap'])} "
                  f"fh={_f} n={self._world_n} pad={self._world_pad}")

    def _world_calibrate_platforms(self) -> None:
        """W4: 用官方 foothold 校准 route 平台 y（一次性，只改内存里的 route_map）。"""
        if (not getattr(self, "_world_calibrate", True)
                or getattr(self, "_world_cal_done", False)):
            return
        try:
            omap = self._world_omap
            rm = self.route_map
            if omap is None or rm is None or not omap.calibratable:
                return
            self._world_cal_done = True
            offs = []
            for p in list(getattr(rm, "platforms", []) or []):
                try:
                    px = (float(p.x0) + float(p.x1)) / 2.0
                    py = float(p.y)
                except Exception:                      # noqa: BLE001
                    continue
                w = omap.canvas_to_world(px, py)
                if w is None:
                    continue
                surf, fh = omap.nearest_surface(w[0], w[1])
                if surf is None or fh is None:
                    continue
                if abs(surf - w[1]) > 60.0:            # 明显不是这条平台 -> 跳过
                    continue
                back = omap.world_to_canvas(w[0], surf)
                if back is None:
                    continue
                offs.append(float(back[1]) - py)       # 官方 - 我们
            if not offs:
                print("[world] 平台 y 校准: 无可配对台沿，跳过")
                return
            offs.sort()
            med = offs[len(offs) // 2]
            if abs(med) > float(self._world_cal_max):
                print(f"[world] 平台 y 校准: 中位偏移 {med:+.1f}px 超过阈值 "
                      f"{self._world_cal_max:.0f}px -> 不校准（请检查 minimap_rect/底图）")
                return
            for p in list(getattr(rm, "platforms", []) or []):
                try:
                    p.y = float(p.y) + med
                except Exception:                      # noqa: BLE001
                    pass
            self._world_cal_dy = float(med)
            _pairs = ", ".join(f"{v:+.1f}" for v in offs[:8])
            print(f"[world] 平台 y 校准已应用: 全局 {med:+.2f}px (配对 {len(offs)} 条: {_pairs}"
                  f"{'...' if len(offs) > 8 else ''})")
        except Exception as e:                         # noqa: BLE001
            print(f"[world] 平台 y 校准失败（跳过）: {type(e).__name__}: {e}")

    # ------------------------------------------------------------ G3-3 官方图执行器
    def _install_graph_planner(self) -> None:
        """把 Navigator._route 换成"官方图 A* + 旧执行器"的桥接版本。"""
        if self.nav is None or self.route_map is None:
            return
        from world.mapdata import resolve_data_dir
        from world.graphcheck import _load
        from world.bridge import GraphRoutePlanner
        from route.pathfind import find_route
        from route.model import RouteError
        root = resolve_data_dir(getattr(self, "_world_dir", "") or "data/world")
        mid = str(getattr(self, "_world_map_id", "") or "")
        if not mid:
            return
        gpath = os.path.join(root, "graph", f"{mid}.graph.json")
        epath = os.path.join(root, "graph", f"{mid}.edges.json")
        if not (os.path.exists(gpath) and os.path.exists(epath)):
            print(f"[nav] 缺图/边文件，保持旧规划: {gpath}")
            return
        graph, edges = _load(gpath), _load(epath)

        # 单源模式：**不再回落到旧 find_route**（旧手绘图的连接/容差与新图不一致，
        # 两套同时跑只会互相打架）。图算不出路就明确报无路，让上层换目标。
        pl = GraphRoutePlanner(graph, edges, self.route_map, fallback=None)
        self.nav._route = pl._route
        self._graph_planner = pl
        print(f"[nav] 规划改用官方图 A*: 可映射平台 {len(pl.g2r)} 个"
              f"（路线平台 {len(self.route_map.platforms)} 个）；失败自动回落旧规划")

    def _load_newmap_route(self, rt: dict) -> bool:
        """尝试加载新路线并装配 Navigator；成功返回 True（调用方跳过旧路线分支）"""
        src = str(rt.get("source", "auto") or "auto").lower()
        if src == "legacy":
            return False
        mid = str(getattr(self, "_world_map_id", "") or "").strip()
        if not mid:
            if src == "newmap":
                print("[route] 已指定 source=newmap 但 world.map_id 为空 —— 未装配导航")
            return False
        from newmap.route import NewRoute
        base = NewRoute.dir_path()
        prof = str(rt.get("newmap_profile", "") or "").strip()
        name = str(rt.get("newmap_file", "") or "").strip()
        # 方案优先级：newmap_profile -> newmap_file(可能是方案文件名) -> 默认方案 <map_id>
        if prof:
            name = NewRoute.profile_filename(mid, prof)
        elif not name:
            name = NewRoute.profile_filename(mid, NewRoute.DEFAULT_PROFILE)
        path = os.path.join(base, f"{name}.json")
        if not os.path.exists(path):
            # 回退：默认方案 <map_id>.json（若存在）
            fb = NewRoute.profile_filename(mid, NewRoute.DEFAULT_PROFILE)
            fb_path = os.path.join(base, f"{fb}.json")
            if name != fb and os.path.exists(fb_path):
                print(f"[route] 方案 {name}.json 不存在 —— 回退到默认方案 {fb}.json")
                name, path = fb, fb_path
            else:
                if src == "newmap":
                    print(f"[route] 未找到新路线文件：{path} —— 未装配导航"
                          f"（可在地图与路线页保存后再启动；或把 route.source 改为 auto/legacy）")
                return False
        print(f"[route] 新路线方案: map={mid} profile={prof or NewRoute.DEFAULT_PROFILE} "
              f"file={name}.json")

        from newmap.mapdata import MapData
        from newmap.topology import Topology
        from newmap.adapter import to_route_map

        md = MapData(mid, getattr(self, "_world_dir", None) or "data/world")
        topo = Topology(md)
        nr = NewRoute.load(topo, name)
        nr.profile = prof or NewRoute.DEFAULT_PROFILE
        rm = to_route_map(nr,
                          snap=int(rt.get("snap_dist", 10) or 10),
                          walk_tol=int(rt.get("walk_tol", 14) or 14),
                          auto_reverse=bool(rt.get("auto_reverse", False)),
                          name=name,
                          log=print)
        if not rm.platforms:
            print(f"[route] 新路线 {path} 里没有任何有效平台 —— 未装配导航")
            return False

        # 坐标空间与小地图裁剪：沿用单源模式（官方 canvas 1:1）
        rm.minimap_rect = (6, 72, int(md.canvas_w), int(md.canvas_h))
        self.route_map = rm
        self.route_base = None
        self._base_yellow = None
        self._single_src = True          # 路线坐标走官方 canvas 换算（不依赖手绘底图）
        self._dot_ys = None
        self._dot_plat = None
        if self.ppoint is not None:
            self.ppoint.coord = tuple(rm.coord_size)
            self.ppoint.set_roi_size(int(md.canvas_w), int(md.canvas_h))
            if self.use_route_minimap_rect:
                self.ppoint.set_roi_rect(rm.minimap_rect, pad=6)
                self._mm_pad = 6
                _rr = self.ppoint.map_rect_info()
                print(f"[roi] 逐图小地图裁剪 rect=({_rr[0]},{_rr[1]},{_rr[2]},{_rr[3]}) "
                      f"pad={_rr[4]} (新路线: 官方 canvas {md.canvas_w}x{md.canvas_h})")
        if self.mapgate is not None:
            print("[map] 新路线: 门禁改用官方台沿命中, 停用模板门禁")
            self.mapgate = None

        # 路线体检 + 闭环提示
        try:
            from route.audit import audit_route, format_findings
            _fnd = audit_route(rm)
            if _fnd:
                print("[route-audit] " + format_findings(name, _fnd, limit=6))
            else:
                print("[route-audit] 路线体检通过, 无异常")
        except Exception as _e:                        # noqa: BLE001
            print(f"[route-audit] 体检失败(不阻塞导航): {_e!r}")
        try:
            ok, nodes = nr.closed_loop()
            print(f"[route] 新路线闭环={'是' if ok else '否'} 巡逻点 {route_len(nodes)} 个")
        except Exception:                              # noqa: BLE001
            pass

        self.apply_route_combat_params(rt, rm)

        # 装配 Navigator（新路线：**不**安装图规划/图巡逻顺序，尊重手绘）
        if rm.stations or rm.platforms:
            from nav.executor import Navigator
            self.nav = Navigator(rm, rt, self.prim,
                                 dot_src=self._fresh_route_dot,
                                 can_move=self._nav_can_move)
            self.nav.on_direction = self._set_facing
            _zones = (rm.params or {}).get("no_up_zones") or []
            print(f"[route] 禁↑区: {len(_zones)} 个"
                  + ("（隐藏传送门防误触已启用）" if _zones else "（未设置）"))
            print(f"[route] 路线加载(新/newmap): {name}  {rm.counts_text()}"
                  f"  底图=不使用(官方canvas {md.canvas_w}x{md.canvas_h})")
            print(f"[nav] 新路线导航就绪: burst={rt.get('burst_ms', 100)}ms "
                  f"air={rt.get('air_ms', 260)}ms tol={rt.get('tol_px', 10)}px "
                  f"(手绘连接 {len(rm.links)} 条 / 绳索 {len(rm.ladders)} 条 / "
                  f"站桩 {len(rm.stations)} 个)")
            return True
        print("[route] 新路线没有可导航元素（平台/站桩）—— 未装配导航")
        return False

    def _apply_graph_patrol_order(self) -> None:
        """用官方图闭环顺序重排旧 Navigator 的巡逻点（只换顺序，不换执行）。"""
        if self.route_map is None or self.nav is None:
            return
        from world.mapdata import resolve_data_dir
        from world.graphcheck import _load  # 复用读文件的工具
        root = resolve_data_dir(getattr(self, "_world_dir", "") or "data/world")
        mid = str(getattr(self, "_world_map_id", "") or "")
        if not mid:
            return
        gpath = os.path.join(root, "graph", f"{mid}.graph.json")
        epath = os.path.join(root, "graph", f"{mid}.edges.json")
        if not (os.path.exists(gpath) and os.path.exists(epath)):
            return
        graph, edges = _load(gpath), _load(epath)
        from world.navcore import prepare_canvas
        prepare_canvas(graph, 250.0, 99.0)
        # ★ G10: 优先用"路线平台级闭环"（覆盖全部路线平台，避免只映射上 4 个平台导致原地打转）
        try:
            from world.patrol_route import build_route_patrol
            rp = build_route_patrol(graph, edges, self.route_map)
            route_order = [int(x) for x in (rp.get("pids") or [])]
            if len(route_order) >= 3:
                from route.patrol import platform_patrol_points
                pts = platform_patrol_points(self.route_map, mode="id")
                groups = {}
                for pt in pts:
                    groups.setdefault(pt.platform, []).append(pt)
                new_goals = [pt for pid in route_order for pt in groups.get(pid, [])]
                for pid, lst in groups.items():
                    if pid not in route_order:
                        new_goals.extend(lst)
                if new_goals:
                    self.nav._goals = new_goals
                    self._graph_order_log = route_order
                    print(f"[nav] 巡逻顺序来自官方图(路线平台级闭环 closed={rp.get('closed')} "
                          f"代价={rp.get('total')}): {route_order} → {len(new_goals)} 个巡逻点")
                    return
        except Exception as _e:                        # noqa: BLE001
            print(f"[nav] 路线级巡逻生成失败(回退图平台级): {type(_e).__name__}: {_e}")

        from world.patrol import build_patrol
        pr = build_patrol(graph, edges, count=8)
        gpids = [int(x) for x in (pr.get("pids") or [])]
        if not gpids:
            return
        # 图平台 -> 路线平台（按 y 与 x 重叠匹配）
        g_by_id = {int(p["id"]): p for p in graph["platforms"]}
        route_order = []
        for gpid in gpids:
            gp = g_by_id.get(gpid)
            if gp is None:
                continue
            best = None
            for rp in self.route_map.platforms:
                dy = abs(float(gp["cy"]) - float(rp.y))
                ov = (min(float(gp["cx_max"]), float(rp.x1))
                      - max(float(gp["cx_min"]), float(rp.x0)))
                if dy <= 6.0 and ov > 0:
                    if best is None or (dy, -ov) < best[0]:
                        best = ((dy, -ov), rp.id)
            if best is not None and best[1] not in route_order:
                route_order.append(best[1])
        if len(route_order) < 3:
            print(f"[nav] 图巡航顺序可映射平台过少({len(route_order)})，保持原序")
            return
        from route.patrol import platform_patrol_points
        pts = platform_patrol_points(self.route_map, mode="id")
        groups = {}
        for pt in pts:
            groups.setdefault(pt.platform, []).append(pt)
        new_goals = [pt for pid in route_order for pt in groups.get(pid, [])]
        for pid, lst in groups.items():                    # 没被图选中的平台放末尾
            if pid not in route_order:
                new_goals.extend(lst)
        if new_goals:
            self.nav._goals = new_goals
            self._graph_order_log = route_order
            print(f"[nav] 巡逻顺序来自官方图闭环(闭环={pr.get('closed')} "
                  f"代价={pr.get('total')}): 路线平台 {route_order} → {len(new_goals)} 个巡逻点")

    def _onav_init(self) -> bool:
        if getattr(self, "_onav", None) is not None:
            return True
        if not getattr(self, "_onav_on", False):
            return False
        try:
            import json as _json
            from world.official_nav import OfficialNav
            from world.navcore import nearest_platform, prepare_canvas
            from world.mapdata import resolve_data_dir
            root = resolve_data_dir(getattr(self, "_world_dir", "") or "data/world")
            gpath = os.path.join(root, "graph", f"{self._world_map_id}.graph.json")
            epath = os.path.join(root, "graph", f"{self._world_map_id}.edges.json")
            if not (os.path.exists(gpath) and os.path.exists(epath)):
                print(f"[onav] 缺图/边文件，保持旧导航: {gpath}")
                self._onav_on = False
                return False
            with open(gpath, encoding="utf-8") as f:
                graph = _json.load(f)
            with open(epath, encoding="utf-8") as f:
                edges = _json.load(f)
            prepare_canvas(graph, 250.0, 99.0)
            prim = getattr(self, "prim", None) or getattr(self, "_prim", None)
            if prim is None:
                print("[onav] 没有 Primitives，保持旧导航")
                self._onav_on = False
                return False
            self._onav = OfficialNav(graph, edges, prim, log=print)
            # 目标优先用 world.patrol 自动生成的闭环巡航序列（04 第 5.3 节）
            seen = []
            try:
                from world.patrol import build_patrol
                _pr = build_patrol(graph, edges, count=8)
                seen = [int(x) for x in (_pr.get("pids") or [])]
                if seen:
                    print(f"[onav] 巡航点来自图(闭环={_pr.get('closed')} "
                          f"总代价={_pr.get('total')}): {seen}")
            except Exception as _e:                        # noqa: BLE001
                print(f"[onav] 巡航生成失败({type(_e).__name__})，回退路线平台: {_e}")
            if not seen:
                for p in (self.route_map.platforms if self.route_map is not None else []):
                    mid = (float(p.x0) + float(p.x1)) / 2.0
                    r = nearest_platform(graph, mid, float(p.y))
                    if r and r[0] not in seen:
                        seen.append(r[0])
                self._onav_targets_route = True
            self._onav_targets = seen
            print(f"[onav] 官方图执行器已就绪: 平台 {len(graph['platforms'])} "
                  f"边 {sum(len(v) for v in (edges.get('action_edges') or {}).values())} "
                  f"目标 {len(seen)} 个")
            return True
        except Exception as e:                              # noqa: BLE001
            print(f"[onav] 初始化失败（保持旧导航）: {type(e).__name__}: {e}")
            self._onav_on = False
            return False

    def _onav_pos(self):
        """当前 canvas 位置（优先世界解算，其次路线坐标按缩放换算）。"""
        wc = (self.st or {}).get("wc")
        if wc is not None:
            return float(wc[0]), float(wc[1])
        d = self._dot_route
        if d is None:
            return None
        try:
            return float(d[0]), float(d[1])
        except Exception:                                   # noqa: BLE001
            return None

    def _onav_tick(self, now: float):
        if not self._onav_init():
            return None
        pos = self._onav_pos()
        if pos is None:
            return None
        from world.navcore import nearest_platform
        nav = self._onav
        pid = None
        r = nearest_platform(nav.graph, pos[0], pos[1])
        if r and r[1] <= 25.0:
            pid = r[0]
        if not self._onav_targets:
            return None
        if nav.state in ("IDLE", "DONE", "NOPATH") or now - getattr(self, "_onav_wait_t", 0) > 90.0:
            self._onav_ti = (self._onav_ti + 1) % len(self._onav_targets)
            nav.set_goal_pid(self._onav_targets[self._onav_ti])
            self._onav_wait_t = now
        try:
            allow = bool(self._nav_can_move(now))
        except Exception:                                   # noqa: BLE001
            allow = True
        if not allow:
            nav._stop_walk()
        st = nav.tick(now, pos[0], pos[1], pid, allow_move=allow)
        # 让监控/pipe_check 看到官方执行器在动（映射到既有状态词）
        _word = "IDLE"
        if st.startswith("DONE"):
            _word = "ARRIVE"
        elif st.startswith("ACT"):
            _word = "ACT"
        elif st.startswith("WALK"):
            _word = "WALK"
        elif st.startswith("NOPATH"):
            _word = "NOPATH"
        elif st.startswith("REPLAN"):
            _word = "REPLAN"
        self.st["nav"] = _word
        self.st["nav_step"] = st
        self.st["nav_state"] = _word
        self._onav_word = _word          # 状态行读这个（st 每 tick 重建）
        if now - self._onav_logged >= 5.0:
            self._onav_logged = now
            print(f"[onav] {st}  pos=({pos[0]:.1f},{pos[1]:.1f}) pid={pid} "
                  f"到达={nav.stats['arrived']} 重规划={nav.stats['replan']} 失败={nav.stats['fail']}")
        if str(st).startswith("NOPATH"):
            self._onav_wait_t = now
            return False
        return True

    def _route_plat_nearest(self, rx: float, ry: float, y_tol: float = 8.0):
        """纯几何：在路线平台里按 (x 覆盖优先, |Δy| 最小) 取一个平台。"""
        try:
            best = None
            for p in (self.route_map.platforms if self.route_map is not None else []):
                dx = 0.0
                if rx < float(p.x0):
                    dx = float(p.x0) - rx
                elif rx > float(p.x1):
                    dx = rx - float(p.x1)
                dy = abs(float(ry) - float(p.y))
                if dy > y_tol:
                    continue
                score = (dx, dy)
                if best is None or score < best[0]:
                    best = (score, p)
            if best is not None:
                return best[1]
            # 兜底2：放宽到 14px；再不行就取 |dy| 最小的平台（角色站在我们没画的台沿上也必须有归属）
            for p in self.route_map.platforms:
                dy = abs(float(ry) - float(p.y))
                if dy <= 14.0:
                    dx = 0.0 if float(p.x0) <= rx <= float(p.x1) else min(
                        abs(rx - float(p.x0)), abs(rx - float(p.x1)))
                    score = (dx, dy)
                    if best is None or score < best[0]:
                        best = (score, p)
            if best is not None:
                return best[1]
            for p in self.route_map.platforms:
                dy = abs(float(ry) - float(p.y))
                if best is None or dy < best[0][1]:
                    best = ((0.0, dy), p)
            return best[1] if best else None
        except Exception:                              # noqa: BLE001
            return None

    def _world_route_of(self, cx: float, cy: float):
        """官方 canvas 坐标 -> 路线坐标（两者同尺度：coord_size 248x100 vs canvas 250x99）。"""
        try:
            cs = getattr(self.route_map, "coord_size", None) or [248, 100]
            g = self._world_omap
            cw = float(g.canvas_w or 250.0)
            ch = float(g.canvas_h or 99.0)
            return (float(cx) * float(cs[0]) / cw, float(cy) * float(cs[1]) / ch)
        except Exception:                              # noqa: BLE001
            return (float(cx), float(cy))

    def _world_route_from_crop(self, px: float, py: float):
        """小地图裁剪像素 -> canvas -> 路线坐标。"""
        try:
            self._world_geom()
            padx, pady = self._world_pad or (0, 0)
            sx, sy = self._world_scale or (1.0, 1.0)
            cx = (float(px) - float(padx)) * float(sx)
            cy = (float(py) - float(pady)) * float(sy)
            return self._world_route_of(cx, cy)
        except Exception:                              # noqa: BLE001
            return (float(px), float(py))

    def _world_gate_ok(self) -> bool:
        """W3: 世界坐标是否落在官方台沿上（离线门禁的第二证据，不依赖 route 底图对齐）。"""
        if not getattr(self, "_world_on", False) or not getattr(self, "_world_gate", True):
            return False
        try:
            ws = self.st.get("wsnap")
            wy = self.st.get("wy")
            fh = self.st.get("wfh")
            if ws is None or wy is None or fh is None:
                return False
            return abs(float(ws[1]) - float(wy)) <= float(self._world_gate_tol)
        except Exception:                              # noqa: BLE001
            return False

    def _world_update(self, rx, ry) -> None:
        """路线坐标 -> 世界坐标（只写状态/日志，不参与判定）。"""
        if not getattr(self, "_world_on", False):
            return
        if not self._world_init():
            return
        loc = self._world_loc
        if loc is None:
            return
        r = loc.update(rx, ry)
        if not r:
            return
        st = self.st
        st["wx"], st["wy"] = r["world"]
        st["wsnap"] = r["snapped"]
        st["wfh"] = r["foothold"]
        self._world_n += 1
        now = None
        try:
            import time as _t
            now = _t.monotonic()
        except Exception:                             # noqa: BLE001
            pass
        if now is not None and (now - self._world_log_t) >= max(1.0, self._world_log_s):
            self._world_log_t = now
            cx, cy = r["canvas"]
            wx, wy = r["world"]
            sx, sy = r["snapped"]
            fh = r["foothold"]
            _fhs = ("-" if fh is None
                    else f"{fh.get('prev')}->{fh.get('next')}")
            print(f"[world] canvas=({cx:.0f},{cy:.0f}) world=({wx:.0f},{wy:.0f}) "
                  f"snap=({sx:.0f},{sy:.0f}) dy={0 if r['dy_snap'] is None else round(r['dy_snap'])} "
                  f"fh={_fhs} n={self._world_n}")

    def _world_attr_build(self) -> None:
        """W6: 构建"官方台沿 -> 路线平台"归属表（一次）。"""
        if getattr(self, "_world_attr_n", None) is not None:
            return
        try:
            n = self._world_omap.build_attribution(self.route_map,
                                                   tol_px=self._world_attr_tol)
            self._world_attr_n = int(n)
            print(f"[world] 台沿归属已构建: {n}/{len(self._world_omap.footholds)} 条台沿"
                  f" -> 路线平台（tol={self._world_attr_tol:.1f}px, "
                  f"strict={self._world_attr_strict}）")
        except Exception as e:                              # noqa: BLE001
            self._world_attr_n = 0
            print(f"[world] 台沿归属构建失败（回退经验容差）: {type(e).__name__}: {e}")

    def _world_attr_near(self, rx, ry, slack_px: float = 8.0):
        """W6b: 在 x±slack 内找**已归属**的台沿，取 canvas y 最接近该点者 -> pid。"""
        omap = self._world_omap
        if omap is None:
            return None
        try:
            sx, sy = self._world_scale
            cx, cy = float(rx) * sx, float(ry) * sy
            best = None
            for f in omap.footholds:
                pid = f.get("_pid")
                if pid is None:
                    continue
                c1 = omap.world_to_canvas(float(f["x1"]), float(f["y1"]))
                c2 = omap.world_to_canvas(float(f["x2"]), float(f["y2"]))
                if c1 is None or c2 is None:
                    continue
                fx0, fx1 = (c1[0], c2[0]) if c1[0] <= c2[0] else (c2[0], c1[0])
                if cx < fx0 - slack_px or cx > fx1 + slack_px:
                    continue
                fy = (c1[1] + c2[1]) / 2.0
                d = abs(fy - cy)
                if d > self._world_attr_tol * 2:
                    continue
                if best is None or d < best[0]:
                    best = (d, pid)
            if best is not None:
                self._world_attr_near_n = int(getattr(self, "_world_attr_near_n", 0)) + 1
                return int(best[1])
            return None
        except Exception:                                   # noqa: BLE001
            return None

    def _world_plat_of(self, rx, ry):
        """W6: 用官方台沿判定平台归属 -> 路线平台对象 | None。"""
        if not (getattr(self, "_world_on", False) and getattr(self, "_world_attr", True)):
            return None
        if not self._world_init() or not self._world_geom():
            return None
        if not getattr(self, "_world_attr_n", 0):
            return None
        # N4: 空中/爬梯段不重判（沿用上次平台）
        _nav = getattr(self, "nav", None)
        if _nav is not None and (getattr(_nav, "mid_air", False)
                                 or getattr(_nav, "airborne", False)):
            return getattr(self, "_dot_plat", None)
        try:
            sx, sy = self._world_scale
            omap = self._world_omap
            w = omap.canvas_to_world(float(rx) * sx, float(ry) * sy)
            if w is None:
                return None
            surf, fh = omap.nearest_surface(w[0], w[1])
            if fh is None or surf is None:
                self._world_attr_miss += 1
                return None
            pid = fh.get("_pid")
            if pid is None:
                # W6b: 就近借"已归属"台沿（同一几何来源，避免与经验容差交替）
                pid = self._world_attr_near(rx, ry)
                if pid is None:
                    self._world_attr_miss += 1
                    return None
            p = self.route_map.platform(int(pid)) if self.route_map is not None else None
            if p is None:
                self._world_attr_miss += 1
                return None
            self._world_attr_hit += 1
            return p
        except Exception:                                   # noqa: BLE001
            return None

    def _dot_plat_of(self, rx, ry):
        """黄点 -> 平台归属（Step 7: 几何规则已搬到 farm/dot_track.assign_platform）。

        这里只维护 `_dot_plat`/`_dot_tier` 状态并转交计算；阈值与顺序完全未改。
        """
        # ★ W6: 先按官方台沿判定（经验容差只作兜底）
        if (rx is not None and ry is not None
                and getattr(self, "_world_on", False) and getattr(self, "_world_attr", True)):
            _p = self._world_plat_of(rx, ry)
            if _p is not None:
                self._dot_tier = "world"
                self._dot_plat = _p
                return _p
            if getattr(self, "_world_attr_strict", False):
                return None
        from farm.dot_track import assign_platform
        _nav = getattr(self, "nav", None)
        plat, tier = assign_platform(
            self.route_map, rx, ry,
            prev_plat=getattr(self, "_dot_plat", None),
            prev_tier=getattr(self, "_dot_tier", None),
            mid_air=bool(_nav is not None and getattr(_nav, "mid_air", False)),
            airborne=bool(_nav is not None and getattr(_nav, "airborne", False)),
        )
        if tier is not None:
            self._dot_tier = tier
        if plat is not None:
            self._dot_plat = plat
        return plat



    def _note_dot_motion(self, now):
        from farm.dot_track import note_dot_motion as _impl
        return _impl(self, now)

    def _schedule(self, now: float, first: bool) -> None:
        r = self.rng
        self._deadlines["atk"] = now + (r.uniform(0.8, 1.6) if first else r.uniform(*self.resume_delay))
        self._deadlines["jump"] = now + r.uniform(*self.jump_every)
        if self.walk_every:
            self._deadlines["walk"] = now + r.uniform(*self.walk_every)
        self._deadlines["break"] = now + r.uniform(*self.break_every)

    def _try_potion(self, kind: str, value, threshold: float, now: float):
        """-> None=无需喝药/门禁暂停/闩住未解 / True=已按成功 / False=ACK失败"""
        if value is None:
            return None
        if self._pot_lock is not None:
            with self._pot_lock:
                return self._try_potion_locked(kind, value, threshold, now)
        return self._try_potion_locked(kind, value, threshold, now)

    def _try_potion_locked(self, kind: str, value, threshold: float, now: float):
        if value is None:
            return None
        # ① warmup: 前 N 次有效读数不喝 (首帧未渲染会读成 0% -> 一进游戏就空喝)
        n_read = self._pot_reads.get(kind, 0) + 1
        self._pot_reads[kind] = n_read
        if self.pot_warmup > 0 and n_read <= self.pot_warmup:
            return None
        # ② rearm: 回到安全线以上 -> 解闩, 本轮算完成
        _rearm = self._pot_rearm.get(kind) or (threshold + 0.05)
        if value >= min(1.0, _rearm) and self._pot_latched.get(kind):
            self._pot_latched[kind] = False
        # ③ latch: 刚喝过, 等它生效; 只有超过 retry 时间还没回升才强制再喝一瓶
        if self._pot_latched.get(kind):
            if now - self._pot_at.get(kind, 0.0) < self.pot_retry.get(kind, 2.0):
                return None
            self._pot_latched[kind] = False
            print(f"[pot] {kind.upper()} 喝过 {self.pot_retry.get(kind, 2.0):.1f}s 仍低于 "
                  f"{threshold:.2f} (当前 {value:.3f}) -> 允许再喝一瓶")
        if not 0.0 <= value < threshold or now < self._pot_cd[kind]:
            return None
        if self.holds.is_paused() or not (self.st or {}).get("gate"):
            return None      # 门禁/暂停来源活跃: 不乱按键 (也不计 ACK 失败)
        key = f"{kind}_pot"
        ok = self.inj.tap(key, self.rng.uniform(70, 110))
        if ok:
            self._pot_cd[kind] = now + self.pot_cd
            self._pot_latched[kind] = True       # 上闩: 等回升/等 retry 才允许再喝
            self._pot_at[kind] = now
            self.stats[f"{kind}_pot"] += 1
            print(f"[pot] {kind.upper()} {value:.3f} < {threshold} -> {key}")
            # 连按却没回升 -> 多半是键位/药水不对 (实测: 按了 71 次 HP 从 0.53 掉到 0.08,
            # 角色被怪连续打退 -> 走不到起跳点/跳不上去, 看起来"呆傻"). 每 5 次提示一遍。
            _last = self._pot_last.get(kind)
            if _last is not None and value <= _last + 1e-6:
                self._pot_flat[kind] = self._pot_flat.get(kind, 0) + 1
            else:
                self._pot_flat[kind] = 0
            self._pot_last[kind] = value
            if self._pot_flat.get(kind, 0) and self._pot_flat[kind] % 5 == 0:
                print(f"[pot] {kind.upper()} 连按 {self._pot_flat[kind]} 次都没见回升 "
                      f"(还在 {value:.3f}) — 检查 keybinds.yaml 的 {key} / 背包里有没有药")
                # 无效按药先停 15s: 实测 84 次按药把主循环拖到 0.6-0.77s/圈,
                # 血照掉 (键位/背包问题), 行走/起跳的重试全被拖慢 -> 看起来"更呆"
                self._pot_cd[kind] = now + 15.0
        return ok

    def _ack_fail_step(self) -> int:
        """ACK 失败计数: injector 刚做过序号自救就清零, 不把错位升级成停机。

        ★ 实测 (2026-12-10): 盒子复位后 index 从 0 重数, 我们期望 381 ->
          Response mismatch x5 -> 停机 -> 注入全停 -> 角色原地站着被怪打死。
        """
        inj = getattr(self, "inj", None)
        ser = int(getattr(inj, "resync_serial", 0) or 0)
        if ser != int(getattr(self, "_ack_resync_seen", 0) or 0):
            self._ack_resync_seen = ser
            if int(getattr(self, "_ack_fail", 0) or 0) > 0:
                print("[farm] KMBox 序号已自救 -> ACK 失败计数清零 (不停机)")
            return 0
        return int(getattr(self, "_ack_fail", 0) or 0) + 1

    def _holds_block_potion(self) -> bool:
        """门禁来源里只有"路线/采集(gate)"时, 保命按键(喝药)仍然允许。

        用户暂停 / 掉线 / 安全守卫这类才是真该禁按键的来源。
        """
        try:
            for h in self.holds.active():
                if h not in ("gate",):
                    return True
        except Exception:                          # noqa: BLE001
            return True
        return False

    def _potion_while_paused(self, now: float) -> None:
        """★ 门禁/暂停期间只做一件事: 血低就喝药 (不吃药就不打怪、不移动)。

        实测 2026-12-10 死亡: OFF_ROUTE 门禁 -> 主循环 `continue` 跳过喝药 ->
        HP 0.85 -> 0, 角色站桩被打死。保命动作必须绕过门禁。
        """
        if not self._feat.get("potion", True) or self._holds_block_potion():
            return
        hp = (self.st or {}).get("hp")
        if hp is None:
            return
        thr = max(float(self.hp_t), float(getattr(self, "hp_low", 0.0) or 0.0))
        if hp >= thr:
            return
        if now < float(getattr(self, "_emerg_cd", 0.0) or 0.0):
            return
        try:
            ok = self.inj.tap("hp_pot", 90)
        except Exception as e:                     # noqa: BLE001
            print(f"[pot] 门禁保命喝药失败: {e!r}")
            return
        self._emerg_cd = now + 0.8
        if ok:
            self.stats["hp_pot"] = int(self.stats.get("hp_pot", 0) or 0) + 1
            self._pot_at["hp"] = now
            print(f"[pot] HP {hp:.3f} < {thr:.2f} (门禁中保命) -> hp_pot")

    def _survive_tick(self, now: float) -> bool:
        """★ 低血保命: 停输出 + 强制喝药 + 让导航把人带走 (不死磕)。

        HP < safety.crit_hp 时把保命窗口拉长 (不给攻击线程抢后摇的机会)。
        返回 True = 本拍处于保命状态。
        """
        hp = (self.st or {}).get("hp")
        low = float(getattr(self, "hp_low", 0.32) or 0.0)
        crit = float(getattr(self, "hp_crit", 0.18) or 0.0)
        if low <= 0.0 or hp is None or hp >= low:
            self._survive_hold_until = 0.0
            return False
        self._survive_hold_until = now + (1.0 if hp < crit else 0.5)
        self._stand_until = 0.0        # 停步打让路: 让导航继续走(撤离)
        # 保命不看冷却/节流: 直接解锁药, 交给正常喝药分支去按
        self._pot_cd["hp"] = 0.0
        self._pot_latched["hp"] = False
        if now - float(getattr(self, "_surv_log_t", 0.0) or 0.0) > 2.0:
            self._surv_log_t = now
            _lvl = "危" if hp < crit else "低"
            print(f"[survive] HP {hp:.3f} {_lvl} (< {low:.2f}) -> 停输出+强喝药, "
                  f"保命窗口 {self._survive_hold_until - now:.1f}s")
        return True

    def _ack_heal(self, where: str = "") -> bool:
        """连续 ACK 失败 -> **不停机**, 就地自救 (用户要求"一直挂机")。

        实测 2026-12-10: 停机 = 死因。程序一停就不再发键, 角色站在怪堆里被打死。
        所以这里: 硬释放(避免卡键) -> injector.resync(序号归零) -> 3s 冷却 -> 计数清零。
        冷却期内失败不再叠加, 主循环继续走路线/打怪, 盒子恢复后自动接上。
        """
        inj = getattr(self, "inj", None)
        now = time.monotonic()
        if now < float(getattr(self, "_ack_heal_until", 0.0) or 0.0):
            return False                           # 冷却中: 等盒子恢复
        self.stats["ack_heal"] = int(self.stats.get("ack_heal", 0) or 0) + 1
        print(f"[farm] 连续 {self._ack_fail} 次 ACK 失败({where}) -> 自救: "
              f"释放+resync, 不停机 (第 {self.stats['ack_heal']} 次)")
        if inj is not None:
            try:
                inj.hard_release_all()
            except Exception as e:                 # noqa: BLE001
                print(f"[farm] 自救: 硬释放失败 {e!r}")
            try:
                inj.resync(f"ack-fail x{self._ack_fail}")
            except Exception as e:                 # noqa: BLE001
                print(f"[farm] 自救: resync 失败 {e!r}")
        self._ack_fail = 0
        try:
            self._ack_resync_seen = int(getattr(inj, "resync_serial", 0) or 0)
        except Exception:                          # noqa: BLE001
            pass
        self._ack_heal_until = now + 3.0
        return True

    def _stop_safety(self, why: str = "") -> None:
        """★ 停机止损: 程序一停就不再发键, 角色会站在原地被打死 (2026-12-10 实测)。

        停之前只做两件事: ①硬释放所有键/鼠标键 ②攻击框里还有怪就补一瓶 HP 药。
        **不回城** —— 用户要求一直挂机, 停机不等于要撤离这张图。
        """
        inj = getattr(self, "inj", None)
        if inj is None:
            return
        try:
            out = inj.hard_release_all()
            print(f"[safety] 停机止损({why}): 硬释放 {out}")
        except Exception as e:                     # noqa: BLE001
            print(f"[safety] 停机止损({why}): 硬释放失败 {e!r}")
        try:
            mobs, _all = self.combat.mobs_snapshot()
        except Exception:                          # noqa: BLE001
            mobs = ()
        _s = ((getattr(self, "cfg", {}) or {}).get("safety") or {})
        try:
            if mobs and bool(_s.get("potion_on_stop", True)):
                inj.tap("hp_pot", 90)
                print(f"[safety] 停机止损({why}): 框内还有 {len(mobs)} 只怪 -> 补一瓶 HP 药")
        except Exception as e:                     # noqa: BLE001
            print(f"[safety] 停机止损({why}): 应急按键失败 {e!r}")

    def _collect_combat_signals(self, now: float) -> dict:
        """P1: 从既有模块收集只读信号，供 CombatFSM 派生 BotState。"""
        sig = {
            "running": True, "paused": False, "unstuck": False,
            "loot": False, "attack_only": False,
            "target_fresh": False, "in_attack_box": False,
            "approach": False, "target_status": "", "nav_phase": "",
        }
        holds = getattr(self, "holds", None)
        if holds is not None:
            try:
                sig["paused"] = bool(holds.is_paused())
            except Exception:  # noqa: BLE001
                pass
        nav = getattr(self, "nav", None)
        if nav is not None:
            sig["nav_phase"] = (f"{getattr(nav, 'state', '?')}/"
                                f"{getattr(nav, 'phase', None) or '-'}")
            sig["unstuck"] = bool(getattr(nav, "_unstuck", False))
        combat = getattr(self, "combat", None)
        if combat is not None:
            try:
                ts = combat.target_snapshot()
            except Exception:  # noqa: BLE001
                ts = {}
            sig["target_status"] = str(ts.get("status") or "")
            _ts = sig["target_status"]
            _prev_ts = getattr(self, "_fsm_prev_target_status", "")
            if _ts in ("killed", "lost") and _prev_ts not in ("killed", "lost"):
                self._loot_until = now + 1.0
            self._fsm_prev_target_status = _ts
            fresh = bool(ts.get("actionable"))
            target = ts.get("target")
            in_box = False
            if fresh and target is not None:
                frame = getattr(self, "_frame", None)
                try:
                    facing = self._get_facing() if frame is not None else "right"
                    in_box = bool(combat.in_attack_box(target, frame, facing))
                except Exception:  # noqa: BLE001
                    try:
                        in_box = bool(combat._center_in_range(target, frame))
                    except Exception:  # noqa: BLE001
                        in_box = False
            sig["target_fresh"] = fresh
            sig["in_attack_box"] = in_box
            route_first = bool(getattr(combat, "route_first_attack", True))
            sig["approach"] = bool(
                fresh and not in_box and (nav is None or not route_first))
        feat = getattr(self, "_feat", None) or {}
        nav_mode = (nav is not None) or bool(getattr(self, "patrol_on", False))
        sig["attack_only"] = bool(feat.get("stand_farm", False) or not nav_mode)
        sig["loot"] = bool(
            getattr(self, "_pickup_on", False)
            and now < float(getattr(self, "_loot_until", 0.0) or 0.0))
        return sig

    def _observe_combat_fsm(self, now: float):
        """P1: 每拍只读刷新 [fsm] 状态；不影响控制权/停顿。"""
        fsm = getattr(self, "fsm", None)
        if fsm is None:
            from combat.fsm import CombatFSM
            self.fsm = fsm = CombatFSM(log=print)
        return fsm.observe(now, **self._collect_combat_signals(now))

    def state_snapshot(self) -> dict:
        fsm = getattr(self, "fsm", None)
        return fsm.snapshot().as_dict() if fsm is not None else {}

    def _status(self, now: float) -> None:
        if now - self._t_status < 10.0:
            return
        # 主循环频率 (圈/秒): 判断"程序卡/导航判卡误报"的第一指标
        _n = getattr(self, "_loop_n", 0)
        _dt = now - self._t_status0 if self._t_status0 else 0.0
        _hz = _n / _dt if _dt > 1.0 else 0.0     # 首条状态行 _dt≈0 -> 别打出天文数字
        self._loop_n, self._t_status0 = 0, now
        self._t_status = now
        _sec = dict(getattr(self, "_sec", {}) or {})
        self._sec = {k: 0.0 for k in _sec}
        # 主循环慢 (>0.6s/圈 = 不到 2Hz) -> 打出各段耗时: 导航判卡/起跳等不到重试的第一现场
        if _hz > 0 and 1.0 / _hz > 0.6 and _sec:
            _sm = " ".join(f"{k}={v:.1f}s" for k, v in _sec.items() if v >= 0.1)
            print(f"[farm] 主循环慢: {1.0 / _hz:.2f}s/圈 累计 {_sm}")
        s, d = self.st, self.stats
        hp = f"{s['hp']:.2f}" if s.get("hp") is not None else "-"
        mp = f"{s['mp']:.2f}" if s.get("mp") is not None else "-"
        exp = f"{s['exp']:.2f}" if s.get("exp") is not None else "-"
        msuf = f" map={s['map']:.2f}" if "map" in s else ""
        dsuf = ""
        if self.ppoint is not None:
            # 一次取出 (别读两次: 黄点线程会把 _dot 置 None -> TypeError 崩会话)
            _d = self._dot
            dsuf = (f" dot={_d[0]:.0f},{_d[1]:.0f}"
                    if _d is not None else
                    (" dot=-" if self._dot_hit is None else " dot?"))
        if self.nav is not None:
            _nstate = None
            if getattr(self, "_onav_on", False):
                _nstate = getattr(self, "_onav_word", None) or \
                    (self.st or {}).get("nav_state")
            if _nstate:
                dsuf += f" nav={_nstate}/-"
            else:
                dsuf += f" nav={self.nav.state}/{self.nav.phase or '-'}"
        _mob_n = len(self.combat.mobs_snapshot()[1])
        # [perf] CPU/内存/实际扫描频率 (卡顿排查: 用户只要看这一行)
        _cpu = ""
        try:
            _now = time.monotonic()
            _c = time.process_time()
            if getattr(self, "_perf_c0", None) is None:      # 首轮初始化
                self._perf_c0, self._perf_w0 = _c, _now
            else:
                _dw = _now - self._perf_w0
                if _dw >= 5.0:
                    self._perf_pct = (_c - self._perf_c0) / _dw * 100.0
                    self._perf_c0, self._perf_w0 = _c, _now
            _scan_hz = float(getattr(self.combat, "_scan_hz_actual", 0.0) or 0.0)
            _scan_ms = float(getattr(self.combat, "_scan_cost_ms", 0.0) or 0.0)
            _thr = ""
            try:
                from core.perfprobe import perf as _perf
                _thr = _perf.report_total(keys=("main", "scan", "dot",
                                                "anchor", "capture", "live",
                                                "preview", "attack"))
            except Exception:  # noqa: BLE001
                _thr = ""
            _cpu = (f" cpu={getattr(self, '_perf_pct', 0.0):.0f}%"
                    f" scan={_scan_hz:.1f}Hz/{_scan_ms:.0f}ms"
                    + (f" [{_thr}]" if _thr else ""))
        except Exception:  # noqa: BLE001
            _cpu = ""
        print(f"[farm] {s['state']} conf={s['conf']:.3f} hp={hp} mp={mp} exp={exp}{msuf}{dsuf} "
              f"fps={self.cap.fps_ema:.1f} dot={self.dot_hz:.1f}Hz loop={_hz:.1f}Hz hold={self.holds.text()} "
              f"pick={'on' if self._pickup_on else 'off'} "
              f"| atk={d['atk']} jump={d['jump']} "
              f"walk={d['walk']} hp_pot={d['hp_pot']} mp_pot={d['mp_pot']} break={d['break']} "
              f"| face={self._get_facing()} mob={_mob_n} "
              f"turn={self.combat.stats['turn']}{_cpu}")

    # ---------------------------------------------------------------- 认图
    def _mapid_start(self, frame) -> None:
        """后台认图: 主循环只读 self._mapid_result

        为什么必须异步: MapIdentifier 走 ORB + knnMatch, 一次 100~400ms;
        以前同步跑在主循环里, 每 3 秒卡一次 (走路/攻击节奏全乱)。
        """
        if self.mapid is None or frame is None:
            return
        if getattr(self, "_mapid_busy", False):
            return                      # 上一轮还没跑完 -> 跳过这次 (不排队)
        self._mapid_busy = True
        try:
            f = frame.copy()            # 主循环会复用帧缓冲, 必须拷一份
        except Exception:               # noqa: BLE001
            self._mapid_busy = False
            return
        dec = self.dec

        def _go() -> None:
            try:
                r = self.mapid.identify_frame(f, dec)
            except Exception as e:      # noqa: BLE001 —— 认图失败不能拖垮会话
                print(f"[mapid] 认图失败: {e!r}")
                r = {"name": None, "good": 0, "second": 0, "scores": []}
            finally:
                self._mapid_busy = False
            self._mapid_result = r

        try:
            threading.Thread(target=_go, daemon=True, name="mapid").start()
        except Exception as e:          # noqa: BLE001
            self._mapid_busy = False
            print(f"[mapid] 起线程失败: {e!r}")

    def run(self, minutes: float = None) -> bool:
        now = time.monotonic()
        if minutes is not None:
            self._t_end = now + minutes * 60.0
        self._schedule(now, first=True)
        next_vision = now
        try:
            from core.winfocus import foreground_title, ensure_game_foreground
            _wc = self.cfg.get("window") or {}
            _kws = _wc.get("game_title_keywords") or [
                "冒险岛", "MapleStory", "怀旧服"]
            _fg = foreground_title()
            if bool(_wc.get("auto_focus_game", False)):
                _fg2, _found, _sw = ensure_game_foreground(_kws)
                if _sw:
                    print(f"[focus] 已切到游戏窗口: {_fg2!r}")
                else:
                    _fg2 = _fg2 or _fg
                _fg = _fg2
                if not _found:
                    print("[focus] 未按标题找到游戏窗口 — 请把游戏窗口切前台，"
                          "或在 config/farm.yaml 的 window.game_title_keywords 填入标题")
            print(f"[focus] 本机前台窗口: {_fg!r} — 单机模式需游戏在前台；"
                  "双机 KMBox 网络注入不受本机前台影响")
            if "kingsman" in _fg.lower() or "deepseek" in _fg.lower():
                print("[focus] 提示: 本机前台是本工具/控制台; 单机模式请点一下游戏窗口，"
                      "双机模式可忽略")
        except Exception:                          # noqa: BLE001
            pass
        # 扫描线程绑定帧源: 独立按 mob.scan_hz 跑 (不受主循环几 Hz 影响)
        self.combat.start(lambda: self.cap.latest()[0])
        self._atk_thread = threading.Thread(target=self._attack_loop,
                                            daemon=True, name="attack")
        self._atk_thread.start()
        # 黄点 30Hz 独立刷新 (与主循环/攻击线程并行; RLock 串行化 ppoint 访问)
        self._dot_stop.clear()
        try:
            self._dot_thread = threading.Thread(target=self._dot_loop,
                                                daemon=True, name="dot")
            self._dot_thread.start()
        except Exception:  # noqa: BLE001
            self._dot_thread = None
        # 喝药线程 (独立于主循环节拍): 回血优先级最高
        try:
            self._pot_stop.clear()
            self._pot_thread = threading.Thread(target=self._pot_loop,
                                                daemon=True, name="potion")
            self._pot_thread.start()
        except Exception:  # noqa: BLE001
            self._pot_thread = None
        # 拾取线程 (独立于主循环节拍: 导航阻塞时也照常捡东西)
        try:
            self._loot_stop.clear()
            self._loot_thread = threading.Thread(target=self._loot_loop,
                                                 daemon=True, name="loot")
            self._loot_thread.start()
        except Exception:  # noqa: BLE001
            self._loot_thread = None
        # 加 buff 线程 (到 CD 就按, 不被导航/战斗让路拖慢)
        try:
            self._buff_stop.clear()
            self._buff_thread = threading.Thread(target=self._buff_loop,
                                                 daemon=True, name="buff")
            self._buff_thread.start()
        except Exception:  # noqa: BLE001
            self._buff_thread = None
        # 宠物自动喂食线程 (到点按一次喂食键, 与其它动作互不等待)
        try:
            self._pet_stop.clear()
            self._pet_next = 0.0
            self._pet_thread = threading.Thread(target=self._pet_loop,
                                                daemon=True, name="pet")
            self._pet_thread.start()
        except Exception as e:  # noqa: BLE001
            self._pet_thread = None
            print(f"[pet] 线程启动失败: {e!r}")
        # 掉线检测线程 (把最贵的模板确认移出主循环)
        try:
            self._disc_stop.clear()
            self._disc_thread = threading.Thread(target=self._disc_loop,
                                                 daemon=True, name="disc")
            self._disc_thread.start()
        except Exception:  # noqa: BLE001
            self._disc_thread = None
        # UM 明文桥接执行端（UM 下发 move_px/CLICK -> 这里用 KMBOX 执行）
        try:
            _ub = dict(self.cfg.get("um_bridge") or {})
            if _ub.get("enabled"):
                from farm.um_bridge import InjectorPointer, UmBridgeServer
                self.um_bridge = UmBridgeServer(
                    _ub, log=lambda m: print(m),
                    pointer=InjectorPointer(self.inj),
                    holds=self.holds,
                    frame_fn=(lambda: (self.cap.latest()[0]
                                       if getattr(self, "cap", None) is not None else None)),
                    confirm_cfg=_ub,
                    panel_box=_ub.get("panel_box") or [0, 0, 0, 0])
                if self.um_bridge.start():
                    print(f"[umb] UM 桥接执行端已监听 "
                          f"{self.um_bridge.listen}")
                else:
                    print(f"[umb] 启动失败: {self.um_bridge.last_error}")
        except Exception as e:                       # noqa: BLE001
            self.um_bridge = None
            print(f"[umb] 初始化失败(不影响挂机): {e!r}")

        ok_all = True
        while True:
            _c0 = time.thread_time()
            now = time.monotonic()
            self._loop_n += 1
            if self._t_status0 == 0.0:
                self._t_status0 = now
            if self._stop is not None and self._stop.is_set():
                print("[farm] 收到停止信号, 结束")
                self._stop_safety("manual")
                break
            if self._t_end is not None and now >= self._t_end:
                print("[farm] 到达设定时长, 停止")
                break
            # 攻击线程致命错误 (kmbox 掉线等) -> 主循环收口, 别让界面一直显示"运行中"
            if getattr(self, "_atk_fatal", None):
                # ★ 不停机: 重启攻击线程 (+ 盒子 resync)。停机=死因, 见 V377/V378 注释
                _rs = int(getattr(self, "_atk_restarts", 0) or 0) + 1
                self._atk_restarts = _rs
                print(f"[farm] 攻击线程致命错误 -> 自动重启 (第 {_rs} 次): {self._atk_fatal}")
                self._atk_fatal = None
                self._atk_err = 0
                try:
                    if getattr(self, "inj", None) is not None:
                        self.inj.resync("atk-fatal")
                except Exception as e:             # noqa: BLE001
                    print(f"[farm] 攻击线程重启前 resync 失败: {e!r}")
                time.sleep(min(5.0, 1.0 * _rs))    # 递增退避, 别 20Hz 重启
                try:
                    self._atk_thread = threading.Thread(
                        target=self._attack_loop, daemon=True, name="attack")
                    self._atk_thread.start()
                except Exception as e:             # noqa: BLE001
                    print(f"[farm] 攻击线程重启失败: {e!r}")

            # ---- 统计采样 (只看 st, 成本≈0) ----
            if getattr(self, "stats_tracker", None) is not None:
                try:
                    self.stats_tracker.tick(
                        self.st,
                        map_name=str((self.st or {}).get("map") or "")
                        or str((self.cfg.get("mob") or {}).get("map") or ""),
                        now=now,
                        active=bool((self.st or {}).get("gate")))
                except Exception:  # noqa: BLE001
                    pass

            # ---- 识别周期 (10Hz) ----
            if now >= next_vision:
                next_vision = now + self.vis_period
                _t_sec = time.monotonic()
                frame, _, t_seq = self.cap.latest()
                fresh = frame is not None and (now - t_seq) <= self.stale_s
                fps_ok = self.cap.fps_ema >= self.min_fps
                if fresh:
                    self.st = self.dec.update(frame)
                    self._frame = frame
                    # 第一帧做一次 BGR/RGB 通道顺序体检 (只做一次)
                    try:
                        self._check_bgr_once(frame)
                    except Exception:  # noqa: BLE001
                        pass
                    # 受击检测: HP 相对上一帧骤降 -> 通知导航 (转移动作受击重试)
                    _hp = self.st.get("hp")
                    if (_hp is not None and self._prev_hp is not None
                            and self._prev_hp - _hp >= self.dmg_hp_drop
                            and self.nav is not None):
                        self.nav.note_damage(now)
                    self._prev_hp = _hp
                else:
                    self.st = {"conf": 0.0, "gate": False, "state": "CAP_STALE",
                               "hp": None, "mp": None, "exp": None}
                    self._frame = None
                # ★ 意外切图兜底（隐藏传送门）：尺寸变化/置信度骤降/黄点瞬移
                _guard_hit = False
                try:
                    _guard_hit = self._tick_map_guard(now, frame)
                except Exception:                  # noqa: BLE001
                    _guard_hit = False
                if _guard_hit:
                    self.st["state"] = "MAP_GUARD"
                    self.st["gate"] = False

                # 地图身份门禁: 连续3次低分 -> 暂停注入; enforce -> 中止运行
                if self.mapgate is not None and fresh and self.dec.box is not None:
                    sc = self.mapgate.score(frame, self.dec)
                    self.st["map"] = sc
                    if sc < self.mapgate.thr:
                        self._mm_miss += 1
                        if self._mm_miss >= 3:
                            self.st["gate"] = False
                            self.st["state"] = "MAP_MISMATCH"
                            # ★ 不停机: 只暂停注入, 等自动认图(下面 mapid)切图重建。
                            #   以前 enforce -> 中止 -> 靠看护重启, 结果整段挂机断掉。
                            self._mm_miss = 0
                            if now - float(getattr(self, "_mm_log_t", 0.0) or 0.0) > 20.0:
                                self._mm_log_t = now
                                print(f"[map] 地图不匹配 score={sc:.3f} < "
                                      f"{self.mapgate.thr} -> 暂停注入, 等自动认图切图")
                    else:
                        self._mm_miss = 0
                # 地图自动识别 (人在哪张图就用哪张图): 认到别的地图连续 2 次 -> 结束本图
                # 循环, Session 会按新图重载路线 + 怪物清单
                if (self.mapid is not None and fresh and self.dec.box is not None
                        and now - self._t_mapid >= 3.0):
                    self._t_mapid = now
                    # 认图很重(ORB 特征 + 43 张底图 knnMatch) -> 放后台线程,
                    # 主循环只读上次结果; 否则每 3s 主循环卡几百 ms(走路/攻击延迟)
                    self._mapid_start(frame)
                    _r = self._mapid_result
                    if _r and _r.get("name") and _r["name"] != self.route_name:
                        self._map_hits += 1
                        print(f"[map] 识别到 {_r['name']} (好匹配 {_r['good']}) "
                              f"≠ 本图 {self.route_name} ({self._map_hits}/2)")
                        if self._map_hits >= 2:
                            self.map_changed = _r["name"]
                            print(f"[map] 地图已切换 {self.route_name} -> "
                                  f"{_r['name']} — 重载路线与怪物清单")
                            break
                    else:
                        self._map_hits = 0
                # 掉线自动检测+点确定 (第1步): 确认掉线 -> 点【确定】 -> 停机等人登录
                if fresh and getattr(self, "_recon_on", False):
                    if self._tick_disconnect(frame, now) == "stop":
                        # ★ 不停机: 保持会话, 继续等自动登录 (重连成功会自己 resume)
                        if now - float(getattr(self, "_recon_keep_t", 0.0) or 0.0) > 30.0:
                            self._recon_keep_t = now
                            print("[reconnect] 掉线未恢复 -> 保持挂机会话, 继续重试登录")
                # M6c 黄点定位 + 两帧确认 + 路线平台门禁
                if self.ppoint is not None:
                    # locate/_pick_dot 会改 PlayerPoint/_dot 的共享状态, 而 30Hz
                    # 黄点线程 (_dot_loop) 在干同一件事 -> 必须同一把锁串行化,
                    # 否则 deque 并发迭代会抛 RuntimeError, 整场挂机 rc=2 中止
                    with self._dot_lock:
                        if fresh and self.dec.box is not None:
                            hit = self.ppoint.locate(frame, self.dec)
                        else:
                            hit = None
                        self._pick_dot(hit)
                    # 抽成方法: 导航的走步紧循环也要用 (对齐 Mdd 每步重读黄点)
                    self._update_dot(frame, hit)
                    # 2026-10-24 审查修: 这个方法以前从没被调用 -> 静态黄块(蘑菇)
                    # 永远拉不黑, 锁错点时 nav 只能反复判卡重按
                    self._note_dot_motion(now)
                    if self.route_map is not None and not self.patrol_on:
                        # 路线模式: 无法证明黄点在路线上 (点丢失/未确认/对齐
                        # 失败/不在平台) 都算 off-route, fail-safe 只停不闯;
                        # nav.mid_air (空中/爬梯段) 离平台属预期 -> 期间不计数,
                        # 落地确认/超时由 nav 收口 (超时后 _air 清除照常计数)
                        plat, rx, ry, asc = (self._dot_plat, self._dot_rx,
                                             self._dot_ry, self._dot_asc)
                        transit = ((self.nav is not None and self.nav.mid_air)
                                   or now < self._chase_until)
                        if self.route_debug and now - self._t_dbg >= 0.5:
                            self._t_dbg = now
                            hc = len(hit.get("cands") or []) if hit else 0
                            dd = (f"{self._dot[0]:.0f},{self._dot[1]:.0f}"
                                  if self._dot is not None else "-")
                            rr_txt = ("-" if rx is None
                                      else f"{rx:.0f},{ry:.0f}")
                            _cs = hit.get("crop") if hit else None
                            _sz = ""
                            if _cs is not None and self.route_base is not None:
                                _sz = (f" crop={_cs.shape[1]}x{_cs.shape[0]}"
                                       f" base={self.route_base.shape[1]}x"
                                       f"{self.route_base.shape[0]}")
                            print(f"[dot*] 候选{hc} 黄点({dd}) 路线({rr_txt}) "
                                  f"平台={plat.id if plat else '-'} "
                                  f"asc={asc:.2f}{_sz} off={self._off_route}")
                        if self._dbg_img and now - self._t_dbgimg >= 1.5:
                            self._t_dbgimg = now
                            _t_sec = time.monotonic()
                            try:
                                import cv2 as _cv
                                _c = hit.get("crop") if hit else None
                                if _c is not None:
                                    _im = _c.copy()
                                    if self._dot is not None:
                                        _p = (int(self._dot[0]),
                                              int(self._dot[1]))
                                        _cv.drawMarker(_im, _p, (0, 0, 255),
                                                       _cv.MARKER_CROSS, 11, 1)
                                        _cv.circle(_im, _p, 5, (255, 0, 255), 1)
                                    _im = _cv.resize(_im, None, fx=5, fy=5,
                                                     interpolation=_cv.INTER_NEAREST)
                                    _i = getattr(self, "_dbgn", 0)
                                    self._dbgn = (_i + 1) % 10
                                    # JPEG 而不是 PNG: 5x 放大的小图 PNG 编码 ~80ms/次,
                                    # 主循环每圈都写 -> 循环被拖到 1s+ (导航判卡/起跳超时)
                                    _opt = [_cv.IMWRITE_JPEG_QUALITY, 70]
                                    _cv.imwrite(f"debug_minimap_{_i:02d}.jpg", _im, _opt)
                                    _cv.imwrite("debug_minimap.jpg", _im, _opt)
                                if frame is not None:
                                    _fi = frame.copy()
                                    _, _mobs_dbg = self.combat.mobs_snapshot()
                                    _anchor_dbg = self.combat.anchor_snapshot()
                                    for _m in _mobs_dbg:
                                        _cv.rectangle(
                                            _fi, (_m["x"], _m["y"]),
                                            (_m["x"] + _m["w"], _m["y"] + _m["h"]),
                                            (0, 60, 255), 2)
                                        _cv.putText(
                                            _fi, f"{_m['name']} {_m['conf']:.2f}",
                                            (_m["x"], max(14, _m["y"] - 4)),
                                            _cv.FONT_HERSHEY_SIMPLEX, 0.7,
                                            (0, 60, 255), 2)
                                    if _anchor_dbg["xy"] is not None:
                                        _cv.drawMarker(
                                            _fi,
                                            (int(_anchor_dbg["xy"][0]),
                                             int(_anchor_dbg["xy"][1])),
                                            (255, 255, 0), _cv.MARKER_CROSS, 26, 2)
                                    _cv.imwrite("debug_frame.jpg", _fi, _opt)
                            except Exception:  # noqa: BLE001
                                pass
                            self._sec["dbg"] += time.monotonic() - _t_sec
                        if plat is None:
                            if self._world_gate_ok():
                                # ★ W3: 世界坐标在官方台沿上 -> 不判离线（route 底图对不上也不停）
                                self._off_route = 0
                                if not self._world_gate_logged:
                                    self._world_gate_logged = True
                                    _ws = self.st.get("wsnap") or (0, 0)
                                    _wy = self.st.get("wy") or 0
                                    print(f"[world] 门禁放行: 世界坐标在台沿上 "
                                          f"snap_y={_ws[1]:.0f} raw_y={_wy:.0f} "
                                          f"dy={abs(_ws[1] - _wy):.0f} "
                                          f"(asc/route 坐标不可用的兜底)")
                            elif not transit:
                                self._world_gate_logged = False
                                self._off_route += 1
                                if self._off_route >= 12:   # 3 太敏感(0.3s): 黄点抖一下就走一半停; 12 帧≈1.2s
                                    # st 每 tick 重建 -> gate=False 每帧都要重申
                                    self.st["gate"] = False
                                    self.st["state"] = "OFF_ROUTE"
                                    if not self._off_logged:
                                        self._off_logged = True
                                        why = self._why_off_route(
                                            self._dot, rx, ry, asc)
                                        print(f"[dot] {why} (连续{self._off_route}帧) "
                                              f"— 暂停注入 (麦嘟嘟同款启动门禁)")
                        else:
                            if self._off_logged:
                                print(f"[dot] 黄点回到平台 {plat.id} -> 恢复")
                            self._off_route = 0
                            self._off_logged = False
                if (self.safety is not None and frame is not None
                        and now >= self._next_safety):
                    self._next_safety = now + 0.5
                    _sw = self.safety.check(frame)
                    if _sw:
                        self.st["gate"] = False
                        self.st["state"] = "SAFETY:" + _sw
                        if not self._safety_logged:
                            self._safety_logged = True
                            print(f"[safety] 触发 {_sw} -> 暂停注入 (fail-safe)")
                    elif self._safety_logged:
                        self._safety_logged = False
                        print("[safety] 已解除 -> 恢复注入")
                gate_ok = bool(self.st["gate"]) and fps_ok
                self._sec["vis"] += time.monotonic() - _t_sec
                if not gate_ok:
                    # 采集fps不够导致的 hold 很容易被误当成"程序卡死": 每 10 秒说一次
                    if not fps_ok:
                        _now_g = time.monotonic()
                        if _now_g - getattr(self, "_fpslow_log_t", 0.0) > 10.0:
                            self._fpslow_log_t = _now_g
                            print(f"[gate] 采集 {self.cap.fps_ema:.1f}fps < "
                                  f"min_fps {self.min_fps:.0f} -> 暂停注入"
                                  f"(预览/扫描抢 CPU; 调 ui.preview_fps_farm 或 min_fps)")
                    # 门禁来源登记 (不是 bool: 别的来源的暂停不会被这里恢复掉)
                    if not self.holds.held("gate"):
                        # OFF_ROUTE(只是黄点丢了/没吸附上) -> 不松方向键: 角色继续走,
                        # 等定位回来接着导航 (麦嘟嘟: 丢色点也保持上一条命令)。窗口丢失/
                        # 卡帧等真危险情况才 walk_stop。
                        if self.st.get("state") != "OFF_ROUTE":
                            try:
                                self.prim.walk_stop()
                            except Exception:
                                pass
                        print(f"[gate] 暂停注入: {self.st['state']} fps_ok={fps_ok} "
                              f"(来源={self.holds.text()})")
                    self.holds.pause("gate")
                elif self.holds.resume("gate"):
                    self._schedule(now, first=False)
                    print(f"[gate] 恢复注入 ({self.resume_delay[0]}-{self.resume_delay[1]}s 后) "
                          f"(其它来源={self.holds.text()})")

            if self.holds.is_paused():
                # ★ 保命优先: 门禁期间也要能喝药 (2026-12-10 死亡就是因为这里直接 continue)
                self._potion_while_paused(now)
                self._status(now)
                time.sleep(0.02)
                continue

            # 状态行(10s 节流)放这里: 喝药/休息分支 continue 也不丢状态, 且"主循环慢"
            # 诊断(分段耗时)必定打出来
            try:
                self._observe_combat_fsm(now)
            except Exception as _fsm_e:              # noqa: BLE001 — 诊断层不拖垮挂机
                if not getattr(self, "_fsm_err_logged", False):
                    self._fsm_err_logged = True
                    print(f"[fsm] 状态聚合异常(忽略, 不影响控制): {_fsm_e!r}")
            self._status(now)

            # ---- 低血保命 (先于攻击/停步打) ----
            self._survive_tick(now)

            # ---- 喝药优先 ----
            pot = None
            if self._feat.get("potion", True) and not self._pot_alive():
                pot = self._try_potion("hp", self.st.get("hp"), self.hp_t, now)
                if pot is None:
                    pot = self._try_potion("mp", self.st.get("mp"), self.mp_t, now)
            if pot is not None:
                if pot:
                    self._ack_fail = 0
                else:
                    self._ack_fail = self._ack_fail_step()
                if self._ack_fail >= self.max_ack_fail:
                    self._ack_heal("potion")
                # 注意: **不能 continue** —— 喝药是 kmbox 同步往返(一次 tap ~0.3-0.5s),
                # 药键每分钟都在按的话, continue 会把导航/动作链整圈吃掉 -> 实测"换了图
                # 原地不动"就是 MP 一直低于阈值 + 1s 冷却 <= 一圈耗时, 每圈都喝药每圈都跳过导航。
                time.sleep(0.02)

            # ---- 休息段 ----
            if now < self._break_until:
                time.sleep(0.02)
                continue
            if self._feat.get("rest", True) and now >= self._deadlines["break"]:
                self._deadlines["break"] = now + self.rng.uniform(*self.break_every)
                self._break_until = now + self.rng.uniform(*self.break_s)
                self.stats["break"] += 1
                print(f"[break] 停手 {(self._break_until - now):.1f}s")
                continue

            # ---- 战斗 + 名牌定位 (转身/攻击已移到独立攻击线程 _attack_loop) ----
            _t_sec = time.monotonic()
            self.combat.scan(self._frame, now)     # 物品拾取 (注入须门控)
            if self.autosell is not None and self._frame is not None:
                self.autosell.tick(self._frame, now)
            if self.task is not None and self._frame is not None:
                self.task.tick(self._frame, now)
            if not self._loot_alive():          # 线程没起来才内联 (fallback)
                self._tick_auto_pickup(now)
            self._sec["combat"] += time.monotonic() - _t_sec

            # ---- 看门狗: 长时间原地不动 -> 随机动作破解 (路线模式也启用!
            # 否则导航卡在"不可达目标->原地转圈"时永远解不开 = 到后面不动了) ----
            if (self.wd_enable and not self.combat.owns_movement
                    and self._watchdog(now)):
                continue

            # ---- 动作链: buff / 攻击 与 巡逻 并行 (攻击不打断路线) ----
            ok = None
            _sf = self._feat.get("stand_farm", False)     # 站桩打怪: 只转身攻击不移动
            # buff 技能 (到 CD 即按)
            if not self._buff_alive():          # 线程没起来才内联 (fallback)
                # 2026-11-23: 兜底也按新 5 槽配置走 (原来只认 buff.keys,
                # 界面填的 slots 在兜底路径下永不生效)
                if self._feat.get("buff", False):
                    _pairs = self._buff_slots()
                    _hold = self._buff_hold_ms()
                    for _k, _iv in _pairs:
                        if now >= getattr(self, "_buff_inline_due", {}).get(_k, 0.0):
                            ok = self.prim.hold_key(_k, _hold)
                            self._buff_inline_due = getattr(self, "_buff_inline_due", {})
                            self._buff_inline_due[_k] = now + _iv
                            print(f"[buff] {_k} 完成 (内联兜底), 下一次 {_iv:.0f}s 后")
                            break
            # 攻击已移到独立高频线程 (_attack_loop, ~20Hz): 怪进攻击框第一时间就打,
            # 不再被导航段式走动拖到 ~3.5Hz (反应慢导致人怪错过)
            # 无怪赶路 (仅非路线模式): 无怪且配了移动技能键 -> 按技能键
            if (self._feat.get("travel", False) and not _sf and self.nav is None
                    and now >= self._combat_until
                    and not self.combat.owns_movement):
                _tk = self.combat.travel_due(self._frame, now)
                if _tk:
                    self.prim.key_tap(_tk)
                    print(f"[travel] 无怪赶路 -> {_tk}")

            # ---- 战斗优先 (对齐麦嘟嘟 handle_combat_priority) ----            # 近身怪先打完再走: 否则"边走边打"被贴身追砍 -> 掉血、打断过渡动作。
            # 只压制导航, 不压制攻击 (攻击线程照常出手)。
            # 战斗优先（1+2+3）：活怪没清掉就一直占住寻路（原来只压 0.25s）
            if not self._fight_hold(now, self._frame):
                if (self.close_threat_px > 0 and self.nav is not None
                        and self._feat.get("attack", True)
                        and not self._nav_no_attack()
                        and not self._nav_transition_priority()
                        and not self.nav.clear_before_action):
                    _td = self.combat.target_delta(self._frame)
                    if _td is not None and abs(_td[0]) <= self.close_threat_px:
                        self._fight_until = max(self._fight_until, now + 0.25)

            # 启动时若人挂在绳梯上: 先松方向/松爬梯再原地起跳，避免第一拍走位无效
            # 把角色困在绳上 (旧版开局会自动跳下绳)。
            if (not getattr(self, "_startup_jump_done", False)
                    and self._frame is not None
                    and (self.st or {}).get("gate", False)
                    and not self.holds.is_paused()
                    and not self._nav_climbing()):
                self._startup_jump_done = True
                try:
                    self.prim.release_direction()
                    if getattr(self.prim, "held_climb", None) is not None:
                        self.prim.climb_stop()
                    # 清掉上一个会话可能残留的物理按键（KMBox 侧），再下绳/起跳
                    try:
                        _hr = getattr(self.inj, "hard_release_all", None)
                        if callable(_hr):
                            try:
                                _hr(quiet=True)
                            except TypeError:
                                _hr()
                    except Exception:              # noqa: BLE001
                        pass
                    try:
                        # 挂绳启动时先给一段 ↓ 沿绳下落（旧版落绳行为），再跳离
                        self.prim.climb_start("down")
                        time.sleep(0.25)
                        self.prim.climb_stop()
                    except Exception:              # noqa: BLE001
                        pass
                    self.prim.jump()
                    print("[startup] 起始复位: 清键+下绳脉冲+起跳（挂在绳梯上会自动脱绳）")
                except Exception:                  # noqa: BLE001
                    pass

            # ---- 简易巡逻 (Mdd 式; 不依赖路线/小地图/跳跃) ----
            if self.nav is not None:
                # 2026-10-24 P1-7: 告诉导航这次没跑是不是真暂停 —— 门禁暂停才顺延
                # 计时; 单纯慢循环(>1.2s/tick)不许清超时与卡死窗口
                self.nav.paused_hint = bool(self.holds.is_paused()
                                            or not (self.st or {}).get("gate"))
                # 战斗 hold/停步打期间导航会被跳过: 必须先在这里延长 combat_hold_until,
                # 否则恢复后卡死窗口把战斗停顿算成"没动" -> 误重按/误解卡跳 (呆滞卡顿)
                self._mark_nav_combat_hold(now)
            if (self.patrol_on and self._feat.get("walk", True) and not _sf
                    and now >= self._fight_until
                    and not self.combat.owns_movement
                    and not self._turn_guard_active(now)
                    and now >= self._stand_until):
                ok = self._degraded_patrol.tick(self, now, self._frame)
            # ---- 路线导航 (攻击优先: 攻击框内有怪 -> _fight_until 未到则暂停巡逻) ----
            # 例外: **正在爬梯时绝不能被战斗压制暂停** —— 爬梯靠 0.04s 轮询推进,
            # nav.tick 被跳过 = 到顶不判、不松键, 人就卡在梯子上不动。
            elif self._route_nav_allowed(now, _sf):
                if getattr(self.nav, "degraded_until", 0.0) > now:
                    # 路线某条边反复失败 -> 降级用简易巡逻兜底 (至少还在打怪, 不死循环)
                    ok = self._degraded_patrol.tick(self, now, self._frame)
                else:
                    _t_sec = time.monotonic()
                    try:
                        if self.cl is not None:
                            ok = self._colorline_tick(now)
                        else:
                            if getattr(self, "_onav_on", False):
                                ok = self._onav_tick(now)
                            elif now < float(getattr(self, "_nav_freeze_until", 0.0) or 0.0):
                                # 意外切图兜底冻结期：不发任何导航输入
                                try:
                                    self.nav._release_walk()
                                except Exception:      # noqa: BLE001
                                    pass
                                ok = None
                            else:
                                ok = self.nav.tick(now, self._dot_route, self._dot_plat)
                    except Exception as e:  # noqa: BLE001 — 导航单点 bug 不该让整场挂机停掉
                        ok = None
                        self._nav_err_n = getattr(self, "_nav_err_n", 0) + 1
                        if self._nav_err_n <= 3 or self._nav_err_n % 200 == 0:
                            print(f"[nav] 异常(第{self._nav_err_n}次, 已跳过): {e!r}")
                    self._sec["nav"] += time.monotonic() - _t_sec
                # ok 可能是 None (WAIT/过渡动作里): 只要不是明确 False 就同步朝向
                if ok is not False and self.nav.last_dir:
                    self._set_facing(self.nav.last_dir)   # 注入意图（视觉无效时的回退）

            # ---- 随机走 (仅非路线模式) ----
            elif (self.nav is None and self._feat.get("walk", True) and not _sf
                    and now >= self._fight_until
                    and not self.combat.owns_movement
                    and not self._turn_guard_active(now)
                    and now >= self._stand_until     # 左右夹怪: 原地打, 别乱走
                    and self.walk_every and now >= self._deadlines["walk"]):
                self._deadlines["walk"] = now + self.rng.uniform(*self.walk_every)
                d = self.rng.choice(["left", "right"])
                ok = self.prim.walk(d, self.walk_ms)
                self.stats["walk"] += int(ok)
                if ok:
                    self._set_facing(d)

            # ---- 跳 ----
            elif (self.nav is None and not _sf and self._feat.get("jump", True)
                    and not self.combat.owns_movement
                    and not self._turn_guard_active(now)
                    and now >= self._deadlines["jump"]):
                self._deadlines["jump"] = now + self.rng.uniform(*self.jump_every)
                ok = self.prim.jump()
                self.stats["jump"] += int(ok)

            # ---- ACK 失败看门狗 ----
            if ok is not None:
                if ok:
                    self._ack_fail = 0
                else:
                    self._ack_fail = self._ack_fail_step()
                    if self._ack_fail >= self.max_ack_fail:
                        self._ack_heal("nav")
            self._status(now)
            try:
                from core.perfprobe import perf as _perf
                _perf.add("main", time.thread_time() - _c0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.02)
        try:
            if getattr(self, "um_bridge", None) is not None:
                self.um_bridge.stop()
                self.um_bridge = None
        except Exception:                            # noqa: BLE001
            pass
        self.close()
        return ok_all

    # ---- 黄点 (M6c) ----

    def _update_dot(self, frame, hit):
        from farm.dot_track import update_dot as _impl
        return _impl(self, frame, hit)


    def _update_dot_locked(self, frame, hit):
        from farm.dot_track import update_dot_locked as _impl
        return _impl(self, frame, hit)


    def _fresh_route_dot(self):
        from farm.dot_track import fresh_route_dot as _impl
        return _impl(self)


    def _fresh_route_dot_locked(self):
        from farm.dot_track import fresh_route_dot_locked as _impl
        return _impl(self)


    def _dot_loop(self):
        from farm.dot_track import dot_loop as _impl
        return _impl(self)

    def _get_facing(self) -> str:
        """当前朝向：视觉朝向有效时以画面为准；无模板/未识别时用注入意图账本。"""
        try:
            _fs = self.combat.facing_snapshot()
            if _fs.get("valid") and _fs.get("facing") in ("left", "right"):
                return _fs["facing"]
        except Exception:                              # noqa: BLE001
            pass
        with self._facing_lock:
            return self._facing

    def _set_facing(self, direction: str) -> None:
        if direction not in ("left", "right"):
            return
        with self._facing_lock:
            self._facing = direction
        try:
            self.combat.set_facing_intent(direction)
        except Exception:                              # noqa: BLE001
            pass

    def _lock_facing_during_attack(self, facing=None, duration_s=None) -> None:
        """02 攻击动作锁：攻击后锁住朝向，视觉在此期间不翻转。"""
        try:
            sec = self.facing_lock_s if duration_s is None else float(duration_s)
            self.combat.lock_facing(facing or self._get_facing(), sec)
        except Exception:                              # noqa: BLE001
            pass

    def _guard_turn(self, seconds: float, now: float = None) -> None:
        if seconds <= 0:
            return
        base = time.monotonic() if now is None else now
        with self._facing_lock:
            self._turn_guard_until = max(
                self._turn_guard_until, base + seconds)

    def _turn_guard_active(self, now: float = None) -> bool:
        base = time.monotonic() if now is None else now
        with self._facing_lock:
            return base < self._turn_guard_until

    def _direction_guard(self) -> bool:
        """方向注入守卫: True = 导航这一拍不许动方向键。

        来源两处:
          1) 战斗刚转过身 (_turn_guard_active): 转身键按住期间导航抢回 -> 朝向乱
          2) 停步打 (_stand_until): 角色被战斗定住, 导航按方向只会把怪走出框
        这两条以前只写在 _nav_can_move 里给导航自己看, 但 20Hz 攻击线程的
        walk_tap 与导航的 walk_start 是两条线程 -> 需要底层 Primitives._lk 内再判一次
        (direction_guard 就是那个在锁内被调的回调)。
        """
        # ★ Step 3: 口径收敛到 core.action.guard_direction()（语义与旧实现等价）
        now = time.monotonic()
        try:
            from core.action import guard_direction as _gd
            _h = getattr(self, "holds", None)
            _paused = bool(_h.is_paused()) if _h is not None else False
            return _gd(paused=_paused,
                       turn_guard_active=bool(self._turn_guard_active(now)),
                       wants_hold=bool(now < float(
                           getattr(self, "_stand_until", 0.0) or 0.0)))
        except Exception:                              # noqa: BLE001
            return True

    def _onav_intent(self):
        """G3-4: 官方执行器 -> NavIntent（用于 decide 仲裁；口径与旧 Navigator 对齐）。"""
        from nav.intent import NavIntent
        nav = getattr(self, "_onav", None)
        if nav is None:
            return NavIntent()
        st = str(nav.state or "IDLE")
        e = nav.current_edge
        act = str((e or {}).get("action") or "")
        in_trans = st == "ACT"
        climb = in_trans and act.startswith("CLIMB")
        air = in_trans and (act.startswith("JUMP") or act == "DOWN_JUMP"
                            or act.endswith("_DROP"))
        dirn = None
        if st == "WALK" and getattr(nav, "hold_dirn", None):
            dirn = nav.hold_dirn
        return NavIntent(
            state=("LADDER" if climb else ("JUMP" if air else
                                          ("WALK" if st == "WALK" else "IDLE"))),
            phase=st,
            in_transition=bool(in_trans),
            mid_air=bool(air),
            airborne=bool(air and act.startswith("JUMP")),
            on_ladder=bool(climb),
            ground_edge=False,
            edge_critical=False,
            desired_move=dirn,
            desired_climb=("up" if act.endswith("CLIMB_UP") else
                           ("down" if act.endswith("CLIMB_DOWN") else None)),
            last_dir=nav.hold_dirn,
            attack_forbidden=bool(climb),
        )

    def _nav_can_move(self, now: float = None):
        """路线优先: 战斗目标状态不冻结导航；跨平台动作仍由导航接管。

        ★ Step 4: 判定口径收进 core.action.decide()，这里只组装 intent 取 allow_move。
        行序与旧实现逐条等价:
          梯上/真离地/出边缘 -> 放行 ; 刚转身/停步打 -> 冻结 ;
          路线优先或战斗不管移动 -> 放行 ; 地面边缘 -> 放行 ; 否则冻结。
        """
        from core.action import decide
        from combat.intent import CombatIntent
        now = time.monotonic() if now is None else now
        nav = getattr(self, "nav", None)
        if nav is None:
            return True
        if getattr(nav, "priority_interrupt_checker", None) is None:
            try:
                nav.priority_interrupt_checker = self._priority_attack_pending
            except Exception:                      # noqa: BLE001
                pass
        nav_i = self._onav_intent() if getattr(self, "_onav_on", False) else nav.intent()
        combat_i = CombatIntent(
            wants_hold=bool(now < float(getattr(self, "_stand_until", 0.0) or 0.0)),
            hold_reason="stand_and_attack",
            turn_guard_active=bool(self._turn_guard_active(now)),
            owns_movement=bool(self.combat.owns_movement),
            route_first_attack=bool(self.combat.route_first_attack),
        )
        d = decide(nav_i, combat_i, paused=False,
                   turn_guard_active=combat_i.turn_guard_active,
                   owns_movement=combat_i.owns_movement,
                   route_first_attack=combat_i.route_first_attack)
        self._last_move_decision = d
        return bool(d.allow_move)

    # ---- 掉线自动检测 + 自动登录 ----
    def _up_blocked_now(self) -> bool:
        """当前黄点是否落在禁↑区（隐藏传送门）；供 Primitives.up_guard 调用"""
        try:
            rm = getattr(self, "route_map", None)
            zones = (getattr(rm, "params", {}) or {}).get("no_up_zones") or []
            if not zones:
                return False
            pos = (self.st or {}).get("wc") or getattr(self, "_dot_route", None)
            if not pos:
                return False
            x, y = float(pos[0]), float(pos[1])
            for z in zones:
                if (abs(x - float(z.get("x", 0.0))) <= float(z.get("rx", 5.0))
                        and abs(y - float(z.get("y", 0.0))) <= float(z.get("ry", 4.0))):
                    return True
        except Exception:                              # noqa: BLE001
            return False
        return False

    def _tick_map_guard(self, now: float, frame) -> bool:
        """意外切图兜底。返回 True = 判定为"可能已换图"，调用方应跳过导航。

        判据（连续 2 次才动作，避免单帧抖动）：
          1) 小地图矩形尺寸变化 > 2px
          2) 地图模板置信度骤降（st["map"] < 0.35，且比上一帧低 0.15 以上）
          3) 黄点纵向瞬移 > 12 canvas px（非空中/爬梯时）
        """
        try:
            # 1) 小地图尺寸
            sig = None
            pp = getattr(self, "ppoint", None)
            if pp is not None:
                try:
                    _r = pp.map_rect_info()
                    sig = (int(_r[2]), int(_r[3]))
                except Exception:                  # noqa: BLE001
                    sig = None
            base = getattr(self, "_map_guard_sig", None)
            if base is None and sig is not None:
                self._map_guard_sig = sig
                base = sig
            size_bad = bool(base and sig and (abs(sig[0] - base[0]) > 2
                                              or abs(sig[1] - base[1]) > 2))

            # 2) 地图置信度骤降
            sc = float((self.st or {}).get("map") or -1.0)
            conf_bad = bool(0.0 <= sc < 0.35)

            # 3) 黄点纵向瞬移
            dy_bad = False
            pos = (self.st or {}).get("wc") or getattr(self, "_dot_route", None)
            if pos:
                y = float(pos[1])
                prev = getattr(self, "_dot_prev_y", None)
                nav = getattr(self, "nav", None)
                airborne = bool(nav is not None and (
                    getattr(nav, "mid_air", False) or getattr(nav, "airborne", False)
                    or getattr(nav, "_climb_mounted", False)))
                if prev is not None and not airborne and abs(y - prev) > 12.0:
                    dy_bad = True
                self._dot_prev_y = y

            if size_bad or conf_bad or dy_bad:
                # 黄点纵向瞬移是"一次性事件"（第二帧垂直位移已恢复 0），不能等连续两帧
                self._map_guard_miss = int(getattr(self, "_map_guard_miss", 0)) + (
                    2 if dy_bad else 1)
            else:
                self._map_guard_miss = 0
            if int(getattr(self, "_map_guard_miss", 0)) < 2:
                return False

            # ---- 触发：松掉所有按键 + 冻结导航 ----
            self._map_guard_miss = 0
            try:
                if getattr(self, "prim", None) is not None:
                    self.prim.release_all()
                elif getattr(self, "inj", None) is not None:
                    self.inj.hard_release_all()
            except Exception:                      # noqa: BLE001
                pass
            self._nav_freeze_until = now + 6.0
            if now - float(getattr(self, "_map_guard_log_t", 0.0) or 0.0) > 20.0:
                self._map_guard_log_t = now
                why = []
                if size_bad:
                    why.append(f"小地图尺寸 {base}->{sig}")
                if conf_bad:
                    why.append(f"地图置信度 {sc:.2f}")
                if dy_bad:
                    why.append("黄点纵向瞬移>12px")
                print(f"[guard] 疑似被传送到其它地图（{' / '.join(why)}）"
                      f" -> 已松开所有按键, 冻结导航 6s（可能是隐藏传送门）")
            return True
        except Exception:                          # noqa: BLE001
            return False

    def _tick_disconnect(self, frame, now: float):
        """委托 reconnect.tick（Step 8b；掉线三层检测状态机已搬出）。"""
        from farm.reconnect import tick as _impl
        return _impl(self, frame, now)


    def _grab_frame(self):
        """取一帧最新画面 (闭环点击用; 采集线程在跑, 不阻塞)"""
        try:
            f, _i, _t = self.cap.latest()
            return f
        except Exception:  # noqa: BLE001
            return None

    def _grab_frame_fresh(self, timeout: float = 1.2):
        """取一帧**新的**画面 (等采集序号 seq 变化)。

        为什么要等: 闭环靠"两帧差异"找光标, 两次拿到同一帧 -> 差异为空 -> 找不到。
        采集卡重开/掉流期间会等一会儿 (最多 timeout)。
        """
        try:
            _f0, _s0, _t0 = self.cap.latest()
        except Exception:  # noqa: BLE001
            return None
        _deadline = time.monotonic() + max(0.05, timeout)
        while time.monotonic() < _deadline:
            try:
                f, s, _t = self.cap.latest()
            except Exception:  # noqa: BLE001
                return None
            if f is not None and s != _s0:
                return f
            time.sleep(0.03)
        return None

    def _slow_slam(self) -> None:
        """慢速多次撞左上角, 把光标钉在 (0,0) —— 绝对定位的原点。

        ⚠ **必须慢发**: 快速连发 (20ms 间隔 ×4) 会被盒子丢掉 -> 光标停在原地
        (实测停在 (960,12), 于是后面所有开环定位全歪)。实测 8~10 次、间隔 150ms
        才稳 (撞完光标正好在 (0,0), 之后一次相对移动就是 1:1)。
        """
        for _ in range(8):
            self.inj.move_rel(-9999, -9999)
            time.sleep(0.15)
        time.sleep(0.15)

    def _click_precise(self, x: float, y: float) -> bool:
        from farm.login_flow import click_precise as _impl
        return _impl(self, x, y)


    def _click_verified(self, x: float, y: float, label: str = "") -> bool:
        from farm.login_flow import click_verified as _impl
        return _impl(self, x, y, label)


    def _conn_btn_here(self, frame) -> bool:
        """委托 reconnect.conn_btn_here（Step 8a，只读）。"""
        from farm.reconnect import conn_btn_here as _impl
        return _impl(self, frame)


    def _find_connect_btn(self, frame):
        """委托 reconnect.find_connect_btn（Step 8a，只读）。"""
        from farm.reconnect import find_connect_btn as _impl
        return _impl(self, frame)


    def _login_advance(self, frame, now: float):
        from farm.login_flow import login_advance as _impl
        return _impl(self, frame, now)


    def _click_confirm(self, frame, now: float):
        from farm.login_flow import click_confirm as _impl
        return _impl(self, frame, now)



    # ---- 自动拾取 ----
    def _tick_auto_pickup(self, now: float) -> None:
        """自动拾取 (开关 = UI「自动拾取」勾选; 键位 = keybinds 的 pickup)。

        mode=tap (默认): 每隔 tap_every_s 区间里的**随机**时长点按一次拾取键。
        mode=hold (KING 原版): 长按拾取键由游戏连捡。

        【2026-10-15 用户实测】这个游戏的拾取键**不打断攻击/移动/跳跃**等任何按键 ->
        不再因为"绳梯/起跳/下落/停步打"而跳过或松开。只在两种"注入级"情况下停:
        暂停 (holds.is_paused) 与 门禁失配 (地图不匹配 -> 全局暂停注入)。
        hold 模式保留 pickup.release_on_monster 开关 (默认关): 想"有怪就松手"可开。
        """
        if not self._feat.get("pickup", False):
            if self._pickup_on:
                self.prim.pickup_hold(False)
                self._pickup_on = False
            self._next_pick = 0.0
            return
        _blocked = (self.holds.is_paused()
                    or not bool(self.st.get("gate", False)))
        if self.pickup_mode == "hold":
            _mob = (self.pickup_release_on_mob and self._frame is not None
                    and self.combat.mob_near(self._frame))
            want = not (_blocked or _mob)
            if want != self._pickup_on:
                self._pickup_on = want
                self.prim.pickup_hold(want)
                if want and not self._pickup_logged:
                    self._pickup_logged = True
                    print("[pick] 自动拾取: 长按拾取键 (只在暂停/门禁失配时松开)")
            if not want:
                self._pickup_logged = False
            return
        # ---- tap 模式: 随机频率点按 ----
        self._pickup_on = not _blocked
        if _blocked:
            self._next_pick = now + 0.05        # 解除后别立刻连点
            return
        if now < self._next_pick:
            return
        lo, hi = self.pickup_tap_every
        self._next_pick = now + self.rng.uniform(lo, hi)
        self.prim.key_tap("pickup", self.rng.uniform(60.0, 110.0))
        if not self._pickup_logged:
            self._pickup_logged = True
            print(f"[pick] 自动拾取: 每 {lo:.2f}~{hi:.2f}s 随机点按拾取键 "
                  f"(拾取键不打断攻击/移动/跳跃; 只在暂停/门禁失配时停)")

    def close(self) -> None:
        """停机收尾: 攻击线程 + 怪物扫描线程。

        不关扫描线程 = 每次"启动挂机"都多一个 30Hz 全图匹配线程 (实测最后
        4 个线程抢 CPU -> 主循环 2s/圈 -> 导航判卡/起跳不重试), 必须收干净。
        """
        try:
            self._atk_stop.set()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._dot_stop.set()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._pot_stop.set()
        except Exception:  # noqa: BLE001
            pass
        # V106: 拾取/加buff/掉线 三条线程也必须收干净 —— 不收就每次
        # "启动挂机"多叠一组, 20Hz 拾取线程叠三个就变成 60Hz 连点拾取键
        for _ev in ("_loot_stop", "_buff_stop", "_disc_stop", "_pet_stop",
                    "_mgw_stop"):
            try:
                getattr(self, _ev).set()
            except Exception:  # noqa: BLE001
                pass
        for _tn in ("_loot_thread", "_buff_thread", "_disc_thread",
                    "_pet_thread", "_mgw_thread"):
            _t = getattr(self, _tn, None)
            if _t is not None and _t.is_alive():
                _t.join(timeout=0.8)
        _pt = getattr(self, "_pot_thread", None)
        if _pt is not None and _pt.is_alive():
            _pt.join(timeout=1.0)
        _dt = getattr(self, "_dot_thread", None)
        if _dt is not None and _dt.is_alive():
            _dt.join(timeout=1.0)
        # 2026-10-24 审查修: 不 join 的话攻击线程可能还在注入, 而调用方紧接着
        # inj.close()/cap.stop() -> OSError / 物理按键残留 (新 Primitives 账本为空抬不起)
        _th = getattr(self, "_atk_thread", None)
        if _th is not None and _th.is_alive():
            _th.join(timeout=1.5)
        try:
            if self.combat is not None:
                self.combat.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.prim.walk_stop()       # 停机别把方向键按着不放
        except Exception:  # noqa: BLE001
            pass
        try:
            self.prim.pickup_hold(False)   # 停机松开拾取键
        except Exception:  # noqa: BLE001
            pass

    # ---- 喝药独立线程: 回血优先级最高 ----
    def _pot_alive(self) -> bool:
        th = getattr(self, "_pot_thread", None)
        return bool(th is not None and th.is_alive())

    # ---- V106: 拾取线程 ----
    def _loot_alive(self) -> bool:
        t = getattr(self, "_loot_thread", None)
        return bool(t is not None and t.is_alive())

    def _loot_loop(self):
        """20Hz: 自动拾取 (暂停/门禁/模式判定在 _tick_auto_pickup 内部)"""
        while not self._loot_stop.is_set():
            _pc0 = time.thread_time()
            try:
                with self._loot_lock:
                    self._tick_auto_pickup(time.monotonic())
            except Exception as e:  # noqa: BLE001 — 拾取线程绝不能挂掉
                print(f"[pick] 线程异常(已继续): {e!r}")
            
            try:
                from core.perfprobe import perf as _perf
                _perf.add("loot", time.thread_time() - _pc0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(self._loot_interval)

    # ---- V106: 加 buff 线程 ----
    def _buff_alive(self) -> bool:
        t = getattr(self, "_buff_thread", None)
        return bool(t is not None and t.is_alive())

    def _buff_slots(self):
        """-> [(key, interval_s)]: buff.slots 前 5 个非空槽 (兜底兼容旧 keys/cooldown)"""
        c = (getattr(self, "cfg", {}) or {}).get("buff") or {}
        raw = c.get("slots")
        pairs = []
        if isinstance(raw, list) and raw:
            for sl in raw[:5]:
                sl = sl or {}
                k = str(sl.get("key") or "").strip()
                if not k:
                    continue
                try:
                    iv = float(sl.get("interval_s", 60) or 60)
                except (TypeError, ValueError):
                    iv = 60.0
                pairs.append((k, max(1.0, iv)))
        else:                                  # 旧写法
            keys = c.get("keys") or []
            cds = c.get("cooldown") or []
            dflt = float(c.get("default_cooldown", 60) or 60)
            for n, k in enumerate(keys[:5]):
                k = str(k or "").strip()
                if not k:
                    continue
                try:
                    iv = float(cds[n]) if n < len(cds) else dflt
                except (TypeError, ValueError):
                    iv = dflt
                pairs.append((k, max(1.0, iv)))
        return pairs

    def _buff_hold_ms(self) -> float:
        c = (getattr(self, "cfg", {}) or {}).get("buff") or {}
        try:
            return max(100.0, min(5000.0, float(c.get("hold_ms", 1000) or 1000)))
        except (TypeError, ValueError):
            return 1000.0

    def _buff_loop(self):
        """自动 Buff: 5 个键各自间隔, **固定长按 1 秒** (暂停/门禁时不动)

        与旧版的区别: 旧版只 tap(<100ms), buff 技能要按住才生效;
        这里每个键独立计时 (slots[].interval_s), 一次只做一个 (长按会占用本线程 1 秒,
        不会在 1 秒内连按 5 个键把游戏指令丢掉)。
        """
        _due = {}
        while not self._buff_stop.is_set():
            _pc0 = time.thread_time()
            try:
                if (self._feat.get("buff", False)
                        and not self.holds.is_paused()
                        and (self.st or {}).get("gate")):
                    pairs = self._buff_slots()
                    if pairs:
                        now = time.monotonic()
                        hold = self._buff_hold_ms()
                        # 到期的键里挑"最久没按的"一个
                        ready = [(k, iv) for k, iv in pairs
                                 if now >= _due.get(k, 0.0)]
                        if ready:
                            ready.sort(key=lambda p: _due.get(p[0], 0.0))
                            key, iv = ready[0]
                            ok = self.prim.hold_key(key, hold)
                            _due[key] = time.monotonic() + iv
                            if ok:
                                self.stats["buff"] = self.stats.get("buff", 0) + 1
                                print(f"[buff] {key} 完成, 下一次 {iv:.0f}s 后")
            except Exception as e:  # noqa: BLE001 — buff 线程不许把挂机带崩
                print(f"[buff] 线程异常(已继续): {e!r}")
            try:
                from core.perfprobe import perf as _perf
                _perf.add("buff", time.thread_time() - _pc0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.2)

    # ---- 2026-11-23: 宠物自动喂食 ----
    def _pet_key(self):
        """喂食键: pet.key 优先, 空则用 keybinds.pet / keybinds.pet_food"""
        c = self._pet_cfg or {}
        k = str(c.get("key") or "").strip()
        if k:
            return k
        return "pet"

    def _pet_params(self):
        c = self._pet_cfg or {}
        try:
            hold = float(c.get("hold_ms", 120) or 120)
        except (TypeError, ValueError):
            hold = 120.0
        try:
            iv = float(c.get("interval_s", 300) or 300)
        except (TypeError, ValueError):
            iv = 300.0
        try:
            jit = float(c.get("jitter_s", 5) or 0)
        except (TypeError, ValueError):
            jit = 0.0
        return max(30.0, min(2000.0, hold)), max(5.0, iv), max(0.0, jit)

    def _pet_loop(self):
        """到点喂一次宠物: 只有 features.pet 开 + 门禁开 + 未暂停才按键

        间隔与按键时长都在 pet 段配置; 每轮重新读配置 -> 界面改完保存立即生效。
        """
        while not self._pet_stop.is_set():
            _pc0 = time.thread_time()
            try:
                self._pet_cfg = dict((getattr(self, "cfg", {}) or {}).get("pet") or {})
                hold, iv, jit = self._pet_params()
                if (self._feat.get("pet", False)
                        and not self.holds.is_paused()
                        and (self.st or {}).get("gate")):
                    now = time.monotonic()
                    if self._pet_next <= 0.0:
                        # 首次: 立刻喂一次 (开局就把宠物喂饱, 别等 5 分钟)
                        self._pet_next = now
                    if now >= self._pet_next:
                        key = self._pet_key()
                        ok = self.prim.key_tap(key, hold)
                        _wait = iv + (self.rng.uniform(-jit, jit) if jit > 0 else 0.0)
                        self._pet_next = now + max(5.0, _wait)
                        if ok:
                            self.stats["pet"] = self.stats.get("pet", 0) + 1
                            print(f"[pet] 喂食 {key} tap={hold:.0f}ms "
                                  f"下一次 {_wait:.0f}s 后")
                        else:
                            print(f"[pet] 喂食按键失败 (后端拒绝), {_wait:.0f}s 后重试")
            except Exception as e:  # noqa: BLE001 — 喂食线程绝不能把挂机带崩
                print(f"[pet] 线程异常(已继续): {e!r}")
            try:
                from core.perfprobe import perf as _perf
                _perf.add("pet", time.thread_time() - _pc0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.2)

    def _disc_cached_hit(self, frame):
        """拿线程算好的"掉线对话框是否出现"; 线程没起来 -> 当场算 (fallback)"""
        t = getattr(self, "_disc_thread", None)
        if t is None or not t.is_alive():
            return self.discdet.locate(frame) if self.discdet else None
        with self._disc_lock:
            cache = self._disc_cache
        return cache

    def _disc_loop(self):
        """4Hz: 在后台跑一次掉线对话框模板匹配, 结果缓存给主循环"""
        while not self._disc_stop.is_set():
            try:
                if (getattr(self, "_recon_on", False) and self.discdet is not None
                        and self._recon_stage is None):
                    frame = self.cap.latest()[0]
                    if frame is not None:
                        hit = self.discdet.locate(frame)
                        with self._disc_lock:
                            self._disc_cache = hit
                            self._disc_cache_t = time.monotonic()
                else:
                    with self._disc_lock:
                        self._disc_cache = None
            except Exception as e:  # noqa: BLE001
                print(f"[disc] 线程异常(已继续): {e!r}")
            time.sleep(self._disc_interval)

    def _pot_loop(self):
        """~50Hz: 只要血/蓝低于阈值就按药, 不受主循环速度/导航紧循环影响"""
        while not self._pot_stop.is_set():
            _pc0 = time.thread_time()
            try:
                if self._feat.get("potion", True) and not self.holds.is_paused() \
                        and (self.st or {}).get("gate"):
                    now = time.monotonic()
                    pot = self._try_potion("hp", self.st.get("hp"),
                                           self.hp_t, now)
                    if pot is None:
                        self._try_potion("mp", self.st.get("mp"),
                                         self.mp_t, now)
            except Exception as e:  # noqa: BLE001 — 喝药线程绝不能挂掉
                print(f"[pot] 线程异常(已继续): {e!r}")
            
            try:
                from core.perfprobe import perf as _perf
                _perf.add("pot", time.thread_time() - _pc0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(self._pot_interval)

    # ---- 攻击独立线程: ~20Hz 判怪是否进攻击框, 进框第一时间就打 ----
    def _attack_loop(self):
        while not self._atk_stop.is_set():
            _pc0 = time.thread_time()
            
            try:
                from core.perfprobe import perf as _perf
                _perf.add("attack", time.thread_time() - _pc0)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.033)               # ~30Hz（V4/05 30~50Hz 战斗循环）
            try:
                if not self._feat.get("attack", True):
                    continue
                if self.holds.is_paused() or not (self.st or {}).get("gate"):
                    continue        # 任一暂停来源活跃(门禁/夹怪/…) -> 不注入攻击
                if self._break_until and time.monotonic() < self._break_until:
                    continue
                frame = self.cap.latest()[0]
                if frame is None:
                    continue
                self._do_attack(time.monotonic(), frame)
            except OSError as e:
                # kmbox 已关 (停机竞态) 或掉线: 不再静默退出 —— 退出=攻击永久失效,
                # 主循环完全不知情 (界面还显示运行中)。交给主循环收口。
                self._atk_fatal = f"{e!r}"
                print(f"[atk] 攻击线程 OSError: {e!r} -> 通知主循环停机")
                return
            except Exception as e:  # noqa: BLE001
                self._atk_err = getattr(self, "_atk_err", 0) + 1
                if self._atk_err <= 3 or self._atk_err % 200 == 0:
                    print(f"[atk] 攻击线程异常(第{self._atk_err}次): {e!r}")
                if self._atk_err % 200 == 0:
                    time.sleep(0.5)     # 持续故障时退避, 别 20Hz 刷屏

    def _cf_log(self, msg: str) -> None:
        """安全日志：FarmLoop 本身没有 .log，优先挂到宿主给的输出上"""
        for name in ("log", "say", "info"):
            fn = getattr(self, name, None)
            if callable(fn):
                try:
                    fn(str(msg))
                    return
                except Exception:                      # noqa: BLE001
                    pass
        try:
            print(str(msg), flush=True)
        except Exception:                              # noqa: BLE001
            pass

    # ------------------------------------------------------------ 战斗优先 1+2+3
    def _mobs_alive(self, frame, now: float) -> dict:
        """还有没有"活着的怪"：攻击框内 or engage_range 内（去抖由调用方做）"""
        out = {"alive": False, "in_box": 0, "nearby": 0, "dist": -1.0}
        if self.combat is None:
            return out
        if frame is None and not getattr(self, "_frame", None):
            return out                     # 没有画面就无法判定交战框 -> 不占位
        snap = None
        try:
            snap = self.combat.perception_snapshot()
        except Exception:                          # noqa: BLE001
            snap = None
        if not snap:
            try:
                out["in_box"] = int(self.combat.n_mobs_in_range(frame))
            except Exception:                      # noqa: BLE001
                out["in_box"] = 0
            out["alive"] = out["in_box"] > 0
            return out
        # ★ 注意：snapshot["mobs"] 是"扫描区内全部检出"，不是攻击框！
        #   真正的交战框计数必须用 n_mobs_in_range()（MIMI 矩形 ±320×±120）
        try:
            out["in_box"] = int(self.combat.n_mobs_in_range(frame))
        except Exception:                          # noqa: BLE001
            out["in_box"] = 0
        engage = float(getattr(self.combat, "engage", 0.0) or 0.0)
        band = float(getattr(self.combat, "band_y", 80.0) or 80.0)
        try:
            cx, cy = self.combat.ref_pt(frame)
        except Exception:                          # noqa: BLE001
            cx = cy = None
        if (cx is None or engage <= 0) and len(snap.get("mobs_all") or []) > out["in_box"]:
            # 没有画面/没有参照点时：其他已检测到的怪也按"附近"处理（宁可多打不打空）
            out["nearby"] = len(snap.get("mobs_all") or []) - out["in_box"]
        if cx is not None and engage > 0:
            best = -1.0
            for m in (snap.get("mobs_all") or []):
                try:
                    mx, my = self.combat._c(m)
                except Exception:                  # noqa: BLE001
                    continue
                if abs(my - cy) > (band if band > 0 else 80):
                    continue
                d = abs(mx - cx)
                if d <= engage:
                    out["nearby"] += 1
                    if best < 0 or d < best:
                        best = d
            out["dist"] = best
        # ★ 只认"攻击框内"（用户语义：攻击范围内有怪才打，没怪就走）
        # nearby(engage_range 内的远怪) 只用于日志/诊断，不占位寻路
        out["alive"] = bool(out["in_box"] > 0)
        return out

    def _hold(self):
        """懒加载 HoldPolicy（Step 6: 停步打冻结/清怪等待已搬出 loop）。"""
        h = getattr(self, "_hold_policy", None)
        if h is not None:
            return h
        from combat.hold_policy import HoldPolicy
        h = HoldPolicy(
            mobs_alive_fn=self._mobs_alive,
            cf_log=self._cf_log,
            frame_fn=lambda: getattr(self, "_frame", None),
            hp_fn=lambda: (self.st or {}).get("hp"),
            combat_first=bool(getattr(self, "combat_first", True)),
            confirm_kill_frames=int(getattr(self, "confirm_kill_frames", 2) or 2),
            max_fight_hold_s=float(getattr(self, "max_fight_hold_s", 20.0) or 0.0),
            fight_cooldown_s=float(getattr(self, "fight_cooldown_s", 3.0) or 0.0),
            clear_wait_s=float(getattr(self, "clear_wait_s", 3.0) or 0.0),
            clear_max_wait_s=float(getattr(self, "clear_max_wait_s", 60.0) or 0.0),
            no_dps_release_s=float(getattr(self, "no_dps_release_s", 15.0) or 0.0),
        )
        self._hold_policy = h
        return h

    def _fight_hold(self, now: float, frame) -> bool:
        """委托 HoldPolicy.fight_hold（Step 6）；只镜像 loop 需读的 fight_until。"""
        h = self._hold()
        ok = h.fight_hold(now, frame)
        self._fight_until = h.fight_until
        return ok
    def _nav_no_attack(self) -> bool:
        from combat.gates import nav_no_attack as _impl
        return _impl(self)


    def _nav_climbing(self) -> bool:
        """正在爬梯 (phase=CLIMB 或爬梯键按着) —— 此时不许任何"战斗压制导航"生效"""
        if getattr(self.prim, "held_climb", None) is not None:
            return True
        if self.nav is None:
            return False
        return str(getattr(self.nav, "state", "")).upper() == "LADDER"

    def _nav_drop_critical(self) -> bool:
        """下跳关键瞬间（走出边缘/起跳宽限）: 攻击禁刀，导航也不能被战斗 hold 暂停。"""
        nav = getattr(self, "nav", None)
        try:
            return bool(nav is not None and getattr(nav, "drop_critical", False))
        except Exception:                          # noqa: BLE001
            return False

    def _nav_transition_priority(self) -> bool:
        """爬梯/起跳/下跳/落地等待/出边缘段: 导航优先，战斗 hold 不得暂停。"""
        if self._nav_climbing():
            return True
        nav = getattr(self, "nav", None)
        if nav is None:
            return False
        try:
            return bool(self._nav_drop_critical()
                        or getattr(nav, "mid_air", False)
                        or getattr(nav, "ground_edge_move", False))
        except Exception:                          # noqa: BLE001
            return False

    def _mark_nav_combat_hold(self, now: float) -> None:
        """战斗 hold/停步打会跳过 nav.tick: 先把 combat_hold_until 推后，
        恢复后卡死窗口才不会把战斗停顿算成"没动"。过渡优先段不推。"""
        nav = getattr(self, "nav", None)
        if nav is None or self._nav_transition_priority():
            return
        if (self.combat.owns_movement
                or now < float(self._fight_until or 0.0)
                or now < float(self._stand_until or 0.0)):
            nav.combat_hold_until = max(
                float(getattr(nav, "combat_hold_until", 0.0) or 0.0),
                now + 0.35)

    def _route_nav_allowed(self, now: float, stand_farm: bool = False) -> bool:
        """路线导航本拍是否可跑：爬梯/下跳关键段不被战斗 hold 暂停。"""
        nav = getattr(self, "nav", None)
        if nav is None or not self._feat.get("walk", True) or stand_farm:
            return False
        prio = self._nav_transition_priority()
        if not (prio or (now >= self._fight_until and now >= self._stand_until)):
            return False
        if not (prio or self._nav_can_move(now)):
            return False
        if (not prio and self._feat.get("attack", True)
                and self.monster_clear
                and nav.clear_before_action
                and self.combat.mob_near(self._frame)
                and self._clear_wait_ok(now)):
            return False
        return True

    def _priority_attack_pending(self) -> bool:
        """V4/05 P3: 运动 tight loop 里的攻击优先检查器（只读）。"""
        try:
            if not (getattr(self, "_feat", None) or {}).get("attack", True):
                return False
            holds = getattr(self, "holds", None)
            if holds is not None and holds.is_paused():
                return False
            if self._nav_no_attack():
                return False
            nav = getattr(self, "nav", None)
            if nav is not None:
                if (getattr(nav, "mid_air", False)
                        or getattr(nav, "drop_critical", False)):
                    return False
            _now = time.monotonic()
            if self._turn_guard_active(_now):
                return False
            try:
                if self._nav_combat_suppressed(_now, has_mobs=True):
                    return False
            except Exception:                  # noqa: BLE001
                pass
            _dl = getattr(self, "_deadlines", None) or {}
            if _now < float(_dl.get("atk", 0.0) or 0.0):
                return False              # 攻击冷却未到 -> 不打断走路
            frame = getattr(self, "_frame", None)
            if frame is None:
                return False
            ts = self.combat.target_snapshot()
            if not ts.get("actionable"):
                return False
            target = ts.get("target")
            if target is None:
                return False
            return bool(self.combat.in_attack_box(
                target, frame, self._get_facing()))
        except Exception:                          # noqa: BLE001
            return False

    def _clear_wait_ok(self, now) -> bool:
        """委托 HoldPolicy.clear_wait_ok（Step 6）。"""
        h = self._hold()
        return h.clear_wait_ok(now)
    def _check_bgr_once(self, frame) -> None:
        """第一帧做一次通道顺序体检 (BGR vs RGB) —— 只做一次, 开销可忽略"""
        if getattr(self, "_bgr_checked", False) or frame is None:
            return
        self._bgr_checked = True
        try:
            from vision.extractor import check_bgr_order
            # 锚点在 Decision 里 (FarmLoop 没有 self.anchor): 以前拿不到就按
            # (0,0) 采样 -> 采到桌面左上角, 永远"BGR 正常"的假结论
            try:
                _wx, _wy = int(self.dec.box[0]), int(self.dec.box[1])
            except (AttributeError, TypeError, IndexError):
                print("[capture] 色彩空间自检: 锚点未定位, 跳过")
                return
            warn = check_bgr_order(frame, _wx, _wy)
        except Exception:  # noqa: BLE001
            warn = ""
        if warn:
            print(f"[capture] ⚠ {warn}")
        else:
            print("[capture] 色彩空间自检: BGR 正常 (血条为红色)")

    def _nav_combat_suppressed(self, now, has_mobs: bool = False) -> bool:
        from combat.gates import nav_combat_suppressed as _impl
        return _impl(self, now, has_mobs)


    # ------------------------------------------------------------ 出刀许可(Step 5)
    def _attack_decide(self, now: float, nav_block: bool = False, suppressed: bool = False):
        from combat.attacker import attack_decide as _impl
        return _impl(self, now, nav_block, suppressed)


    def _do_attack(self, now, frame):
        from combat.attacker import do_attack as _impl
        return _impl(self, now, frame)


    def _combat_hold(self, now: float, seconds: float,
                     allow_stop: bool = True) -> None:
        from combat.attacker import combat_hold as _impl
        return _impl(self, now, seconds, allow_stop)


    def _aoe_due(self, now: float, n_in_range) -> bool:
        from combat.attacker import aoe_due as _impl
        return _impl(self, now, n_in_range)


    def _face_gate(self, now: float, facing: str, dx: float,
                   direction: str) -> bool:
        from combat.face import face_gate as _impl
        return _impl(self, now, facing, dx, direction)


    def _attack_target(self, now: float, frame, allow_reverse: bool,
                       target=None) -> bool:
        from combat.attacker import attack_target as _impl
        return _impl(self, now, frame, allow_reverse, target)



    def stats_snapshot(self):
        """给 UI 用的统计快照 (无 tracker 时 None)"""
        try:
            return self.stats_tracker.snapshot() if getattr(
                self, "stats_tracker", None) else None
        except Exception:  # noqa: BLE001
            return None

    def stats_save(self):
        """会话结束落盘 -> logs/stats_sessions.jsonl"""
        try:
            if getattr(self, "stats_tracker", None) is not None:
                return self.stats_tracker.save(".")
        except Exception:  # noqa: BLE001
            pass
        return ""

    @property
    def summary(self) -> str:
        d = self.stats
        _x = ""
        try:
            sn = self.stats_snapshot()
            if sn:
                _eh = (f"{sn['exp_per_hour'] * 100:.0f}%/h"
                       if sn.get("exp_per_hour") else "-")
                _cov = ("-" if sn.get("coverage") is None
                        else f"{sn['coverage']:.0%}")
                _x = (f" exp={_eh} lv={sn.get('level')}"
                      f" pot={sn.get('pot_hp')}+{sn.get('pot_mp')}"
                      f" pick={sn.get('pick')} cov={_cov}")
        except Exception:  # noqa: BLE001
            _x = ""
        return (f"atk={d['atk']} aoe={d.get('aoe', 0)} jump={d['jump']} walk={d['walk']} "
                f"hp_pot={d['hp_pot']} mp_pot={d['mp_pot']} break={d['break']} "
                f"turn={d['turn']} gate_skipped={self.prim.ops_skipped}{_x}")

    # ---- 简易巡逻 (对齐 Mdd): 走到屏幕边缘掉头; 只靠角色屏幕位置; 卡住->反方向跳 ----
    # ------------------------------------------------------------------ 颜色线
    def _assemble_colorline(self):
        """nav.mode=colorline 时, 用 route.json 自动生成颜色线路线图"""
        try:
            import os as _os
            from nav.colorline import ColorLineNav, load_or_build
            rm = self.route_map
            if rm is None:
                return None
            cache = _os.path.join("routes", f"_colorline_{rm.name}.png")
            img = load_or_build(rm, cache)
            nav = ColorLineNav(
                img,
                search_range=int(self.cfg_nav.get("search_range", 10)),
                rescue_range=int(self.cfg_nav.get("rescue_range", 40)),
            )
            print(f"[colorline] 已启用颜色线导航 (图 {cache})")
            return nav
        except Exception as e:  # noqa: BLE001 — 颜色线只是实验通道, 失败就回平台导航
            print(f"[colorline] 装配失败, 回退平台导航: {e!r}")
            return None

    def _colorline_tick(self, now):
        """按颜色线走: 1 帧一次决策 (调用方已保证不在打怪/爬梯冲突窗口)"""
        d = self._dot_route
        if not d:
            return False
        c = self.cl.step(d[0], d[1])
        if c is None:
            # 附近没有任何路线颜色 -> 松开方向, 等下一帧 (别乱走)
            try:
                self.prim.release_direction()
            except Exception:  # noqa: BLE001
                pass
            return False
        act = c.get("action") or ""
        if act == "stop":
            try:
                self.prim.release_direction()
            except Exception:  # noqa: BLE001
                pass
            return True
        if c["dx"] > 0:
            self.prim.walk_start("right")
        elif c["dx"] < 0:
            self.prim.walk_start("left")
        if c["dy"] < 0:
            self.prim.climb_start("up")
        elif c["dy"] > 0:
            if act == "jump":
                self.prim.down_jump()
            else:
                self.prim.climb_start("down")
        elif act == "jump":
            self.prim.jump()
        if c.get("rescue"):
            # 被撞飞后靠 rescue_range 找回: 记一笔, 方便实机看日志
            self._cl_rescue_n = getattr(self, "_cl_rescue_n", 0) + 1
            if self._cl_rescue_n <= 5 or self._cl_rescue_n % 50 == 0:
                print(f"[colorline] 脱线 {c['dist']:.0f}px -> 按 {c['color']} 找回 "
                      f"(第{self._cl_rescue_n}次)")
        return True

    # ---- 看门狗: 屏幕位移卡死超时 -> 随机动作 (借鉴 is_player_stuck) ----
    def _watchdog(self, now) -> bool:
        if self._frame is None:
            return False
        # 路线模式已有导航自己的卡死恢复/解卡跳；旧的随机跳+随机走是legacy
        # 兜底，继续并行只会和导航/攻击抢方向键 (表现为动一下停一下)。
        if getattr(self, "nav", None) is not None:
            self._wd_ref = None
            return False
        if self._turn_guard_active(now):
            self._wd_ref = None
            return False
        if self.combat.owns_movement:
            self._wd_ref = None
            return False
        # 导航正在跳/爬(空中段): 随机跳+随机走会松开导航按住的方向键, 把跳一半的
        # 起跳打断 -> 落回原平台 (上跳失败). 空中段交给导航自己的超时收口。
        if self.nav is not None and self.nav.mid_air:
            self._wd_ref = None
            return False
        # 刚攻击过: 角色被攻击动作定住是正常现象, 别乱插随机跳+随机走
        if now - getattr(self, "_last_atk_t", 0.0) < 1.2:
            self._wd_ref = None
            return False
        if now < self._wd_until:
            return True
        x, y = self.combat.ref_pt(self._frame)
        if self._wd_ref is None:
            self._wd_ref = (x, y, now)
            return False
        rx, ry, rt = self._wd_ref
        if abs(x - rx) + abs(y - ry) > self.wd_range:
            self._wd_ref = (x, y, now)
            return False
        if now - rt > self.wd_timeout:
            self._wd_ref = (x, y, now)
            self.stats["unstuck"] = self.stats.get("unstuck", 0) + 1
            try:
                from core.winfocus import foreground_title, ensure_game_foreground
                _fgt = foreground_title()
            except Exception:                  # noqa: BLE001
                _fgt = ""
            try:
                _wc = self.cfg.get("window") or {}
                if bool(_wc.get("auto_focus_game", False)):
                    _kws = _wc.get("game_title_keywords") or [
                        "冒险岛", "MapleStory", "怀旧服"]
                    _fg2, _found, _sw = ensure_game_foreground(_kws)
                    if _sw:
                        print(f"[focus] 输入停滞且需要本机聚焦 -> 已切回: {_fg2!r}")
                        _fgt = _fg2
            except Exception:                  # noqa: BLE001
                pass
            print(f"[watchdog] 原地 {self.wd_timeout:.0f}s -> 随机动作破解 "
                  f"(本机前台={_fgt!r}; 双机可忽略，持续不动请查游戏机焦点/KMBox)")
            try:
                self.prim.release_direction()   # 先松方向: 挂绳时按着方向+跳可能不脱绳
                if getattr(self.prim, "held_climb", None) is not None:
                    self.prim.climb_stop()
            except Exception:                  # noqa: BLE001
                pass
            self.prim.jump()
            _wd = self.rng.choice(["left", "right"])
            self.prim.walk(_wd, max(120.0, self.walk_ms / 2.0))
            self._set_facing(_wd)
            self._wd_until = now + 0.5
            return True
        return False
