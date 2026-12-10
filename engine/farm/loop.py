"""M4 挂机主循环: 视觉事件(门禁/喝药) x 宏定时器(走跳攻) x 随机化

单线程串行注入 -> 任何时刻最多一个键被按住, 杜绝组合键重叠
(Windows Ctrl+Alt+方向=旋转屏幕热键, 串行化从结构上排除该组合)

优先级: 喝药 > 休息 > 走 > 跳 > 攻击; 门禁/采集异常 -> 暂停注入
"""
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
from core.primitives import Primitives
from combat.controller import CombatController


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
        self._mobs_clear_n = 0
        self._dps_hp = None
        self._dps_t = 0.0
        self._clear_logged = False
        self.max_fight_hold_s = float(_rt_cfg.get("max_fight_hold_s", 20.0) or 0.0)
        self.fight_cooldown_s = float(_rt_cfg.get("fight_cooldown_s", 3.0) or 0.0)
        self._fight_t0 = 0.0
        self._fight_cool_until = 0.0
        self.transition_suppress_px = float(
            _rt_cfg.get("transition_suppress_px", 40.0) or 0.0)
        self.use_route_attack_range = bool(_rt_cfg.get("use_route_attack_range", True))
        self.use_route_minimap_rect = bool(_rt_cfg.get("use_route_minimap_rect", True))
        self.close_threat_px = float((cfg.get("mob") or {}).get("close_threat_px", 130) or 0)
        self._clear_t0 = 0.0
        self._clear_gave_up = False   # 本次过渡已放弃清怪(超时) -> 别再重新计时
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
        self.patrol_range = tuple(_pt.get("range") or [0.28, 0.72])
        self.patrol_turn_thres = int(_pt.get("turn_thres", 2))
        self.patrol_max_leg = float(_pt.get("max_leg_s", 6.0))
        self.patrol_stuck_s = float(_pt.get("stuck_s", 2.5))
        self.patrol_jump_every = _pt.get("jump_every_s")
        self._pt_dir = "left"
        self._pt_cnt = 0
        self._pt_ref = None
        self._pt_turn_t = 0.0
        self._pt_jump_t = 0.0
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
        # 先转身再打（怪在身后也先转身，且转身这一帧不出手）
        _mo_f = cfg.get("mob") or {}
        self.face_first = bool(_mo_f.get("face_first_attack", False))
        self.face_turn_ms = float(_mo_f.get("face_turn_ms", 140) or 140)
        self.face_settle_s = float(_mo_f.get("face_settle_ms", 90) or 0) / 1000.0
        self.face_first_dead_zone = float(
            _mo_f.get("face_first_dead_zone_px", 10) or 0)
        self._face_settle_until = 0.0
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
        self._frame = None
        self._facing_lock = threading.RLock()
        self._turn_guard_until = 0.0
        self._facing = "right"       # TODO: 初始朝向由名牌/面部锚点视觉确认 (M6c)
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
        if rt.get("enabled") and rt.get("file"):
            import os as _os
            from route import RouteMap
            _p = _os.path.join("routes", f"{rt['file']}.json")
            if _os.path.exists(_p):
                _m = RouteMap.load(_p)
                # 起跳/下跳自动补回程 (默认开): 用户只画"要跳上去"的方向也能整圈巡逻
                _m.params["auto_reverse"] = bool(rt.get("auto_reverse", True))
                if _m.base_image:
                    from core.imgio import imread_u
                    self.route_base = imread_u(
                        _os.path.join("routes", _m.base_image))
                if self.route_base is None:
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
        if self.route_map is None or self.route_base is None:
            return
        from vision.marker import align_base
        dx, dy, asc = align_base(hit.get("crop"), self.route_base)
        hit["asc"] = asc
        if asc < 0.6:
            return
        for c in hit["cands"]:                 # 兼容两类候选字段名
            if "cx" not in c:
                c["cx"] = c.get("x", 0.0)
                c["cy"] = c.get("y", 0.0)
        rmap, prev = self.route_map, self._dot
        base_y = self._base_yellow
        try:                       # 路线 x 范围 (给"出图候选"打罚分用)
            _xmin = min(float(p.x0) for p in rmap.platforms) - 8.0
            _xmax = max(float(p.x1) for p in rmap.platforms) + 8.0
        except (ValueError, AttributeError):
            _xmin = _xmax = None
        best = None
        best_all = None          # 忽略拉黑时的最优 (全部被拉黑就退回它, 别丢点)
        best_in = None           # 只含"在整张图 x 范围内"的候选
        _excl = getattr(self, "_dot_excl", None) or {}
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
        hit["route"] = (rr[0], rr[1], self._dot_plat_of(rr[0], rr[1]))

    def _dot_plat_of(self, rx, ry):
        """黄点 -> 平台归属（Step 7: 几何规则已搬到 farm/dot_track.assign_platform）。

        这里只维护 `_dot_plat`/`_dot_tier` 状态并转交计算；阈值与顺序完全未改。
        """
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

"""M4 挂机主循环: 视觉事件(门禁/喝药) x 宏定时器(走跳攻) x 随机化

单线程串行注入 -> 任何时刻最多一个键被按住, 杜绝组合键重叠
(Windows Ctrl+Alt+方向=旋转屏幕热键, 串行化从结构上排除该组合)

优先级: 喝药 > 休息 > 走 > 跳 > 攻击; 门禁/采集异常 -> 暂停注入
"""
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
from core.primitives import Primitives
from combat.controller import CombatController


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
        self._mobs_clear_n = 0
        self._dps_hp = None
        self._dps_t = 0.0
        self._clear_logged = False
        self.max_fight_hold_s = float(_rt_cfg.get("max_fight_hold_s", 20.0) or 0.0)
        self.fight_cooldown_s = float(_rt_cfg.get("fight_cooldown_s", 3.0) or 0.0)
        self._fight_t0 = 0.0
        self._fight_cool_until = 0.0
        self.transition_suppress_px = float(
            _rt_cfg.get("transition_suppress_px", 40.0) or 0.0)
        self.use_route_attack_range = bool(_rt_cfg.get("use_route_attack_range", True))
        self.use_route_minimap_rect = bool(_rt_cfg.get("use_route_minimap_rect", True))
        self.close_threat_px = float((cfg.get("mob") or {}).get("close_threat_px", 130) or 0)
        self._clear_t0 = 0.0
        self._clear_gave_up = False   # 本次过渡已放弃清怪(超时) -> 别再重新计时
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
        self.patrol_range = tuple(_pt.get("range") or [0.28, 0.72])
        self.patrol_turn_thres = int(_pt.get("turn_thres", 2))
        self.patrol_max_leg = float(_pt.get("max_leg_s", 6.0))
        self.patrol_stuck_s = float(_pt.get("stuck_s", 2.5))
        self.patrol_jump_every = _pt.get("jump_every_s")
        self._pt_dir = "left"
        self._pt_cnt = 0
        self._pt_ref = None
        self._pt_turn_t = 0.0
        self._pt_jump_t = 0.0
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
        # 先转身再打（怪在身后也先转身，且转身这一帧不出手）
        _mo_f = cfg.get("mob") or {}
        self.face_first = bool(_mo_f.get("face_first_attack", False))
        self.face_turn_ms = float(_mo_f.get("face_turn_ms", 140) or 140)
        self.face_settle_s = float(_mo_f.get("face_settle_ms", 90) or 0) / 1000.0
        self.face_first_dead_zone = float(
            _mo_f.get("face_first_dead_zone_px", 10) or 0)
        self._face_settle_until = 0.0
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
        self._frame = None
        self._facing_lock = threading.RLock()
        self._turn_guard_until = 0.0
        self._facing = "right"       # TODO: 初始朝向由名牌/面部锚点视觉确认 (M6c)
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
        if rt.get("enabled") and rt.get("file"):
            import os as _os
            from route import RouteMap
            _p = _os.path.join("routes", f"{rt['file']}.json")
            if _os.path.exists(_p):
                _m = RouteMap.load(_p)
                # 起跳/下跳自动补回程 (默认开): 用户只画"要跳上去"的方向也能整圈巡逻
                _m.params["auto_reverse"] = bool(rt.get("auto_reverse", True))
                if _m.base_image:
                    from core.imgio import imread_u
                    self.route_base = imread_u(
                        _os.path.join("routes", _m.base_image))
                if self.route_base is None:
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
        if self.route_map is None or self.route_base is None:
            return
        from vision.marker import align_base
        dx, dy, asc = align_base(hit.get("crop"), self.route_base)
        hit["asc"] = asc
        if asc < 0.6:
            return
        for c in hit["cands"]:                 # 兼容两类候选字段名
            if "cx" not in c:
                c["cx"] = c.get("x", 0.0)
                c["cy"] = c.get("y", 0.0)
        rmap, prev = self.route_map, self._dot
        base_y = self._base_yellow
        try:                       # 路线 x 范围 (给"出图候选"打罚分用)
            _xmin = min(float(p.x0) for p in rmap.platforms) - 8.0
            _xmax = max(float(p.x1) for p in rmap.platforms) + 8.0
        except (ValueError, AttributeError):
            _xmin = _xmax = None
        best = None
        best_all = None          # 忽略拉黑时的最优 (全部被拉黑就退回它, 别丢点)
        best_in = None           # 只含"在整张图 x 范围内"的候选
        _excl = getattr(self, "_dot_excl", None) or {}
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
        hit["route"] = (rr[0], rr[1], self._dot_plat_of(rr[0], rr[1]))

    def _note_dot_motion(self, now):
        """反馈式纠错: 按着方向黄点仍不动 -> 该候选是静态干扰(黄蘑菇), 临时拉黑。

        黄点识别在地图含黄蘑菇/黄花时, "最大面积/平台优先"可能锁到静止物上 ->
        黄点坐标恒不动 -> nav 误判「卡死」反复重按/跳。这里用"我们明明在按方向、
        黄点却不动"这一事实把该候选桶拉黑 3s (_pick_dot 跳过它), 逼它换下一个候选;
        真黄点会随角色移动 -> 桶不断变化 -> 不会被拉黑。拉黑到点会自然过期。
        """
        # 过期清理
        for k in [k for k, ex in self._dot_excl.items() if ex <= now]:
            del self._dot_excl[k]
        d = self._dot
        if d is None:
            return
        b = (round(d[0] / 6), round(d[1] / 6))
        lp = self._dot_lock_pos
        moved = (lp is None
                 or (d[0] - lp[0]) ** 2 + (d[1] - lp[1]) ** 2 > 9.0)
        if moved or self._dot_lock_bucket != b:
            self._dot_lock_pos = d
            self._dot_lock_bucket = b
            self._dot_lock_t = now
            return
        if (now - self._dot_lock_t >= 1.0 and self.nav is not None
                and self.nav.last_dir is not None and b not in self._dot_excl):
            # 还有别的候选可换才拉黑 (否则全黑 -> 反而无点可用)
            cands = (self._dot_hit or {}).get("cands") or []
            others = [c for c in cands
                      if (round(c.get("cx", c.get("x", 0)) / 6),
                          round(c.get("cy", c.get("y", 0)) / 6)) != b]
            # 黄点已贴平台 x 边缘 -> 走不动是"到边"正常, 不是静态干扰
            plat, rx = self._dot_plat, None
            if self._dot_route:
                rx = self._dot_route[0]
            at_edge = (plat is not None and rx is not None
                       and (abs(rx - plat.x0) <= 15
                            or abs(rx - plat.x1) <= 15))
            self._dot_lock_t = now
            if not others or at_edge:
                return
            self._dot_excl[b] = now + 3.0
            print(f"[dot] 候选({d[0]:.0f},{d[1]:.0f}) 按住"
                  f"{self.nav.last_dir}仍不动 — 疑似静态干扰(蘑菇), 临时换候选")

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
                            if not transit:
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

            # 不在"过渡前清怪"场景 -> 清等待计时 (下次过渡重新计时)
            if self.nav is None or not self.nav.clear_before_action:
                self._clear_t0 = 0.0
                self._clear_gave_up = False
            # ---- 战斗优先 (对齐麦嘟嘟 handle_combat_priority) ----            # 近身怪先打完再走: 否则"边走边打"被贴身追砍 -> 掉血、打断过渡动作。
            # 只压制导航, 不压制攻击 (攻击线程照常出手)。
            # 战斗优先（1+2+3）：活怪没清掉就一直占住寻路（原来只压 0.25s）
            if not self._fight_hold(now, self._frame):
                if (self.close_threat_px > 0 and self.nav is not None
                        and self._feat.get("attack", True)
                        and not self._nav_no_attack()
                        and not self.nav.clear_before_action):
                    _td = self.combat.target_delta(self._frame)
                    if _td is not None and abs(_td[0]) <= self.close_threat_px:
                        self._fight_until = max(self._fight_until, now + 0.25)

            # ---- 简易巡逻 (Mdd 式; 不依赖路线/小地图/跳跃) ----
            if self.nav is not None:
                # 2026-10-24 P1-7: 告诉导航这次没跑是不是真暂停 —— 门禁暂停才顺延
                # 计时; 单纯慢循环(>1.2s/tick)不许清超时与卡死窗口
                self.nav.paused_hint = bool(self.holds.is_paused()
                                            or not (self.st or {}).get("gate"))
            if (self.patrol_on and self._feat.get("walk", True) and not _sf
                    and now >= self._fight_until
                    and not self.combat.owns_movement
                    and not self._turn_guard_active(now)
                    and now >= self._stand_until):
                ok = self._patrol_tick(now, self._frame)
            # ---- 路线导航 (攻击优先: 攻击框内有怪 -> _fight_until 未到则暂停巡逻) ----
            # 例外: **正在爬梯时绝不能被战斗压制暂停** —— 爬梯靠 0.04s 轮询推进,
            # nav.tick 被跳过 = 到顶不判、不松键, 人就卡在梯子上不动。
            elif (self.nav is not None and self._feat.get("walk", True) and not _sf
                    and (self._nav_climbing()
                         or (now >= self._fight_until
                             and now >= self._stand_until))  # 左右夹怪: 原地打
                    and (self._nav_climbing() or self._nav_can_move(now))
                    and not (self._feat.get("attack", True)
                             and self.monster_clear
                             and self.nav.clear_before_action
                             and self.combat.mob_near(self._frame)
                             and self._clear_wait_ok(now))):
                if getattr(self.nav, "degraded_until", 0.0) > now:
                    # 路线某条边反复失败 -> 降级用简易巡逻兜底 (至少还在打怪, 不死循环)
                    ok = self._patrol_tick(now, self._frame)
                else:
                    _t_sec = time.monotonic()
                    # 战斗正在停步打/占移动权时, 告诉导航这段时间别判卡死
                    try:
                        _hold = max(float(self._stand_until or 0.0),
                                    (now + 0.25) if self.combat.owns_movement else 0.0)
                        if _hold > getattr(self.nav, "combat_hold_until", 0.0):
                            self.nav.combat_hold_until = _hold
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        if self.cl is not None:
                            ok = self._colorline_tick(now)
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
                    _prev_dir = self._get_facing()
                    self._set_facing(self.nav.last_dir)
                    # 导航真的改了朝向（下跳/走边缘/过渡动作）-> 未完成的攻击中间态作废，
                    # 否则朝向账本与实际朝向脱节，下一次出刀就不再转身
                    if (self.nav.last_dir != _prev_dir
                            and (getattr(self.nav, "ground_edge_move", False)
                                 or getattr(self.nav, "in_transition", False))):
                        self._face_settle_until = 0.0
                        self._stand_until = 0.0
                        self._hold_t = 0.0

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
        with self._dot_lock:
            return self._update_dot_locked(frame, hit)

    def _update_dot_locked(self, frame, hit):
        """黄点 -> 路线坐标/平台 (M6c 核心)。主循环与导航的走步紧循环共用。

        为什么要抽出来: 对齐 Mdd 的 _walk_to_x —— 他们 30ms 走一小步、**每步重新读
        小地图黄点**; 我们原来是"走一段 -> 等下一圈主循环(0.6s) -> 再走一步", 过冲了
        也要等半秒才知道 -> 过冲->回头->又过冲 = 用户说的"走路呆傻"。
        返回 (路线坐标 or None, 平台 or None); 中间量存 self._dot_hit/_dot_rx/_dot_ry/
        _dot_asc/_dot_route/_dot_plat 供日志与导航使用。
        """
        self._dot_n += 1
        _now = time.monotonic()
        if self._dot_t0 <= 0.0:
            self._dot_t0 = _now
        elif _now - self._dot_t0 >= 1.0:
            self.dot_hz = self._dot_n / (_now - self._dot_t0)
            self._dot_n = 0
            self._dot_t0 = _now
        pos, ok2 = self.ppoint.feed(hit)
        # --- 抗丢失 / 抗跳变 (2026-10-27) ---
        _now = time.monotonic()
        if ok2 and pos is not None:
            _hp = self._dot_hold
            _far = (_hp is not None
                    and (_now - self._dot_last_ok_t) <= _DOT_JUMP_GRACE_S
                    and ((pos[0] - _hp[0]) ** 2
                         + (pos[1] - _hp[1]) ** 2) ** 0.5 > _DOT_JUMP_PX)
            if _far:
                self._dot_jump_n += 1
                if self._dot_jump_n < _DOT_JUMP_N:
                    pos = _hp            # 当噪声: 沿用上次位置
                else:
                    self._dot_jump_n = 0
                    self._dot_hold = pos
                    self._dot_last_ok_t = _now
            else:
                self._dot_jump_n = 0
                self._dot_hold = pos
                self._dot_last_ok_t = _now
        elif self._dot_hold is not None:
            # 本帧没认出 (被挡住/门禁暂停): 短时间内沿用上次位置, 别报丢
            if (_now - self._dot_last_ok_t) <= _DOT_HOLD_S:
                pos, ok2 = self._dot_hold, True
            else:
                self._dot_jump_n = 0
        self._dot = pos if ok2 else None
        self._dot_hit = hit
        self._dot_rx = self._dot_ry = None
        self._dot_asc, self._dot_plat, self._dot_route = -1.0, None, None
        if self.route_map is None or self.patrol_on or self._dot is None:
            return self._dot_route, self._dot_plat   # 非路线模式: 不换算路线坐标
        # 路线模式: 没有内嵌坐标 -> 底图对齐(asc)换算; 对齐失败不可信 -> None
        rr = hit.get("route") if hit else None
        if rr is None:
            from vision.marker import align_base
            dx, dy, asc = align_base(hit.get("crop") if hit else None,
                                     self.route_base)
            self._dot_asc = asc
            if asc >= 0.6:
                rx = self._dot[0] - dx
                ry = self._dot[1] - dy
                rx, ry = self.route_map.to_route(rx, ry)
                rr = (rx, ry, self._dot_plat_of(rx, ry))
        else:
            self._dot_asc = hit.get("asc", -1.0) if hit else -1.0
        if rr is not None and self._dot_asc >= 0.6:
            rx, ry, plat = rr
            self._dot_rx, self._dot_ry = rx, ry
            # 原样位置: 离平台不清空 (nav 落地等待要用)
            self._dot_route = (rx, ry)
            _nav2 = getattr(self, "nav", None)
            _air2 = bool(_nav2 is not None and (getattr(_nav2, "mid_air", False)
                                                or getattr(_nav2, "airborne", False)))
            self._dot_plat = (getattr(self, "_dot_plat", None) or plat) if _air2 else plat
        return self._dot_route, self._dot_plat

    def _fresh_route_dot(self):
        """导航走步紧循环专用: 现读一帧 -> 黄点 -> 路线坐标/平台 (Mdd 同款每步重读)。
        拿不到新帧/锚点 -> 返回上次结果 (导航交回主循环等待)。"""
        with self._dot_lock:
            return self._fresh_route_dot_locked()

    def _fresh_route_dot_locked(self):
        try:
            frame, _, _ = self.cap.latest()
            if frame is None or self.dec.box is None:
                return self._dot_route, self._dot_plat
            hit = self.ppoint.locate(frame, self.dec)
            self._pick_dot(hit)
            return self._update_dot(frame, hit)
        except Exception:  # noqa: BLE001
            return self._dot_route, self._dot_plat

    def _dot_loop(self):
        """黄点独立刷新: 30Hz 读最新帧 -> 定位 -> 路线坐标/平台。

        以前只在主循环里更新, 主循环被导航走步/扫描拖到 1s/圈时, 黄点也跟着
        1s 才动一次 (用户: "黄点识别有点延迟, 频率也不够高")。
        """
        while not self._dot_stop.is_set():
            time.sleep(0.03)
            _c0 = time.thread_time()
            try:
                self._fresh_route_dot()
            except Exception:  # noqa: BLE001 — 诊断线程不许把挂机带崩
                pass
            try:
                from core.perfprobe import perf as _perf
                _perf.add("dot", time.thread_time() - _c0)
            except Exception:  # noqa: BLE001
                pass

    def _get_facing(self) -> str:
        with self._facing_lock:
            return self._facing

    def _set_facing(self, direction: str) -> None:
        if direction not in ("left", "right"):
            return
        with self._facing_lock:
            self._facing = direction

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
            return _gd(paused=bool(self.holds.is_paused()),
                       turn_guard_active=bool(self._turn_guard_active(now)),
                       wants_hold=bool(now < float(getattr(self, "_stand_until", 0.0) or 0.0)))
        except Exception:                              # noqa: BLE001
            return True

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
        nav_i = nav.intent()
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
    def _tick_disconnect(self, frame, now: float):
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
        if not getattr(self, "_recon_on", False) or self.discdet is None:
            return None
        # ---- 已在登录流程中 -> 推进步骤 (录制模式顺手存帧) ----
        if self._recon_stage is not None:
            return self._login_advance(frame, now)
        # ---- 层 0: 人**已经在登录界面** -> 直接走登录流程 (不等掉线对话框) ----
        # 场景: 挂机是"人已经掉线/已退回登录界面"之后才启动的, 或流程被打断 ->
        #       没有对话框可等, 光靠层1/层2 永远触发不了 (实测踩过)。
        # 判据很硬: 【连接】按钮模板可见 + HP 读不到 (不在游戏里) + 连续 3 次。
        #   有冷却(20s) -> 登录失败也不会疯狂乱点。
        if (self._rl_on and self._rl_conn_tpl is not None
                and self._rl_at_login and now >= getattr(self, "_login_auto_next", 0.0)):
            _hp0 = self.st.get("hp")
            if ((_hp0 is None or _hp0 <= self._rl_hp_back)
                    and self._conn_btn_here(frame)):
                self._login_auto_cnt = getattr(self, "_login_auto_cnt", 0) + 1
                if self._login_auto_cnt >= 3:
                    self._login_auto_cnt = 0
                    self._login_auto_next = now + 20.0
                    print("[reconnect] 发现【连接】按钮 (人已在登录界面, 没有掉线对话框) "
                          "-> 直接开始登录流程")
                    self.holds.pause("disconnect")
                    self.st["state"] = "DISCONNECT"
                    self._recon_stage = "click_connect"
                    self._recon_until = now
                    self._conn_tries = 0
                    self._conn_deadline = now + 12.0
                    self._ok_cnt = 0
                    return None
            else:
                self._login_auto_cnt = 0
        # ---- 层 1: 零成本信号 ----
        _s = self.st
        _cur = (_s.get("hp"), _s.get("mp"), _s.get("exp"))
        if self._recon_last is None or any(
                abs((a or 0.0) - (b or 0.0)) > 0.0005
                for a, b in zip(_cur, self._recon_last)):
            self._recon_last, self._recon_t = _cur, now
            return None
        if now - self._recon_t < self._recon_freeze_s:
            return None                       # 还没冻够 -> 正常游戏
        # ---- 层 2: 疑似了, 限流做模板确认 ----
        if now < self._recon_next:
            return None
        self._recon_next = now + self._recon_gap
        hit = self._disc_cached_hit(frame)
        if hit is None:
            if not self._recon_warned:
                self._recon_warned = True
                print(f"[reconnect] HP/MP/EXP 已 {now - self._recon_t:.0f}s 没动, "
                      f"但没认出掉线对话框 (可能是真没掉线)")
            return None
        # ---- 层 3: 确认掉线 ----
        print(f"[reconnect] 确认掉线! 对话框 @({hit['x']},{hit['y']}) "
              f"conf={hit['conf']:.2f} -> 暂停注入 + 按回车【确定】")
        self.holds.pause("disconnect")
        self.st["state"] = "DISCONNECT"
        self.inj.press_enter()
        self._recon_stage = "verify_confirm"
        self._recon_until = now + 1.2
        self._conn_tries = 0
        self._ok_cnt = 0
        return None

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
        """闭环点击: **慢速撞角定原点** -> 一次相对移动 (实测 1:1) -> 从画面核对光标
        位置 -> 有偏差就修正 -> 到位再点。

        历史坑: ①撞角快速连发会被丢命令 -> 原点不可知; ②差异里除光标还有场景动画块,
        光按"离期望近"会挑错。所以: 慢撞角 + 白箭头形状筛 + 离目标最近的候选。
        """
        _x, _y = int(x), int(y)
        # B 方案(用户选): **每步都重新撞角定原点** —— 绝对可靠。
        # 为什么不用"记账"(只撞一次, 之后相对移动): 实测大区点完之后实际光标位置和账本
        # 就对不上了 -> 后面每一步都歪 ("乱飞、到不了频道")。代价是每步多 ~1.2s 的撞角。
        if self._rl_home_each or not getattr(self.inj, "_abs_ok", False):
            self.inj.home_cursor()
        self.inj.abs_move_to(_x, _y)
        _done = False
        _seen = None
        if self._rl_cursor_fix:
            _prev = self._grab_frame_fresh()
            _last = (0, 0)
            for _it in range(max(1, self._rl_cursor_tries)):
                _now = self._grab_frame_fresh()
                if _now is None:
                    break
                _pos = cursor_at(_prev, _now, _last, expect=(_x, _y))
                if _pos is None:
                    break
                _seen = _pos
                _ex, _ey = _x - _pos[0], _y - _pos[1]
                print(f"[reconnect] 闭环第{_it + 1}次: 光标({_pos[0]},{_pos[1]}) "
                      f"误差({_ex:+d},{_ey:+d})")
                if abs(_ex) <= self._rl_cursor_tol and abs(_ey) <= self._rl_cursor_tol:
                    _done = True
                    break
                self.inj.move_rel(_ex, _ey)
                time.sleep(0.15)
                _prev, _last = _now, _pos
        if _seen is not None and not _done:
            print(f"[reconnect] 光标未收敛 -> 直接点 ({_x},{_y}) (最后看到 {_seen})")
        try:
            # 连点两下 (间隔 250ms): 第一下常被用来"聚焦/悬停"(游戏窗口未激活时点击
            # 只吃焦点不吃按钮), 第二下才真正激活。按久一点 (120ms) 也更稳。
            # ⚠ 点之前再多等一拍: 盒子/游戏把移动命令排队慢慢执行, 点击却立刻发 ->
            #   实测"光标还在路上就点了", 点到路过的频道1。
            time.sleep(self._rl_click_lead)
            self.inj.click_here(ms=120)
            time.sleep(0.25)
            return self.inj.click_here(ms=120)
        except Exception:  # noqa: BLE001
            return False

    def _click_verified(self, x: float, y: float, label: str = "") -> bool:
        """点一下; **画面没变**就换几个小偏移再点 (擦边补救)。

        为什么需要: 开环定位有 ~±33px 误差, 而「到选择的世界去」这类按钮只有
        185x24 —— 差 20px 就擦边点空 (实测踩过: 停在按钮下沿外 22px)。
        判据用"整屏变化像素数" (登录/选区界面本来就该有反应)。
        """
        _a = self._grab_frame_fresh()
        self._click_precise(x, y)
        time.sleep(self._rl_click_settle)
        _b = self._grab_frame_fresh()
        # 没有可比较的前后帧时不能证明"点空了"; 再按偏移盲点只会在采集异常时连点。
        # 精确点击已经连点两次用于激活窗口, 这里直接放行。
        if _a is None or _b is None:
            return True
        if _changed(_a, _b):
            return True
        for _dx, _dy in ((0, -22), (0, 22), (-24, 0), (24, 0), (0, -40), (0, 40)):
            print(f"[reconnect] {label}点完画面没变 -> 偏移({_dx:+d},{_dy:+d})再点")
            self._click_precise(x + _dx, y + _dy)
            time.sleep(self._rl_click_settle)
            _c = self._grab_frame_fresh()
            if _changed(_b, _c):
                return True
            _b = _c
        print(f"[reconnect] {label}试了多个偏移画面都没变 -> 放弃这一步")
        return False

    def _conn_btn_here(self, frame) -> bool:
        """登录界面的【连接】按钮**还在不在** (有模板才判得了; 没模板 -> False)。

        用途: 点完【连接】后验证"到底点动了没有" —— 模板还在=没点动(再点/继续等),
        模板消失=真的进下一屏了。没模板就只能盲点 connect_tries 次。
        """
        if frame is None or self._rl_conn_tpl is None:
            return False
        try:
            import cv2 as _cv
            t = self._rl_conn_tpl
            th, tw = t.shape[:2]
            if frame.shape[0] < th or frame.shape[1] < tw:
                return False
            r = _cv.matchTemplate(frame, t, _cv.TM_CCOEFF_NORMED)
            return float(_cv.minMaxLoc(r)[1]) >= self._rl_conn_thr
        except Exception:  # noqa: BLE001
            return False

    def _find_connect_btn(self, frame):
        """定位登录界面的【连接】按钮 -> (x, y) | None。

        有模板就模板匹配 (游戏窗口挪了也能找到); 没命中或没模板 -> 用配置坐标兜底。
        坐标 = 采集卡画面坐标 = 桌面坐标 (1920x1080 对齐), 可直接 click_at。
        """
        if frame is not None and self._rl_conn_tpl is not None:
            try:
                import cv2 as _cv
                t = self._rl_conn_tpl
                th, tw = t.shape[:2]
                if frame.shape[0] >= th and frame.shape[1] >= tw:
                    r = _cv.matchTemplate(frame, t, _cv.TM_CCOEFF_NORMED)
                    _, mx, _, loc = _cv.minMaxLoc(r)
                    if mx >= self._rl_conn_thr:
                        return (int(loc[0] + tw // 2), int(loc[1] + th // 2))
            except Exception:  # noqa: BLE001
                pass
        return self._rl_conn_xy

    def _login_advance(self, frame, now: float):
        """登录流程状态机 (掉线确认 -> 点【连接】 -> 选大区/频道/角色 -> 等游戏回来 -> 自动恢复)

        不打字: 账号密码由游戏内「自动登录」负责。"""
        st = self._recon_stage
        # 录制模式: 每 0.5s 存一帧 (我用来校准 大区/频道/角色 各步)
        if self._rl_record and frame is not None and now - self._rl_rec_t >= 0.5:
            self._rl_rec_t = now
            try:
                import os as _os
                _d = "frames/login_steps"
                _os.makedirs(_d, exist_ok=True)
                import cv2 as _cv
                _i = self._rl_rec_n
                self._rl_rec_n += 1
                if _i < 60:                       # 最多录 30s, 免得塞满
                    _cv.imwrite(_os.path.join(_d, f"step_{_i:02d}_{st}.png"), frame)
            except Exception:  # noqa: BLE001
                pass

        if st in ("verify_confirm", "verify_confirm2"):
            if now < self._recon_until:
                return None
            if self.discdet.locate(frame) is not None:
                if st == "verify_confirm":
                    return self._click_confirm(frame, now)   # 回车不行 -> 点鼠标兜底
                # 点了鼠标对话框还在 -> 交还给人
                print("[reconnect] 对话框没消失 (可能画面已是登录界面/别的图) — 交还给人")
                self.holds.resume("disconnect")
                self._recon_stage = None
                return None
            if self._rl_on:
                _has_conn = bool(self._rl_conn_xy) or (self._rl_conn_tpl is not None)
                self._recon_stage = "click_connect" if _has_conn else "typing"
                self._recon_until = now + max(0.5, self._rl_pwd_delay)
                self._conn_tries = 0
                # 有模板时最多等 12s 让【连接】按钮出现 (登录界面出得慢/自动登录还在跑)
                self._conn_deadline = now + 12.0
                print(f"[reconnect] 已过【确定】-> 等登录界面就绪 "
                      f"({self._rl_pwd_delay:.1f}s; 账号密码由游戏内「自动登录」负责)"
                      + ("，然后点【连接】" if _has_conn else ""))
                return None
            print("[reconnect] 对话框已消失 -> 自动重连未开启, 请手动完成登录后 "
                  "重新启动挂机")
            self.holds.resume("disconnect")
            self._recon_stage = None
            return None

        if st == "click_connect":
            if now < self._recon_until:
                return None                        # 等登录界面(木牌)出来
            _tries = getattr(self, "_conn_tries", 0)
            _tpl = self._rl_conn_tpl is not None
            # (1) 还没点过 & 有模板但按钮还没出现 -> 再等等 (别乱点)
            if _tries == 0 and _tpl and not self._conn_btn_here(frame):
                if now < getattr(self, "_conn_deadline", 0.0):
                    return None
            # (2) 点过了 -> 看按钮还在不在: 消失=进下一屏; 还在=没点动 -> 重试
            if _tries > 0:
                _gone = _tpl and not self._conn_btn_here(frame)
                if _gone or _tries >= len(self._conn_plan):
                    print("[reconnect] 【连接】按钮已消失 -> 进下一屏了" if _gone else
                          f"[reconnect] 【连接】试了 {_tries} 种按法仍在 -> 不再试, 继续下一步")
                    self._recon_stage = "typing"
                    self._recon_until = now + max(1.0, self._rl_step_wait)
                    return None
            _how = self._conn_plan[_tries]
            if _how == "click":
                pos = self._find_connect_btn(frame)
                if pos is None:
                    print("[reconnect] 没定位到【连接】按钮 (模板没命中且没配坐标) -> 跳过这一步")
                    self._recon_stage = "typing"
                    self._recon_until = now + max(1.0, self._rl_step_wait)
                    return None
                _src = "模板" if self._conn_btn_here(frame) else "坐标"
                print(f"[reconnect] 点【连接】({_src}) @({pos[0]},{pos[1]}) "
                      f"第{_tries + 1}/{len(self._conn_plan)}次")
                try:
                    self._click_precise(pos[0], pos[1])
                except Exception:  # noqa: BLE001
                    pass
            elif _how == "enter":
                print(f"[reconnect] 【连接】改用键盘: 按回车 "
                      f"第{_tries + 1}/{len(self._conn_plan)}次")
                try:
                    self.inj.press_enter()
                except Exception:  # noqa: BLE001
                    pass
            else:                                   # tab_enter
                print(f"[reconnect] 【连接】改用键盘: Tab 聚焦 + 回车 "
                      f"第{_tries + 1}/{len(self._conn_plan)}次")
                try:
                    self.inj.press_tab()
                    time.sleep(0.12)
                    self.inj.press_enter()
                except Exception:  # noqa: BLE001
                    pass
            self._conn_tries = _tries + 1
            self._recon_until = now + 1.5          # 给游戏反应时间, 下一轮再判
            return None

        if st == "typing":            # 名字保留: 现在只是"等登录界面/等游戏自动登录完成"
            if now < self._recon_until:
                return None
            print("[reconnect] 等登录界面就绪 (账号密码由**游戏内「自动登录」**记住; "
                  "本工具不打字)")
            if self._rl_enter:
                self.inj.press_enter()             # 有的客户端要按一下才开始自动登录
            # 提交凭据后: 依次做 大区/频道/角色 选择 (有标定坐标 -> 点击; 否则 方向键×(序号-1)+回车)
            self._login_seq = [(n, i, self._rl_keys[n]) for n, i in
                               (("大区", self._rl_server), ("频道", self._rl_channel),
                                ("角色", self._rl_char)) if i > 0]
            self._login_i = 0
            if self._login_seq:
                self._recon_stage = "pick"
                self._recon_until = now + max(1.0, self._rl_step_wait)
                print("[reconnect] 依次选择: " + " | ".join(
                    f"{n}=第{i}个" for n, i, k in self._login_seq))
            else:
                self._recon_stage = "waiting_in"
                self._recon_until = now + max(10.0, self._rl_timeout)
                print("[reconnect] 未配置 大区/频道/角色 序号, 直接等游戏回来")
            return None

        if st == "pick":
            if now < self._recon_until:
                return None                        # 等这个界面出来
            _name, _idx, _key = self._login_seq[self._login_i]
            _cl = self._rl_clicks.get(_name) or []
            # login_input=keyboard -> 完全不用鼠标 (A 端鼠标可能被指针加速缩放, 点不准)
            _pos = (_cl[_idx - 1] if 1 <= _idx <= len(_cl) else None) \
                if self._rl_input != "keyboard" else None
            if _pos is not None:
                print(f"[reconnect] {_name}选择: 点第{_idx}个 @({_pos[0]},{_pos[1]})")
                try:
                    self._click_verified(_pos[0], _pos[1], f"{_name}选择")
                except Exception:  # noqa: BLE001
                    pass
            else:
                _n = max(0, int(_idx) - 1)
                # 频道是 4 列网格 -> 先横向到列, 再纵向到行 (channel_cols=0 则线性↓)
                if _name == "频道" and self._rl_chan_cols > 0:
                    _row, _col = divmod(_n, self._rl_chan_cols)
                    _steps = [("right", _col), ("down", _row)]
                    print(f"[reconnect] 频道选择: 第{_idx}个 "
                          f"(网格 {self._rl_chan_cols}列 -> →×{_col} + ↓×{_row} + 回车)")
                else:
                    _steps = [(_key, _n)]
                    print(f"[reconnect] {_name}选择: 第{_idx}个 ({_key}×{_n} + 回车)")
                for _d, _cnt in _steps:
                    for _ in range(_cnt):
                        try:
                            self.inj.press_dir(_d)
                        except Exception:  # noqa: BLE001
                            pass
                        time.sleep(0.12)
                self.inj.press_enter()
            # 选完之后的"确认/进入"按钮 (频道界面的「到选择的世界去」)
            # 键盘模式下那次回车通常就是"进入"; 不再点鼠标
            _cf = self._rl_confirms.get(_name)
            if _cf is not None and self._rl_input != "keyboard":
                time.sleep(0.45)                    # 等"已选中"生效
                print(f"[reconnect] {_name}确认: 点【进入】@({_cf[0]},{_cf[1]})")
                try:
                    self._click_verified(_cf[0], _cf[1], f"{_name}确认")
                except Exception:  # noqa: BLE001
                    pass
            self._login_i += 1
            if self._login_i >= len(self._login_seq):
                self._recon_stage = "waiting_in"
                self._recon_until = now + max(10.0, self._rl_timeout)
            else:
                self._recon_until = now + max(0.8, self._rl_step_wait)
            return None

        if st == "waiting_in":
            # 回来的信号: HP 条**真读到数** (连续几帧 hp>0)。
            # ⚠ 登录/选区界面里三条读数都是 0.00 —— 不是 None! 以前只判"不是 None"
            #   会把 0.00 当成"游戏已回来"(实测踩过: 刚点完【连接】就宣布成功,
            #   人还卡在登录/大区界面, 之后主循环一直 OFF_ROUTE 空转)。
            _hp = self.st.get("hp")
            if _hp is not None and _hp > self._rl_hp_back:
                self._ok_cnt = getattr(self, "_ok_cnt", 0) + 1
                if self._ok_cnt >= 3:
                    self._ok_cnt = 0
                    print(f"[reconnect] 游戏已回来 (HP={_hp:.2f}) -> 恢复挂机")
                    self.holds.resume("disconnect")
                    self._recon_stage = None
                    self._recon_last = None
                    self._recon_t = now
                    return None
            else:
                self._ok_cnt = 0
            # 点击/等待都是阻塞的 (单次 ≥2s), 用循环顶部的旧 now 判超时会提前放弃;
            # 但单元测试用注入的假时钟驱动, 所以只在时钟接近真实时间时才刷新。
            _real = time.monotonic()
            if abs(now - _real) < 30.0:
                now = _real
            if now >= self._recon_until:
                _seq = getattr(self, "_login_seq", []) or []
                print("[reconnect] 自动登录超时 -> 交还给人"
                      + (f" (已尝试 {'→'.join(n for n, _, _ in _seq)} 选择; "
                         f"若卡在那几步, 多半是序号或方向键不对)" if _seq else "")
                      + ("; 已录帧 frames/login_steps/ 供校准" if self._rl_record
                         else "; 可开 record_login=true 录帧, 我据此校准"))
                self.holds.resume("disconnect")
                self._recon_stage = None
            return None
        return None

    def _click_confirm(self, frame, now: float):
        """点对话框下半部的【确定】按钮 (回车不行时的兜底)"""
        c = self.discdet.locate(frame)
        if c is None:
            return None
        cx = c["x"] + c["w"] * 0.5
        cy = c["y"] + c["h"] * 0.82
        print(f"[reconnect] 回车未生效 -> 点击确定 @({cx:.0f},{cy:.0f}) (闭环定位)")
        self._click_precise(cx, cy)
        self._recon_stage = "verify_confirm2"
        self._recon_until = now + 1.5       # 用循环时间, 不用 time.monotonic
        return None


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
            time.sleep(0.05)                # ~20Hz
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
        """委托 HoldPolicy.fight_hold（Step 6）；镜像 fight_until/mobs_clear_n 回 loop。"""
        h = self._hold()
        ok = h.fight_hold(now, frame)
        self._fight_until = h.fight_until
        self._mobs_clear_n = h.mobs_clear_n
        return ok
    def _nav_no_attack(self) -> bool:
        """导航正处在"一攻击就会崩"的动作里 (爬梯/传送/瞬移)。

        实机: 爬梯途中锁到怪会按攻击键 -> 游戏里攻击=松手 -> 从绳上掉下来 ->
        再跳抓 -> 再锁怪 -> 无限循环 (用户说的"在爬梯上也会锁怪攻击导致卡死")。
        除了看 nav.state, 还看**物理事实**: 只要爬梯键还按着 (held_climb),
        就绝不攻击 —— 防止状态标签短暂不同步时又去攻击。
        """
        if getattr(self.prim, "held_climb", None) is not None:
            return True
        if self.nav is None:
            return False
        st = str(getattr(self.nav, "state", "")).upper()
        if st in ("PORTAL", "TELEPORT"):
            return True
        if st == "LADDER":
            # 2026-10-27 有怪优先战斗: 只有**真的挂在梯子上**才禁打;
            # 在地面上找跳爬位置 (TO_X/对位) 时照打, 否则一有怪就白挨打。
            return bool(getattr(self.nav, "_climb_mounted", False))
        return False

    def _nav_climbing(self) -> bool:
        """正在爬梯 (phase=CLIMB 或爬梯键按着) —— 此时不许任何"战斗压制导航"生效"""
        if getattr(self.prim, "held_climb", None) is not None:
            return True
        if self.nav is None:
            return False
        return str(getattr(self.nav, "state", "")).upper() == "LADDER"

    def _clear_wait_ok(self, now) -> bool:
        """委托 HoldPolicy.clear_wait_ok（Step 6）。"""
        h = self._hold()
        ok = h.clear_wait_ok(now)
        self._mobs_clear_n = h.mobs_clear_n
        self._clear_gave_up = h.clear_gave_up
        return ok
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
        """导航要求"这段时间别打" — 对齐麦嘟嘟 nav_combat_suppress_until。

        两个来源:
          1) 受击重试后的抑制窗 (nav.set_combat_suppress, 跳/爬各 0.9s);
          2) 过渡动作点附近 (TRANSITION_ACTION_POINT_ATTACK_SUPPRESS_RANGE):
             快走到起跳/爬梯/传送的出发点时停步挥空, 永远对不上位。
        """
        nav = self.nav
        if nav is None:
            return False
        st = str(getattr(nav, "state", "")).upper()
        _on_ladder = (getattr(self.prim, "held_climb", None) is not None
                      or bool(getattr(nav, "_climb_mounted", False)))
        _air = bool(getattr(nav, "mid_air", False)) or st in ("JUMP", "DROP")
        _cs = getattr(nav, "combat_suppressed", None)
        if callable(_cs):
            try:
                # 受击抑制窗只在"真在梯子上/空中"生效: 地面找位置时被打也照打
                # (有怪优先战斗; 否则一直被打断什么也干不成)
                if _cs(now) and (_on_ladder or _air):
                    return True
            except Exception:  # noqa: BLE001
                pass
        # 动作点附近不攻击 (防止停步挥空对不上位): 但**有怪时让位给战斗**
        ax = getattr(nav, "action_point_x", None)
        if (ax is not None and self.transition_suppress_px > 0
                and self._dot is not None and not has_mobs):
            try:
                if abs(float(self._dot[0]) - float(ax)) <= self.transition_suppress_px:
                    return True
            except (TypeError, ValueError):
                return False
        return False

    # ------------------------------------------------------------ 出刀许可(Step 5)
    def _attack_decide(self, now: float, nav_block: bool = False, suppressed: bool = False):
        """把"爬梯禁刀/过渡协同"折成 CombatIntent+NavIntent 交给 decide()。

        返回 ActionDecision 或 None(没有 nav 时)。只读，不改任何状态；
        本次调用把 edge_critical 置 False（下跳关键瞬间由 _do_attack 后面的旧分支处理，
        这样 ground_edge 清中间态 -> return 的顺序保持原样）。
        """
        from dataclasses import replace
        from core.action import decide
        from combat.intent import CombatIntent
        if getattr(self, "nav", None) is None:
            return None
        ni = replace(self.nav.intent(), edge_critical=False)
        ci = CombatIntent(
            suppress_attack=bool(suppressed),
            wants_hold=bool(now < float(getattr(self, "_stand_until", 0.0) or 0.0)),
            turn_guard_active=bool(self._turn_guard_active(now)),
            owns_movement=bool(self.combat.owns_movement),
            route_first_attack=bool(self.combat.route_first_attack),
        )
        d = decide(ni, ci, paused=False,
                   attack_forbidden=bool(nav_block),
                   turn_guard_active=ci.turn_guard_active,
                   owns_movement=ci.owns_movement,
                   route_first_attack=ci.route_first_attack)
        self._last_attack_decision = d
        return d

    def _do_attack(self, now, frame):
        """路线优先: 只消费攻击矩形内的目标, 转身攻击后立即交还导航。"""
        # ★ 低血保命: 这窗口里不出刀 (攻击后摇会拖住撤离), 让路线把人带走
        if now < float(getattr(self, "_survive_hold_until", 0.0) or 0.0):
            self._stand_until = 0.0
            return
        with self._atk_lock:
            # ★ Step 5: 前两个"不许出刀"的门 -> decide().allow_attack（副作用逐条保留）
            _nav_block = self._nav_no_attack()      # 爬梯已挂/传送/瞬移
            _has_mob = False
            _supp = False
            if not _nav_block:
                try:
                    _has_mob = self.combat.n_mobs_in_range(frame) > 0
                except Exception:                   # noqa: BLE001
                    _has_mob = False
                _supp = self._nav_combat_suppressed(now, has_mobs=_has_mob)
            _dec = self._attack_decide(now, nav_block=_nav_block, suppressed=_supp)
            if _dec is not None and not _dec.allow_attack:
                if _nav_block:
                    self._stand_until = 0.0
                    self._hold_t = 0.0
                    return
                self._stand_until = 0.0
                self._hold_t = 0.0
                self._supp_n += 1
                if now - self._supp_log_t > 2.0:
                    self._supp_log_t = now
                    print(f"[atk] 过渡协同: 抑制攻击 "
                          f"({self._supp_n} 次, 受击重试/动作点附近)")
                return
            if not self.combat.attack_on_mob:      # 关掉"识别到怪才打" -> 固定计时盲打
                if now < self._deadlines.get("atk", 0.0):
                    return
                self._deadlines["atk"] = now + self.combat.next_attack_ms() / 1000.0
                self.prim.attack(1)
                self.stats["atk"] += 1
                self._last_atk_t = now
                if self.nav is not None:
                    self.nav.note_attack(now)
                return

            _nav_state = str(getattr(self.nav, "state", "")).upper()
            _nav_air = bool(self.nav is not None and self.nav.mid_air)
            # 下跳/走边缘的前半段人还在地面上（见 nav.ground_edge_move），
            # 不能当"空中"处理 —— 否则 face_first_attack 的转身会被绕过（反向空挥）
            _ground_edge = bool(getattr(self.nav, "ground_edge_move", False))
            _drop_crit = bool(getattr(self.nav, "drop_critical", False))
            _cross_air = (_nav_air and _nav_state in ("JUMP", "DROP")
                          and not _ground_edge)
            if _ground_edge:
                # 地面边缘段（含走向边缘 TO_X 与退回边缘）：清掉"已转身未出刀"的中间态，
                # 免得落地后拿着过期 settle 不转身直接砍
                self._face_settle_until = 0.0
                self._stand_until = 0.0
                self._hold_t = 0.0
            if _drop_crit:
                # 只有"走出边缘 / 刚按完 ↓+跳 的起跳宽限"这两个关键瞬间才全禁刀
                # （转身会把人拽回平台中间、破坏下跳轨迹）
                if now - getattr(self, "_ge_log_t", 0.0) > 1.0:
                    self._ge_log_t = now
                    print("[atk] 下跳关键瞬间 -> 本帧不出刀（落地后先转身再打）")
                return

            # 纵向够不着(隔层/隔墙)的目标: 超时释放并冷却 (2026-10-24 P0-A)
            # 以前这个方法没有任何调用者 -> target_unreachable_timeout_s 完全失效,
            # 够不着的怪一直占着锁, 旁边能打的选不上, 只能空挥到它消失。
            self.combat.tick_unreachable(frame, now)

            # 爬梯中无法攻击；不要松方向键或转身，否则会把角色从梯上拽下来。
            # 但"找位置"阶段 (还没挂上) 照打: 有怪优先战斗。
            if _nav_state == "LADDER" and (
                    getattr(self.prim, "held_climb", None) is not None
                    or bool(getattr(self.nav, "_climb_mounted", False))):
                return

            _snap = self.combat.target_snapshot()
            _target = _snap["target"]
            if not _snap["actionable"] or _target is None:
                # 漏检/待确认期: 立刻在攻击框内补锁, 别让"冻结导航但不打"的空窗发呆
                _prom = None
                try:
                    _prom = self.combat.promote_in_range(frame, now)
                except Exception:                  # noqa: BLE001
                    _prom = None
                if _prom is None:
                    self._stand_until = 0.0
                    self._stand_logged = False
                    self._hold_t = 0.0
                    return
                self._prom_n = int(getattr(self, "_prom_n", 0)) + 1
                if now - getattr(self, "_prom_log_t", 0.0) > 1.5:
                    print(f"[atk] 目标不可用({_snap.get('status')}) -> 快速切换攻击框内目标"
                          f" (本轮累计 {self._prom_n} 次)")
                    self._prom_log_t = now
                    self._prom_n = 0
                _target = _prom
                _snap = self.combat.target_snapshot()

            # 超距/上下层目标不追也不等; 路线继续, 下一次扫描会重新选范围内目标。
            _facing = self._get_facing()
            if not self.combat.ensure_target(
                    frame, _facing, now, target=_target):
                self._stand_until = 0.0     # 目标不在攻击框 -> 放行导航去接近
                self._hold_t = 0.0
                return

            # 最低攻击怪物数 (2026-10-24 P0-B): 以前 attack_min_mobs 只被死函数
            # in_range() 消费, 感知页设 3 也照样 1 只就打。这里按"攻击框内怪数"落地。
            _min_m = int(getattr(self.combat, "attack_min_mobs", 1) or 1)
            if _min_m > 1 and self.combat.n_mobs_in_range(frame) < _min_m:
                self._stand_until = 0.0
                self._hold_t = 0.0
                return

            # 新锁定的目标: 立刻打第一下, 不等上一次攻击的 300ms 间隔。
            _serial = _snap.get("lock_serial")
            if _serial is not None and _serial != self._last_lock_serial:
                self._last_lock_serial = _serial
                self._deadlines["atk"] = 0.0
                self._hold_t = 0.0      # 换目标 -> 停步打的 4s 上限重新计时

            # 站桩打 (mob.stand_and_attack): 怪已在攻击框内就松方向键停步,
            # 避免"边走边打"把怪走出攻击框 -> 目标丢失 -> 看起来像打一半放弃。
            # 4s 上限: 打不着的怪 (被地形挡住/在另一层) 不能让它永远站着。
            if (self.stand_and_attack and not _cross_air
                    and not (_nav_state == "LADDER" and (
                        getattr(self.prim, "held_climb", None) is not None
                        or bool(getattr(self.nav, "_climb_mounted", False))))):
                if self._hold_t == 0.0:
                    self._hold_t = now
                if now - self._hold_t <= 4.0:
                    self._combat_hold(now, self.combat_nav_hold)
                else:
                    self._stand_until = 0.0

            # JUMP/DROP 中照常攻击，但绝不 stop/turn，避免破坏跳跃轨迹。
            # 空中转身无效：把"已转身未出刀"的中间态清掉，落地后会重新校验朝向。
            if _cross_air:
                self._face_settle_until = 0.0
                if now >= self._deadlines.get("atk", 0.0):
                    self._attack_target(
                        now, frame, allow_reverse=False, target=_target)
                return

            if now < self._deadlines.get("atk", 0.0):
                return

            # AOE 群攻: 攻击框内怪数达标就放群攻键 (代替这一下普攻)
            if self._aoe_due(now, self.combat.n_mobs_in_range(frame)):
                if self.inj.tap(self.aoe_key, self.rng.uniform(80, 120)):
                    self._next_aoe = now + self.aoe_cd
                    self.stats["aoe"] = self.stats.get("aoe", 0) + 1
                    self._deadlines["atk"] = now + max(
                        0.12, self.combat.next_attack_ms() / 1000.0)
                    self._last_atk_t = now
                    if self.nav is not None:
                        self.nav.note_attack(now)
                    return

            _delta = self.combat.target_delta(frame, target=_target)
            if _delta is None:
                return
            _dx, _ = _delta
            _dir = self.combat.target_dir(frame, target=_target)
            if self._face_gate(now, _facing, _dx, _dir):
                return          # 本帧只转身/等朝向生效，下一帧再出手

            self._attack_target(
                now, frame, allow_reverse=(self.nav is None), target=_target)

    def _combat_hold(self, now: float, seconds: float,
                     allow_stop: bool = True) -> None:
        """战斗占用移动权；只有地面状态允许松开方向/爬梯键。"""
        if self._nav_no_attack():
            # 爬梯/传送中: 绝不能 walk_stop —— 它会 climb_stop() 把爬梯键一起松开,
            # 角色直接从绳上掉下来 (实机"爬梯途中锁怪 -> 掉下来 -> 再抓"循环的根因)
            return
        if allow_stop and now >= self._stand_until:
            # 只在"刚进入停步"时松一次方向键; 之后每 50ms 刷新不必重复发命令
            try:
                self.prim.walk_stop()
            except Exception:  # noqa: BLE001
                pass
        self._stand_until = max(self._stand_until, now + max(0.05, seconds))
        if not self._stand_logged:
            self._stand_logged = True
            print("[atk] 锁定目标 -> 停步打 (怪离开攻击框/死亡后立刻恢复路线)")

    def _aoe_due(self, now: float, n_in_range) -> bool:
        """AOE 群攻判定: 配了群攻键 + 冷却到了 + 攻击框内怪数达标"""
        try:
            return (bool(self.aoe_key) and now >= self._next_aoe
                    and int(n_in_range) >= self.aoe_min_mobs)
        except (TypeError, ValueError):
            return False

    def _face_gate(self, now: float, facing: str, dx: float,
                   direction: str) -> bool:
        """打之前先转身判定；返回 True 表示"本帧不要开打"。

        face_first_attack=false 时保持原行为（|dx|>dead_zone 才转，且转身后立刻打）。
        =true 时：怪在身后一律先转身、转身键按长一点、这一帧不出手等朝向生效。
        """
        if direction is None or direction == facing:
            if self.face_first and now < self._face_settle_until:
                return True                  # 还在等上一帧的转身生效
            return False
        # face_first 也保留一个小死区(默认 10px): 贴脸怪 dx=±19 这种,
        # 视觉扫描 9~12Hz 的错位会把方向判反 -> 来回翻面
        dead = (float(getattr(self, "face_first_dead_zone", 10.0))
                if self.face_first else self.combat.target_facing_dead_zone)
        if abs(dx) <= dead:
            return False
        tap = self.face_turn_ms if self.face_first else self.combat.target_turn_tap_ms
        # 防吞键: 0.6s 内重复要转同一方向 -> 上一次大概率被客户端吞了(攻击后摇/
        # 落地/导航切瞬间), 这次按 1.6 倍时长补转, 并清掉"已转身"的乐观假设
        _last_dir = getattr(self, "_face_try_dir", None)
        _last_t = float(getattr(self, "_face_try_t", 0.0))
        if (self.face_first and _last_dir == direction
                and 0.0 <= now - _last_t <= 0.6):
            tap = min(260.0, tap * 1.6)
            if now - getattr(self, "_face_retry_log_t", 0.0) > 1.0:
                self._face_retry_log_t = now
                print(f"[atk] 转身疑似被吞 -> 加长重转 {direction} (tap={tap:.0f}ms)")
        self._face_try_dir = direction
        self._face_try_t = now
        # ★ force=True: 战斗自己的转身必须能过方向锁 (否则被导航锁挡住 -> 反向空挥)
        _tap_t0 = time.monotonic()
        try:
            _sent = self.prim.walk_tap(direction, tap, force=True)
        except TypeError:                  # 测试桩没有 force 形参
            _sent = self.prim.walk_tap(direction, tap)
        _tap_dt = max(0.0, time.monotonic() - _tap_t0)
        if not _sent:
            return True                      # 按键没发出去 -> 本帧别打
        self._set_facing(direction)
        self._guard_turn(max(self.combat.target_turn_guard_s,
                             0.35 if self.face_first else 0.0))
        if not self.face_first:
            return False                     # 老行为: 转身后同一帧就出手
        # ★ 停稳等待必须从"按键真的发出去之后"算起:
        #   用 进函数前的 now + 发包实际耗时(_tap_dt) —— 保持注入时钟域
        #   (生产 now==monotonic; 离线测试用假时钟也不会永远等不到窗口结束)
        self._face_settle_until = now + float(_tap_dt) + self.face_settle_s
        if now - self._face_log_t > 1.0:
            self._face_log_t = now
            print(f"[atk] 先转身 -> {direction} (dx={dx:+.0f})")
        return True

    def _attack_target(self, now: float, frame, allow_reverse: bool,
                       target=None) -> bool:
        """注入一次攻击，并同步 controller/nav 的战斗状态。"""
        ok = self.prim.attack(1)
        if not ok:
            return False
        self._deadlines["atk"] = now + self.combat.next_attack_ms() / 1000.0
        self.stats["atk"] += 1
        self._last_atk_t = now
        if self.nav is not None:
            self.nav.note_attack(now)       # 攻击定住角色: 这段时间别判卡死
        _rv = self.combat.note_attack(
            now, frame, self._get_facing(), target=target)
        if allow_reverse and _rv:
            self.prim.walk(_rv, self.combat.reverse_hold_ms)
            self._set_facing(_rv)
        return True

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

    def _patrol_tick(self, now, frame):
        if frame is None:
            return None
        if self._turn_guard_active(now):
            return None
        if self.combat.owns_movement:
            return None
        cx, _ = self.combat.ref_pt(frame)
        w = frame.shape[1] or 1
        ratio = cx / float(w)
        lo, hi = self.patrol_range
        if self._pt_dir == "left" and ratio < lo:
            self._pt_cnt += 1
        elif self._pt_dir == "right" and ratio > hi:
            self._pt_cnt += 1
        else:
            self._pt_cnt = 0
        if self._pt_turn_t == 0.0:
            self._pt_turn_t = now
        # 到屏幕边缘 或 单方向走太久(相机跟随时比例不变 -> 兜底) -> 掉头
        turn = (self._pt_cnt > self.patrol_turn_thres
                or now - self._pt_turn_t > self.patrol_max_leg)
        # 卡住逃逸 (可选): 角色屏幕位置长时间不变 -> 反方向跳一次
        stuck = False
        if self.patrol_stuck_s > 0:
            if self._pt_ref is None:
                self._pt_ref = (cx, now)
            else:
                px, pt = self._pt_ref
                if abs(cx - px) > 6:
                    self._pt_ref = (cx, now)
                elif now - pt > self.patrol_stuck_s:
                    self._pt_ref = (cx, now)
                    stuck = True
        if turn or stuck:
            self._pt_dir = "right" if self._pt_dir == "left" else "left"
            self._pt_cnt = 0
            self._pt_turn_t = now
            print(f"[patrol] {'卡住' if stuck else '到边缘'} -> 掉头 {self._pt_dir}")
            if stuck:
                self.prim.jump()
                self.prim.walk(self._pt_dir, 160)
                return True
        if self.patrol_jump_every and now >= self._pt_jump_t:
            self._pt_jump_t = now + self.rng.uniform(*self.patrol_jump_every)
            self.prim.jump()
        self._set_facing(self._pt_dir)
        return self.prim.walk_start(self._pt_dir)

    # ---- 看门狗: 屏幕位移卡死超时 -> 随机动作 (借鉴 is_player_stuck) ----
    def _watchdog(self, now) -> bool:
        if self._frame is None:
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
            print(f"[watchdog] 原地 {self.wd_timeout:.0f}s -> 随机动作破解")
            self.prim.jump()
            self.prim.walk(self.rng.choice(["left", "right"]),
                           max(120.0, self.walk_ms / 2.0))
            self._wd_until = now + 0.5
            return True
        return False


