# -*- coding: utf-8 -*-
"""战斗控制 (从 farm/loop 抽出) — 对齐麦嘟嘟 combat/observer 分层

职责:
  - 怪物检测 (YOLO 或 模板) + 物品检测 (YOLO item)
  - 角色名牌定位 (转身参考点)
  - 转身判定 (背后有怪 -> 转向) / 射程+高度带判定
  - 攻击间隔 / Buff 定时 / 物品自动拾取

注入经 prim / inj, 计数在 self.stats (loop 读)。当前 features.attack/mob 默认关,
不启用时全部为空转, 行为与旧 loop 一致。
"""
from __future__ import annotations

import threading
import time

from vision.observer import MobHudObserver
from vision.facing import FacingEngine      # 02 方案: 视觉朝向 + 攻击动作锁
from vision.mainview import MainViewResult, make_attack_boxes


class CombatController:
    def __init__(self, cfg: dict, inj, prim, rng):
        self.cfg = cfg
        self.inj = inj
        self.prim = prim
        self.rng = rng
        self.feat = cfg.get("features") or {}
        # 2026-11-23: 这些必须在**启动扫描线程之前**就存在 —— 之前放在 __init__
        # 靠后位置, 线程先起后读 -> "object has no attribute 'scan_cpu_budget'"。
        _mo = cfg.get("mob") or {}
        try:
            self.scan_cpu_budget = float(_mo.get("scan_cpu_budget", 1.2) or 0.0)
        except (TypeError, ValueError):
            self.scan_cpu_budget = 1.2
        try:
            self.scan_cpu_factor = float(_mo.get("scan_cpu_factor", 2.5) or 2.5)
        except (TypeError, ValueError):
            self.scan_cpu_factor = 2.5
        self._scan_cpu_ms = 0.0        # 最近一次扫描消耗的 CPU 毫秒(估算)
        self._scan_cpu_avg = 0.0       # 滑动平均
        self._scan_hz_actual = 0.0
        self._scan_cost_ms = 0.0
        self._cpu_pct = 0.0

        m = cfg["macro"]
        self.atk_iv = int(m["attack_interval_ms"])
        self.atk_jit = float(m["attack_jitter"])
        self.attack_on_mob = bool(m.get("attack_on_mob", False))
        # 最低攻击怪物数 (麦嘟嘟): 范围内怪 < N 只则不打
        self.attack_min_mobs = int((cfg.get("mob") or {}).get("attack_min_mobs", 1))
        # 无怪赶路 (麦嘟嘟「无怪时赶路」): 无怪时按「移动技能键」赶路
        _tk = str((cfg.get("mob") or {}).get("travel_skill_keys") or "").replace("，", ",")
        self.travel_keys = [k.strip() for k in _tk.split(",") if k.strip()]
        self.travel_gap_s = float((cfg.get("mob") or {}).get("travel_skill_gap_s", 0.6))
        self._travel_i = 0
        self._next_travel = 0.0

        bf = cfg.get("buff") or {}
        self.buff_keys = list(bf.get("keys") or [])
        self.buff_cd = list(bf.get("cooldown") or [])
        self.buff_default_cd = float(bf.get("default_cooldown", 60))
        self._buff_next = [0.0] * len(self.buff_keys)

        # 怪物 / 物品 / 名牌
        self.detector = None
        self.itemdet = None
        self._mobs = []                 # 当前扫描的原始检测 -> 范围/转向/追怪
        self._mobs_all = []             # 当前扫描的原始检测 -> 预览/调试图
        self._mobs_anchor = None        # 与 _mobs 同一扫描批次的角色参考点
        self._mobs_scan_id = 0          # 每次真实检测结果 +1, 防止同一批结果重复确认
        self.scan_s = 0.2
        _mo0 = cfg.get("mob") or {}
        self.target_lock_radius = float(
            _mo0.get("target_lock_radius_px", 160) or 160)
        # 路线优先: 只有攻击矩形内的怪才进入目标状态机, 战斗永不接管导航移动权。
        self.route_first_attack = bool(_mo0.get("route_first_attack", True))
        self.target_acquire_scans = max(
            1, int(_mo0.get("target_acquire_frames", 2) or 2))
        self.target_lost_scans = max(
            1, int(_mo0.get("target_lost_frames", 5) or 5))
        # V4/05 目标新鲜度：模板观测 age + 连续完整扫描未命中门槛
        self.tracker_buffer_s = max(
            0.05, float(_mo0.get("tracker_buffer_time_s", 0.50) or 0.50))
        self.target_max_misses = max(
            0, int(_mo0.get("target_max_scan_misses", 3) or 3))
        self._target_seen_t = 0.0
        self._target_carry_n = 0
        self._target_fresh = False
        self.tracker_enabled = bool(_mo0.get("mob_tracker_enabled", False))
        self.tracker_hold_s = max(
            0.0, float(_mo0.get("tracker_hold_ms", 150) or 0) / 1000.0)
        self.mob_tracker = None
        self.target_selector = None
        self._tracks = []
        self._scan_generation = 0
        self._last_tracker_scan_id = 0
        if self.tracker_enabled:
            try:
                from vision.mob_tracker import MobTracker, TargetSelector
                self.mob_tracker = MobTracker(
                    match_radius_px=float(
                        _mo0.get("tracker_match_radius_px", 65) or 65),
                    tracker_buffer_time_s=self.tracker_buffer_s,
                    max_full_scan_misses=self.target_max_misses)
                self.target_selector = TargetSelector(
                    hold_s=self.tracker_hold_s,
                    max_age_s=self.tracker_buffer_s)
            except Exception as _e:                  # noqa: BLE001
                print(f"[mob] MOT 初始化失败, 回退单目标状态机: {_e!r}")
                self.tracker_enabled = False
        self.target_unreachable_timeout = float(
            _mo0.get("target_unreachable_timeout_s", 3.0) or 3.0)
        self.target_unreachable_cooldown = float(
            _mo0.get("target_unreachable_cooldown_s", 2.0) or 2.0)
        self.combat_vertical_chase = bool(
            _mo0.get("combat_vertical_chase_enabled", False))
        self.target_turn_guard_s = max(
            0.0, float(_mo0.get("target_turn_guard_ms", 280) or 0) / 1000.0)
        self.approach_step_ms = float(
            _mo0.get("approach_step_ms", 100) or 100)
        self.approach_step_interval_s = float(
            _mo0.get("approach_step_interval_s", 0.35) or 0.35)
        self._target_unreachable_since = None
        self._ignored_target_name = ""
        self._ignored_target_center = None
        self._ignored_target_until = 0.0
        self._locked_target = None       # 丢失期间保留, 用于同名 160px 找回
        self._target_status = "searching"
        self._target_acquire_n = 0
        self._target_acquire_center = None
        self._target_missing_n = 0
        self._target_scan_id = -1
        # 每次"新锁定"自增: 攻击线程据此对新目标立刻出手 (不等上一次的 300ms 间隔)
        self._lock_serial = 0
        # 识别异常计数/日志节流 (2026-10-24: detect 异常不再当成"全场无怪")
        self._detect_fail_n = 0
        self._detect_fail_log_t = 0.0
        # 后台怪物扫描: 模板/ YOLO 匹配放线程, 主循环只裁剪+读结果 (防走路卡顿)
        self._lock = threading.RLock()
        self._mob_job = None
        self._scan_stop = threading.Event()
        self._scan_n = 0
        self._worker = None
        self._frame_fn = None    # 扫描线程的"最新帧"来源 (start() 注入)
        self._anchor_stop = threading.Event()
        self._anchor_worker = None
        self.debug = bool((cfg.get("mob") or {}).get("debug", False))
        self.engage = 150.0
        self.band_y = 80.0
        self.attack_min_overlap = 300.0   # 怪框与攻击框最小重叠面积(px^2) 才算目标
        self.detect_band_y = 0.0          # 检测垂直带(px): 离角色参考太远的检测丢弃 (0=关)
        self.notice = 0.0       # 追怪发现距离 (0=用 engage*2.5)
        self.search_margin = 50.0   # 搜索区余量(px): 攻击框外扩这么多找怪 (对齐 Mdd)
        # 怪物扫描区: full=MIMI 原版整帧 ROI; 其他模式仅保留作兼容/诊断.
        self.detect_range = "full"
        self.detect_margin = 40.0   # 攻击框外再放宽的余量(px): 给模板大小/攻击框重叠留空间
        self.chase_band = 0.0   # 追怪高度带 (0=用 band*2 或 260)
        self._next_pick = 0.0

        self._player_xy = None
        self._name_box = None
        self._name_score = None
        self._name_miss = 0
        self.p_offx = 0.0
        self.p_offy = 0.0

        self.stats = {"turn": 0}

        # 目标框坐标约定: MobYOLO 返回中心点, MobDetector 返回左上角
        self._center_coords = False
        # 怪物状态观察器 (血条/死亡/伤害数字)
        self.observer = MobHudObserver(cfg.get("observer") or {})
        self._target = None
        # 战斗控制 (麦嘟嘟 COMBAT_DIRECTION_LOCK / WALK_ATTACK_REVERSE / POST_OBSERVE)
        _mo = cfg.get("mob") or {}
        self.reverse_max_dist = float(_mo.get("reverse_max_distance", 40))
        self.reverse_hold_ms = float(_mo.get("reverse_hold_ms", 300))
        self.reverse_cd_s = float(_mo.get("reverse_cooldown_s", 0.5))
        self._reverse_cd_until = 0.0
        self._target_atk = 0

        mo = cfg.get("mob") or {}
        # 怪物识别 = **唯一入口** vision/moblib (新 MIMI 引擎 + 你收集的帧库 mob/_frames)。
        # 老的 MobDetector / 老库 mobs_lib / engine 切换 已全部删除, 只留这一条路。
        det = None
        if mo.get("enabled"):
            try:
                from vision import moblib
                # 图标识统一口径 (mob.map 优先, route.file 兜底): 以前这里是
                # route.file 优先, 和界面/补怪写入的键不一致 -> 清单被写成另一张图
                _cur = moblib.resolve_map_key(cfg)
                moblib.ensure_selection(cfg, _cur)      # 本图怪清单 = 攻略库 ∪ 手动补
                det = moblib.make_detector(cfg, selected_only=True)
            except Exception as _e:  # noqa: BLE001
                print(f"[mob] 检测器初始化失败: {_e}")
                det = None
        if det:
                self.detector = det
                # 坐标语义按**检测器能力**判定, 不看配置 (2026-10-24 审查修 P1-5):
                # 以前按 mob.yolo 猜, 而 make_detector 恒返回 MIMI(左上角坐标) ->
                # 一旦 yolo:true, 所有怪中心固定偏 (-w/2,-h/2)≈30x40px,
                # 射程/高度带/锁定半径全跟着错。
                self._center_coords = bool(getattr(det, "center_coords", False))
                self.engage = float(mo.get("engage_range", 150))
                self.band_y = float(mo.get("engage_band_y", 80) or 80)
                self.attack_min_overlap = float(
                    mo.get("attack_min_overlap", 300))
                self.detect_band_y = float(mo.get("detect_band_y", 0) or 0)
                # 追怪: 发现距离 + 高度带 (主动打怪用)
                self.notice = float(mo.get("notice_range", 0) or 0) \
                    or self.engage * 2.5
                self.chase_band = float(mo.get("chase_band_y", 0) or 0) \
                    or (self.band_y * 2 if self.band_y > 0 else 260.0)
                self.search_margin = float(mo.get("search_margin", 50))
                self.detect_range = str(mo.get("detect_range", "full")).lower()
                self.detect_margin = float(mo.get("detect_margin", 40) or 40)
                self.scan_s = 1.0 / float(mo.get("scan_hz", 10))
                self.mob_scan_hz = max(1.0, float(mo.get("scan_hz", 10) or 10))
                _n = getattr(det, "count", "YOLO")
                _src = "怪物帧库 mob/_frames"
                _scan_desc = ("全 ROI(0,0,1920,1000)" if self.detect_range == "full"
                              else self.detect_range)
                print(f"[mob] {_src}: {_n} 模板 加载, 扫描 {mo.get('scan_hz', 10)}Hz "
                      f"扫描区 {_scan_desc}, 交战中位 "
                      f"±{self.engage:.0f}×±{self.band_y:.0f}px "
                      f"目标锁 {self.target_lock_radius:.0f}px/"
                      f"{self.target_acquire_scans}帧获取/"
                      f"{self.target_lost_scans}帧丢失")
                # 怪物检测走后台线程 (两段式 ~20ms/次, 放主循环会让走路一顿一顿)
                self._ensure_scan_worker()
        else:
                print("[mob] 没有可用怪物模板 (检查 mob/_frames 或 本图怪清单), 转身功能停用")

        # 物品拾取: 走"长按/点按拾取键"式 (farm.loop._tick_auto_pickup), 不需要识别物品。
        # 2026-10-27: YOLO 物品识别分支已删除 —— 本项目**全部识别都是 OpenCV**
        # (怪物 = Canny 边缘模板匹配 + HSV 颜色复核; 黄点 = HSV; 血条 = HSV 色域),
        # 没有神经网络, 打包机也不含 onnxruntime。
        self.pickup_mode = str((cfg.get("pickup") or {}).get("mode", "hold")).lower()
        if self.pickup_mode == "detect":
            print("[pickup] mode=detect 已不支持 (YOLO 已移除) -> 按 tap/hold 处理")

        # 名牌定位 (转身参考点)
        pl = cfg.get("player") or {}
        self.facing = FacingEngine(pl)
        if self.facing.enabled:
            print(f"[face] 视觉朝向已启用: 左模板{len(self.facing._tpl_left)} 右模板"
                  f"{len(self.facing._tpl_right)} | 门限 "
                  f"min={self.facing.min_score:.2f}/{self.facing.min_margin:.3f} "
                  f"imm={self.facing.imm_score:.2f}/{self.facing.imm_margin:.2f} "
                  f"hyst={self.facing.hyst} lock={self.facing.lock_s*1000:.0f}ms")
        else:
            print("[face] 未配置左右朝向模板 -> 朝向沿用注入方向账本")
        # V503: 02 名字牌是唯一主锚点；旧整牌 NameTagDetector + 灯泡双锚标定已删除。
        self.p_offx = float(pl.get("offset_x", 0) or 0)
        self.p_offy = float(pl.get("offset_y", 45))
        self.miss_max = int(pl.get("miss_max", 45))            # 丢失多少次才回退画面中心
        # 名牌/灯泡扫描频率: 默认 = 怪物扫描频率 (mob.scan_hz), 两者同一节奏。
        # 以前默认 20Hz 比怪物扫描(12Hz)还快: 名牌/TM 全图匹配 10~30ms/次, 白烧一半
        # CPU, 还把主循环拖慢; 而锚点比怪物刷得还勤也没有意义 (锚点只用来判转身/高度带)。
        # 要单独调速就显式写 player.anchor_hz。
        # 2026-11-23: 默认**不再**跟怪物扫描同频。
        # 名牌/灯泡模板匹配 10~30ms/次, 15Hz 就是 0.15~0.45 核白烧; 锚点只用于
        # 判转身/高度带, 6Hz 完全够 (转身动作本身 ~100ms 量级)。
        self.anchor_hz = max(1.0, min(12.0, float(
            pl.get("anchor_hz") or 6.0)))
        self.anchor_s = 1.0 / self.anchor_hz
        if abs(self.anchor_hz - float(getattr(self, "mob_scan_hz", 0) or 0)) > 0.01:
            print(f"[name] 名牌扫描 {self.anchor_hz:g}Hz (显式设置) — "
                  f"怪物扫描 {getattr(self, 'mob_scan_hz', 0):g}Hz")
        self._anchor_src = None
        self._facing_intent = "right"
        try:
            _bs = pl.get("mainview_body_px") or [60, 100]
            self._body_w, self._body_h = float(_bs[0]), float(_bs[1])
        except Exception:  # noqa: BLE001
            self._body_w, self._body_h = 60.0, 100.0

        # 02 多部件名字牌检测器：V502 起作为主锚点（强证据才接受，否则回退旧名牌/灯泡）
        self.nt2 = None
        self._nt2_prev = None
        self._nt2_last = None
        self._nt2_n = 0
        self._nt2_ok = 0
        self._nt2_fallback = 0
        self._nt2_reject = 0
        self._nt2_miss_streak = 0
        self._nt2_full_next = 0.0
        self._nt2_log_t = 0.0
        self._nt2_log_s = float(pl.get("multipart_log_s", 10) or 10)
        self._nt2_full_interval = max(0.1, float(
            pl.get("multipart_full_scan_interval_s", 0.75) or 0.75))
        self._nt2_anchor_min_score = float(
            pl.get("multipart_anchor_min_score", 0.70) or 0.70)
        self._nt2_anchor_min_votes = max(
            2, int(pl.get("multipart_anchor_min_votes", 3) or 3))
        self._nt2_anchor_color_min = float(
            pl.get("multipart_anchor_color_min", 0.25) or 0.25)
        try:
            if bool(pl.get("multipart_enabled", True)):
                from vision.nametag2 import PlayerTagLocator
                self.nt2 = PlayerTagLocator(pl)
                if self.nt2.enabled:
                    print(f"[name2] 多部件名字牌主锚点: 模板 {self.nt2.tw}x{self.nt2.th} "
                          f"部件{len(self.nt2.parts)} 颜色指纹={'开' if self.nt2.color_enabled else '关'}"
                          f" 接受门限 score={self._nt2_anchor_min_score:.2f} "
                          f"votes>={self._nt2_anchor_min_votes} "
                          f"color>={self._nt2_anchor_color_min:.2f}")
                else:
                    self.nt2 = None
        except Exception as _e2:              # noqa: BLE001
            print(f"[name2] 初始化失败(忽略): {_e2!r}")
            self.nt2 = None

        # ---------- 参考点 ----------
    def track_name(self, frame) -> None:
        """检测在锁外执行，锁内只提交结果，避免锚点模板匹配阻塞怪物扫描/UI。

        `cap.latest()` 是零拷贝引用（同一份 ndarray 可能被后续采集复用/改写）；
        这里先拷贝一次，保证名牌、灯泡、视觉朝向、多部件检测看到同一份像素，
        不会因采集缓冲更新出现同帧内检测器输入不一致（防御性快照，不改变选点逻辑）。
        """
        if frame is not None:
            try:
                frame = frame.copy()
            except Exception:  # noqa: BLE001
                pass
        _xy = self._nt2_step(frame)
        with self._lock:
            if _xy is None:
                self._nt2_fallback += 1      # 未接受：保持上一锚点（无旧锚回退）
                self._name_miss += 1
                if self._name_miss == 30:
                    print("[name] 名字牌连续30次未命中 — 检查模板是否过期/角色被遮挡")
                if self._name_miss >= self.miss_max and self._player_xy is not None:
                    self._player_xy = None
                    self._name_box = None
                    self._name_score = None
                    self._anchor_src = None
                    print("[name] 名字牌长时间丢失 -> 转身参考回退画面中心")
            xy = self._player_xy
        # 视觉朝向：和锚点同一帧、同一节奏（templates 缺省 -> 引擎 disabled 不执行）
        if self.facing is not None and xy is not None:
            try:
                self.facing.observe(frame, xy)
            except Exception:  # noqa: BLE001 — 朝向识别异常绝不能拖垮锚点
                pass

    def _nt2_accept(self, h2) -> bool:
        if h2 is None or not h2.found:
            return False
        if float(h2.score) < self._nt2_anchor_min_score:
            return False
        if (self.nt2.color_enabled
                and float(h2.color_score) < self._nt2_anchor_color_min):
            return False
        if h2.source == "parts" and int(h2.votes) < self._nt2_anchor_min_votes:
            return False
        return True

    def _nt2_step(self, frame):
        """02 主锚点一步：接受则提交并返回角色参考点；否则返回 None（上层保持旧锚）。"""
        if self.nt2 is None or not self.nt2.enabled:
            return None
        _now = time.monotonic()
        with self._lock:
            prev = self._nt2_prev
        if prev is None:
            # 无 prior（启动/模板热更新/长时间丢失后）：限频全图整牌重捕
            with self._lock:
                if _now < self._nt2_full_next:
                    return None
                self._nt2_full_next = _now + self._nt2_full_interval
            try:
                h2 = self.nt2.locate(frame, None)
            except Exception:  # noqa: BLE001
                h2 = None
        else:
            try:
                h2 = self.nt2.locate(frame, prev)
            except Exception:  # noqa: BLE001
                h2 = None
        d = h2.as_dict() if h2 is not None else {"found": False}
        accepted = bool(h2 is not None and self._nt2_accept(h2))
        _line = None
        with self._lock:
            self._nt2_last = d
            self._nt2_n += 1
            if accepted:
                self._nt2_ok += 1
                self._nt2_miss_streak = 0
                self._nt2_prev = (int(h2.bbox[0]), int(h2.bbox[1]))
                self._player_xy = (
                    float(h2.center[0] + self.p_offx),
                    float(h2.center[1] + self.nt2.th / 2.0 + self.p_offy))
                self._name_box = {"x": int(h2.bbox[0]), "y": int(h2.bbox[1]),
                                  "w": int(h2.bbox[2]), "h": int(h2.bbox[3]),
                                  "conf": float(h2.score)}
                self._name_score = float(h2.score)
                self._name_miss = 0
                self._anchor_src = "name2"
            else:
                self._nt2_reject += 1
                self._nt2_miss_streak += 1
                if self._nt2_miss_streak >= 3:
                    # 连续弱候选/丢失：清 prior，下一次改为全图重捕（避开跟错位置）
                    self._nt2_prev = None
                    self._nt2_miss_streak = 0
            if _now - self._nt2_log_t >= self._nt2_log_s:
                self._nt2_log_t = _now
                _n, _ok = self._nt2_n, self._nt2_ok
                _fb, _rj = self._nt2_fallback, self._nt2_reject
                _c = d.get("center") or (0, 0)
                _line = (f"[name2] 主锚点: scans={_n} hit={_ok}/{_n} "
                         f"hold={_fb} reject={_rj} | last={d.get('found')} "
                         f"center=({_c[0]:.0f},{_c[1]:.0f}) score={d.get('score')} "
                         f"votes={d.get('votes')} src={d.get('source')} "
                         f"color={d.get('color_score')}")
        if _line:
            print(_line)
        if accepted:
            return (float(h2.center[0] + self.p_offx),
                    float(h2.center[1] + self.nt2.th / 2.0 + self.p_offy))
        return None

    def facing_snapshot(self) -> dict:
        """视觉朝向 + 攻击锁状态（无模板时 valid=False，上层回退注入意图）。"""
        try:
            return dict(self.facing.snapshot())
        except Exception:  # noqa: BLE001
            return {"facing": None, "valid": False, "locked": False,
                    "enabled": False}

    def lock_facing(self, facing=None, seconds=None) -> dict:
        """攻击动作保护锁：锁期间视觉朝向不翻转（02 lock_facing_during_attack）。"""
        try:
            return dict(self.facing.lock(facing, seconds))
        except Exception:  # noqa: BLE001
            return {}

    def set_facing_intent(self, direction: str) -> None:
          """注入意图账本（无朝向模板/视觉未确认时的朝向回退）。"""
          if direction in ("left", "right"):
              self._facing_intent = direction
              try:
                  if self.facing is not None:
                      self.facing.note_intent(direction)
              except Exception:                # noqa: BLE001
                  pass

    def current_facing(self) -> str:
        fs = self.facing_snapshot()
        if fs.get("valid") and fs.get("facing") in ("left", "right"):
            return str(fs["facing"])
        return str(self._facing_intent)

    def _attack_boxes_at(self, px, py, facing=None, band_y=None):
        """当前朝向下的主攻击盒/回身盒/前后游击盒（参数跟随 engage/band 热更新）。"""
        mo = self.cfg.get("mob") or {}
        band = self.band_y if self.band_y > 0 else 320.0
        reach = self.engage
        _arx = mo.get("attack_reach_x")
        if _arx is not None:
            reach = float(_arx)
        _up = mo.get("attack_reach_y_up")
        _dn = mo.get("attack_reach_y_down")
        up = float(_up) if _up is not None else band
        dn = float(_dn) if _dn is not None else band
        if band_y and band_y > 0:
            up = dn = float(band_y)
        _bh = mo.get("attack_behind_x")
        behind = float(_bh) if _bh is not None else 40.0
        _near = mo.get("skirmish_near_px")
        near = float(_near) if _near is not None else float(self.reverse_max_dist)
        return make_attack_boxes(
            px, py, facing or self.current_facing(),
            reach_x=reach, reach_y_up=up, reach_y_down=dn,
            behind_x=behind, skirmish_near=near)

    @staticmethod
    def _box_contains(box, mx, my) -> bool:
        if box is None:
            return False
        x, y, w, h = box
        return x <= mx <= x + w and y <= my <= y + h

    def in_attack_box(self, mob, frame=None, facing=None) -> bool:
        """目标中心是否在当前朝向的主攻击盒（不是回身盒）。"""
        if mob is None:
            return False
        if frame is not None:
            px, py = self.ref_pt(frame)
        else:
            with self._lock:
                xy = self._player_xy
            if xy is None:
                return False
            px, py = xy
        boxes = self._attack_boxes_at(px, py, facing or self.current_facing())
        mx, my = self._c(mob)
        return self._box_contains(boxes.attack, mx, my)

    def ref_pt(self, frame):
        """转身判定参考点 (cw, ch): 名牌位置 / 回退相机居中"""
        with self._lock:
            xy = self._player_xy
        if xy is not None:
            return xy
        h, w = frame.shape[:2]
        return w * 0.5, h * 0.5

    def anchor_snapshot(self) -> dict:
        """线程安全地取一帧锚点结果，供扫描、攻击和 UI 共用。"""
        with self._lock:
            return {
                "xy": self._player_xy,
                "box": dict(self._name_box) if self._name_box is not None else None,
                "score": self._name_score,
                "miss": self._name_miss,
                "src": self._anchor_src,
            }

    def nametag2_snapshot(self) -> dict:
        """多部件名字牌主锚点状态（只读）。"""
        with self._lock:
            return {"last": dict(self._nt2_last) if self._nt2_last else None,
                    "scans": self._nt2_n, "hits": self._nt2_ok,
                    "fallback": self._nt2_fallback,
                    "reject": self._nt2_reject,
                    "enabled": bool(self.nt2 is not None and self.nt2.enabled)}

    def main_view_result(self, facing=None) -> MainViewResult:
        """打包一帧主视口结果（V4/02 MainViewResult，不可变）。"""
        t0 = time.perf_counter()
        with self._lock:
            xy = self._player_xy
            nbox = dict(self._name_box) if self._name_box is not None else None
            mobs = self._copy_mobs(self._mobs)
            target = self._target
            if target is None:
                target = self._locked_target
            target_cp = dict(target) if target is not None else None
        fs = self.facing_snapshot()
        fdir = facing if facing in ("left", "right") else (
            fs["facing"] if fs.get("valid") and fs.get("facing") in ("left", "right")
            else self._facing_intent)
        fconf = float(fs.get("confidence", 0.0) or 0.0) if fs.get("valid") else 0.0
        fl = bool(fs.get("locked", False))
        pos = pbox = fbox = None
        boxes = None
        if xy is not None:
            pos = (int(round(xy[0])), int(round(xy[1])))
            bw, bh = max(1, int(round(self._body_w))), max(1, int(round(self._body_h)))
            pbox = (int(round(xy[0] - bw / 2.0)),
                    int(round(xy[1] - bh / 2.0)), bw, bh)
            if nbox is not None:
                fbox = (int(nbox["x"]), int(nbox["y"]),
                        int(nbox["w"]), int(nbox["h"]))
            boxes = self._attack_boxes_at(xy[0], xy[1], fdir)
        proc = (time.perf_counter() - t0) * 1000.0
        return MainViewResult(
            player_found=pos is not None,
            player_pos=pos, player_bbox=pbox, feature_bbox=fbox,
            facing_direction=fdir, facing_confidence=fconf,
            is_facing_locked=fl,
            attack_box=boxes.attack if boxes else None,
            rear_attack_box=boxes.rear_attack if boxes else None,
            front_skirmish_box=boxes.front_skirmish if boxes else None,
            rear_skirmish_box=boxes.rear_skirmish if boxes else None,
            monsters=list(mobs), locked_target=target_cp,
            proc_time_ms=float(proc), timestamp=time.time())

    def rebuild_nt2(self, player_cfg=None) -> bool:
        """热更新名字牌模板/阈值：重建 02 名字牌主锚点检测器并清空旧先验。"""
        pl = dict(player_cfg or self.cfg.get("player") or {})
        self.p_offx = float(pl.get("offset_x", 0) or 0)
        self.p_offy = float(pl.get("offset_y", 45))
        self.miss_max = int(pl.get("miss_max", self.miss_max) or self.miss_max)
        self._nt2_anchor_min_score = float(
            pl.get("multipart_anchor_min_score", self._nt2_anchor_min_score)
            or self._nt2_anchor_min_score)
        self._nt2_anchor_min_votes = max(
            2, int(pl.get("multipart_anchor_min_votes",
                          self._nt2_anchor_min_votes)
                   or self._nt2_anchor_min_votes))
        if pl.get("multipart_anchor_color_min") is not None:
            self._nt2_anchor_color_min = float(
                pl["multipart_anchor_color_min"])
        new = None
        try:
            if (pl.get("enabled", True) and pl.get("name_template")
                    and pl.get("multipart_enabled", True)):
                from vision.nametag2 import PlayerTagLocator
                loc = PlayerTagLocator(pl)
                if loc.enabled:
                    new = loc
        except Exception as _e:              # noqa: BLE001
            print(f"[name2] 热更新失败: {_e!r}")
            new = None
        with self._lock:
            self.nt2 = new
            self._nt2_prev = None
            self._nt2_last = None
            self._nt2_full_next = 0.0
            self._player_xy = None
            self._name_box = None
            self._name_miss = 0
            self._name_score = None
            self._anchor_src = None
        print(f"[name2] 热更新主锚点: {'启用 ' + str(new.tw) + 'x' + str(new.th)
                                      if new is not None else '无模板/关闭'}")
        return bool(new is not None and new.enabled)

    @staticmethod
    def _copy_mobs(items) -> list:
        return [dict(m) for m in (items or [])]

    # ------------------------------------------------------------ 只读快照
    def intent(self):
        """-> CombatIntent（ActionArbiter 唯一可读入口；本步只读，不接管判定）。

        注意: 先在锁内取目标状态, 再在锁外取 owns_movement(它自己会拿锁), 避免嵌套加锁。
        """
        from combat.intent import CombatIntent
        with self._lock:
            target = self._target
            status = str(self._target_status or "searching")
            actionable = target is not None and status == "locked"
            unreach = getattr(self, "_target_unreachable_since", None) is not None
        return CombatIntent(
            target_status=status,
            has_target=target is not None,
            can_attack=bool(actionable),
            unreachable=bool(unreach),
            owns_movement=bool(self.owns_movement),
            route_first_attack=bool(getattr(self, "route_first_attack", True)),
        )

    def perception_snapshot(self) -> dict:
        """原子读取同一批感知状态；返回副本，UI 不得持有扫描线程对象。"""
        with self._lock:
            target = self._target
            actionable = target is not None and self._target_status == "locked"
            return {
                "anchor": {
                    "xy": self._player_xy,
                    "box": (dict(self._name_box)
                            if self._name_box is not None else None),
                    "score": self._name_score,
                    "miss": self._name_miss,
                    "src": self._anchor_src,
                },
                "nametag2": (dict(self._nt2_last)
                             if self._nt2_last else None),
                "mobs": self._copy_mobs(self._mobs),
                "mobs_all": self._copy_mobs(self._mobs_all),
                "mobs_anchor": self._mobs_anchor,
                "target": dict(target) if target is not None else None,
                "locked_target": (dict(self._locked_target)
                                  if self._locked_target is not None else None),
                "target_status": self._target_status,
                "target_actionable": actionable,
                "target_missing_n": self._target_missing_n,
                "scan_id": self._mobs_scan_id,
                "lock_serial": self._lock_serial,
            }

    def reset_anchor(self) -> None:
        """热更新名字牌模板后清空锚点/先验，下一拍全图重捕。"""
        with self._lock:
            self._player_xy = None
            self._name_box = None
            self._name_miss = 0
            self._name_score = None
            self._nt2_prev = None
            self._nt2_last = None
            self._anchor_src = None

    # ---------- 扫描线程管理 ----------
    def _ensure_scan_worker(self) -> None:
        """确保扫描线程在跑 (幂等)。检测器热替换/启动时调用。"""
        if self.detector is None:
            return
        th = getattr(self, "_worker", None)
        if th is not None and th.is_alive():
            return
        self._scan_stop.clear()
        self._worker = threading.Thread(target=self._scan_worker, daemon=True,
                                        name="mob-scan")
        self._worker.start()

    def set_detector(self, det, cfg: dict = None) -> None:
        """运行中热替换检测器 (UI「重载模板/参数」走这里)。

        必须一起刷新**坐标语义**等派生字段: 换检测器而 _center_coords 不变,
        全图怪框/射程/锁定半径会固定偏 (w/2,h/2)≈30x40px。
        """
        with self._lock:
            old = self.detector
            self.detector = det
            self._center_coords = bool(getattr(det, "center_coords", False)) \
                if det is not None else False
            mo = (cfg or self.cfg or {}).get("mob") or {}
            try:
                hz = max(1.0, float(mo.get("scan_hz", 10) or 10))
                self.mob_scan_hz = hz
                self.scan_s = 1.0 / hz
                self.engage = float(mo.get("engage_range", self.engage))
                self.band_y = float(mo.get("engage_band_y", self.band_y) or self.band_y)
                self.detect_band_y = float(mo.get("detect_band_y",
                                                  self.detect_band_y) or 0)
                self.attack_min_mobs = int(mo.get("attack_min_mobs",
                                                  getattr(self, "attack_min_mobs", 1)) or 1)
            except (TypeError, ValueError):
                pass
        self._ensure_scan_worker()
        if old is not None and old is not det and hasattr(old, "close"):
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 扫描 (独立线程, 与主循环速度解耦) ----------
    def start(self, frame_fn=None) -> None:
        """给扫描线程绑定"最新采集帧"来源 (如 cap.latest 的 frame)。

        扫描线程独立按 scan_hz 跑, 不受主循环速度影响 (导航段式走动时主循环
        只有几 Hz, 会让扫描饿死)。不调用则退回旧行为 (主循环 scan())。
        """
        self._frame_fn = frame_fn
        # 扫描线程: 会话启动时若没模板(或识别关着)是没建的, 这里补上,
        # 之后热重载 detector 也能立刻开始扫
        self._ensure_scan_worker()
        # 锚点线程: **无条件**建 (没有模板时循环内空转, 代价可忽略)。
        # 以前只有 start() 那一刻已有模板才建 -> 运行中热更新名牌/灯泡模板
        # (UI 明确写着"挂机中热更新, 无须重启")永远不生效, 攻击框一直以屏幕中心为基准。
        if self._anchor_worker is None or not self._anchor_worker.is_alive():
            self._anchor_stop.clear()
            self._anchor_worker = threading.Thread(
                target=self._anchor_loop, daemon=True, name="anchor-scan")
            self._anchor_worker.start()
            print(f"[name] 名牌/灯泡扫描 {self.anchor_hz:g}Hz "
                  f"(= 怪物扫描 {getattr(self, 'mob_scan_hz', self.anchor_hz):g}Hz, 同一节奏)")

    def stop(self) -> None:
        """停机: 关扫描线程。

        每次挂机会话都会 new 一个 CombatController (扫描线程在 __init__ 里启动);
        不显式停 -> 线程永远跑 (30Hz 全图模板匹配), 会话开几次就几个线程在抢 CPU,
        主循环被拖到 1-2s/圈 -> 导航判卡误报/起跳等不到重试 ("设置了起跳点不跳")。
        """
        try:
            self._scan_stop.set()
            self._anchor_stop.set()
        except Exception:  # noqa: BLE001
            pass
        # 先摘掉引用: 正在 detect 的线程会在下一轮直接返回, 不会再摸检测器
        det = self.detector
        self.detector = None
        _alive = False
        for worker in (self._worker, self._anchor_worker):
            if worker is not None and worker.is_alive():
                try:
                    worker.join(timeout=1.2)
                except Exception:  # noqa: BLE001
                    pass
                if worker.is_alive():
                    _alive = True
        # 线程没及时退出也要 close: 检测器里是一个 16 线程的 ThreadPoolExecutor,
        # 不 close = 每次会话泄漏 16 个线程。扫描线程此时最多拿到 [] (closed 标记),
        # 不会崩 —— 因为 (1) 已经给扫描加了异常兜底。
        if det is not None and hasattr(det, "close"):
            try:
                det.close()
            except Exception:  # noqa: BLE001
                pass
        if _alive:
            print("[mob] 扫描线程未及时退出(已先关闭检测器, 线程会拿到空结果)")

    def scan(self, frame, now) -> None:
        """主循环调用: 物品拾取 (注入须过门控 -> 留在主循环)"""
        if frame is None or self.itemdet is None:
            return
        if now >= self._next_pick and self.itemdet.detect(frame):
            self._next_pick = now + 0.35
            self.prim.key_tap("pickup")

    def _resolve_anchor(self, frame, anchor=None):
        """返回本批次冻结锚点；没有可靠锚点时使用画面中心。"""
        if anchor is not None:
            return anchor
        xy = self.anchor_snapshot()["xy"]
        if xy is not None:
            return xy
        h, w = frame.shape[:2]
        return w * 0.5, h * 0.5

    def _mob_crop(self, frame, anchor=None):
        """返回扫描子图及偏移；默认整帧交给 MIMI 引擎做全 ROI 匹配。"""
        if self.detector is None:
            return None, 0, 0
        anchor = self._resolve_anchor(frame, anchor)
        if self.detect_range == "full" or self._center_coords:
            return frame, 0, 0
        cx, cy = anchor
        if self.detect_range == "square":
            m = min(max(200.0, self.engage + self.search_margin), 420.0)
            mx = my = m
        else:
            mx = max(40.0, self.engage + self.detect_margin)
            _band = self.band_y if self.band_y > 0 else 320.0
            my = max(40.0, _band + self.detect_margin)
        h, w = frame.shape[:2]
        x0 = max(0, int(cx - mx))
        x1 = min(w, int(cx + mx))
        y0 = max(0, int(cy - my))
        y1 = min(h, int(cy + my))
        if x1 - x0 < 40 or y1 - y0 < 40:
            return frame, 0, 0
        return frame[y0:y1, x0:x1], x0, y0

    def _perf_log(self):
        """每 10 秒打一行 CPU/内存/线程 (卡顿排查用)"""
        try:
            import ctypes
            import ctypes.wintypes as wt

            class _PMC(ctypes.Structure):
                _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            _ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(),
                ctypes.byref(pmc), pmc.cb)
            rss = (pmc.WorkingSetSize / 1e6) if _ok else -1.0
        except Exception:  # noqa: BLE001
            rss = -1.0
        import threading as _th
        _rss = ("-" if rss is None or rss < 0 else "%.0fMB" % rss)
        print(f"[perf] cpu={self._cpu_pct:.0f}%(单核) rss={_rss} "
              f"线程={_th.active_count()} 扫描={self._scan_hz_actual:.1f}Hz"
              f"(设定{1.0 / max(self.scan_s, 1e-6):.0f}Hz) "
              f"det={self._scan_cost_ms:.0f}ms")

    def _scan_worker(self):
        """独立扫描线程: 按 scan_hz 拉最新采集帧 -> 怪物识别 -> 写回。

        与主循环速度解耦 (主循环导航时会阻塞到几 Hz, 会让扫描饿死)。
        """
        # [perf] 基准从这里开始: 第一次打印在 +10s (否则要等 20s)
        self._perf_t = time.time()
        self._perf_wall0 = self._perf_t
        self._perf_cpu0 = time.process_time()
        self._cpu_pct = 0.0
        self._scan_hz_actual = 0.0
        self._scan_cost_ms = 0.0
        while not self._scan_stop.is_set():
            _t0 = time.time()
            frame = None
            _dms = 0.0
            if self._frame_fn is not None:
                try:
                    frame = self._frame_fn()
                except Exception:  # noqa: BLE001
                    frame = None
            if frame is not None:
                _dms = 0.0
                if not self.feat.get("mob", True):
                    # 识别关掉时必须把上一帧的结果清掉: 否则目标/怪列表冻结,
                    # 攻击线程继续对着早已消失的坐标挥空, 导航也按旧怪判定停步
                    with self._lock:
                        if self._mobs or self._mobs_all:
                            self._mobs = []
                            self._mobs_all = []
                            self._clear_locked_target("searching")
                if self.detector is not None and self.feat.get("mob", True):
                    with self._lock:
                        anchor = self._player_xy
                        _gen = self._scan_generation
                    if anchor is None:
                        _h, _w = frame.shape[:2]
                        anchor = (_w * 0.5, _h * 0.5)
                    _d0 = time.time()
                    _c0 = time.thread_time()
                    try:
                        dets = self._detect_once(frame, anchor)
                    except Exception as e:  # noqa: BLE001
                        # 检测器热替换/关闭时的并发异常 (如 "cannot schedule new
                        # futures after shutdown") 不能让整个扫描线程死掉:
                        # 死一次 = 从此再也不识别怪, 而界面毫无报错
                        print(f"[mob] 扫描异常(已忽略, 线程继续): {e!r}")
                        dets = None
                    _dms = (time.time() - _d0) * 1000
                    # 这一扫描的 CPU 估算 (进程级 CPU 会把其它线程的算进来, 会过度限流)
                    try:
                        from core.perfprobe import perf as _perf
                        _perf.add("scan", time.thread_time() - _c0)
                    except Exception:  # noqa: BLE001
                        pass
                    _cms = _dms * self.scan_cpu_factor
                    self._scan_cpu_ms = _cms
                    self._scan_cpu_avg = (_cms if self._scan_cpu_avg <= 0
                                          else self._scan_cpu_avg * 0.8 + _cms * 0.2)
                    if dets is not None and _gen == self._scan_generation:
                        try:
                            self._commit_mobs_scan(dets, anchor)
                        except Exception as e:  # noqa: BLE001
                            print(f"[mob] 提交扫描结果异常(已忽略): {e!r}")
            _dt = time.time() - _t0
            self._scan_cost_ms = _dms
            self._scan_hz_actual = 1.0 / max(_dt, 1e-6)      # 含 sleep 的真实节奏
            try:
                _nowp = time.time()
                if _nowp - getattr(self, "_perf_t", 0.0) > 10.0:
                    _t0p = getattr(self, "_perf_cpu0", None)
                    _w0p = getattr(self, "_perf_wall0", None)
                    _c = time.process_time()
                    if _t0p is not None and _w0p is not None:
                        _dw = max(1e-6, _nowp - _w0p)
                        self._cpu_pct = (_c - _t0p) / _dw * 100.0
                    self._perf_cpu0 = _c
                    self._perf_wall0 = _nowp
                    self._perf_t = _nowp
                    if getattr(self, "_cpu_pct", 0) > 0:
                        self._perf_log()
            except Exception:  # noqa: BLE001
                pass
            # 2026-10-27: 扫描跟不上设定频率时 (模板多/画面大) 留 15% 空闲给主循环,
            # 并每 5s 提示"实际能到多少 Hz", 免得以为设了 30Hz 就是 30Hz。
            _period = self.scan_s
            # ① 周期自适应 (跟不上设定频率 -> 用实测周期, 留 15% 空闲)
            if _dms > 0:
                _need = (_dms / 1000.0) * 1.15
                if _need > _period:
                    _period = _need
            # ② **CPU 预算限流** (核心): 每次扫描消耗 _scan_cpu_avg 毫秒 CPU,
            #    想在 1 秒内只花 budget 秒 CPU -> 频率上限 = budget*1000/_cpu_avg
            if getattr(self, 'scan_cpu_budget', 0) > 0 \
                    and getattr(self, '_scan_cpu_avg', 0.0) > 1.0:
                _max_rate = (float(self.scan_cpu_budget) * 1000.0) / self._scan_cpu_avg
                _budget_period = 1.0 / max(0.5, _max_rate)
                if _budget_period > _period:
                    _period = _budget_period
            if _period > self.scan_s:
                _now = time.time()
                if _now - getattr(self, "_scan_slow_t", 0.0) > 5.0:
                    self._scan_slow_t = _now
                    print(f"[mob] 扫描降频: det={_dms:.0f}ms 估算cpu={self._scan_cpu_avg:.0f}ms/次 "
                          f"预算={self.scan_cpu_budget:g}核 -> 实际 "
                          f"{1.0 / max(_period, 1e-6):.1f}Hz "
                          f"(压模板数或调 mob.scan_cpu_budget)")
            if (frame is not None and self.debug
                    and self._scan_n % 30 == 1):
                _all = self._mobs_all
                _s = max((d["conf"] for d in _all), default=0.0)
                _nm = ",".join(d.get("name", "?") for d in _all[:3])
                _fps = 1000.0 / max(_dt * 1000.0, 1e-6)
                _fe = getattr(self.detector, "_full_every", 1) or 1
                print(f"[mob] 扫描#{self._scan_n} 命中={len(_all)} "
                      f"目标={self._target_status} "
                      f"最高={_s:.2f} [{_nm}] det={_dms:.0f}ms "
                      f"周期={_dt * 1000:.0f}ms/{self.scan_s * 1000:.0f}ms "
                      f"每怪全图≈{_fps / _fe:.1f}Hz")
            # 自限速: 整周期 = 1/scan_hz (跟不上时用实测周期, 保证留出空闲)
            if _dt < _period:
                time.sleep(_period - _dt)
            self._scan_dt_full = time.time() - _t0
            self._scan_hz_actual = 1.0 / max(self._scan_dt_full, 1e-6)

    def _anchor_loop(self):
        """独立锚点线程: 名牌/灯泡按 anchor_hz 刷新，不再被怪物扫描限速。"""
        while not self._anchor_stop.is_set():
            _ac0 = time.thread_time()
            _t0 = time.time()
            frame = None
            if self._frame_fn is not None:
                try:
                    frame = self._frame_fn()
                except Exception:  # noqa: BLE001
                    frame = None
            if frame is not None:
                try:
                    self.track_name(frame)
                except Exception as _e:  # noqa: BLE001
                    if self.debug:
                        print(f"[name] 锚点扫描异常: {_e!r}")
            _dt = time.time() - _t0
            if _dt < self.anchor_s:
                time.sleep(self.anchor_s - _dt)
            try:
                from core.perfprobe import perf as _perf
                _perf.add("anchor", time.thread_time() - _ac0)
            except Exception:  # noqa: BLE001
                pass

    def _detect_once(self, frame, anchor=None):
        """一帧怪物识别 -> [{name,x,y,w,h,conf}] (帧绝对坐标; None=无有效裁剪区)"""
        anchor = self._resolve_anchor(frame, anchor)
        sub, ox, oy = self._mob_crop(frame, anchor)
        if sub is None or getattr(sub, "size", 0) == 0:
            return None
        try:
            dets = self.detector.detect(sub)
        except Exception as e:  # noqa: BLE001
            # 2026-10-24 审查修 P1-4: 以前吞成 dets=[] 并**照常提交**, 于是识别偶发
            # 失败被当成"全场无怪": 目标被标 killed/lost, 而且没有日志可查。
            # 现在返回 None (= 本帧不作数, 调用方跳过提交) + 节流日志。
            self._detect_fail_n += 1
            _now = time.monotonic()
            if _now - self._detect_fail_log_t >= 5.0:
                self._detect_fail_log_t = _now
                print(f"[mob] 识别异常(本帧跳过, 累计 {self._detect_fail_n} 次): {e!r}")
            return None
        for d in dets:
            d["x"] += ox
            d["y"] += oy
            if d.get("box"):
                bx, by, bw, bh = d["box"]
                d["box"] = (bx + ox, by + oy, bw, bh)
        # 检测垂直带: 离角色参考太远的(树冠/天空)直接不算怪 (0=关)
        if self.detect_band_y > 0 and anchor is not None:
            _cy = anchor[1]
            dets = [d for d in dets
                    if abs(self._c(d)[1] - _cy) <= self.detect_band_y]
        return dets

    def _commit_mobs_scan(self, dets, anchor) -> None:
        """原子提交一批怪物结果及同批锚点，再推进目标状态机。"""
        with self._lock:
            self._mobs_all = list(dets)
            self._mobs = list(dets)
            self._scan_n += 1
            self._mobs_scan_id = self._scan_n
            self._mobs_anchor = tuple(anchor) if anchor is not None else None
            if self.tracker_enabled and self.mob_tracker is not None:
                self._commit_tracker_scan(dets, self._mobs_anchor)
            else:
                self._update_target_from_scan(
                    dets, self._mobs_anchor, self._mobs_scan_id)

    def _commit_tracker_scan(self, dets, anchor) -> None:
        """03 §5–§7: 检测批次 -> MobTracker -> TargetSelector -> 单目标快照。"""
        if self._mobs_scan_id <= self._last_tracker_scan_id:
            return
        self._last_tracker_scan_id = self._mobs_scan_id
        now = time.monotonic()
        self.mob_tracker.update(
            dets, now=now, scan_id=self._mobs_scan_id, full_scan=True)
        self._tracks = self.mob_tracker.target_snapshot(now)
        self._apply_tracker_selection(now, anchor)

    def _apply_tracker_selection(self, now, anchor=None) -> None:
        px, py = anchor if anchor is not None else (None, None)
        if px is None:
            with self._lock:
                _xy = self._player_xy
            if _xy is not None:
                px, py = _xy
        facing = self.current_facing()
        selected = None
        if px is not None:
            def _in_box(d, _player_xy, _facing):
                boxes = self._attack_boxes_at(px, py, _facing)
                cx, cy = self._c(d)
                return self._box_contains(boxes.attack, cx, cy)
            selected = self.target_selector.select(
                self.mob_tracker.tracks, (px, py), facing,
                now=now, in_box=_in_box)
        if selected is None:
            self._target = None
            self._locked_target = None
            self._target_status = "searching"
            self._target_fresh = False
            self._target_acquire_n = 0
            self._target_missing_n = 0
            self._target_unreachable_since = None
            return
        d = selected.as_dict()
        d["conf"] = d.get("score", 0.0)
        d["_seen_t"] = float(selected.last_update_ts or now)
        d["_carry_n"] = 0
        old_id = getattr(self._target, "track_id", None) if isinstance(
            self._target, dict) else None
        if old_id != selected.track_id:
            self._lock_serial += 1
            self._target_unreachable_since = None
            self._target_atk = 0
        self._target = d
        self._locked_target = d
        self._target_status = "locked"
        self._target_seen_t = float(selected.last_update_ts or now)
        self._target_carry_n = 0
        self._target_fresh = bool(selected.is_fresh_for_attack)

    # ---------- 目标几何 (统一 YOLO 中心点 / 模板左上角) ----------
    def _c(self, m):
        if self._center_coords:
            return m["x"], m["y"]
        return m["x"] + m["w"] * 0.5, m["y"] + m["h"] * 0.5

    def _box(self, m):
        if self._center_coords:
            return (m["x"] - m["w"] / 2, m["y"] - m["h"] / 2, m["w"], m["h"])
        return (m["x"], m["y"], m["w"], m["h"])

    @staticmethod
    def _dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    def _clear_locked_target(self, status: str) -> None:
        self._scan_generation += 1
        if getattr(self, "mob_tracker", None) is not None:
            try:
                self.mob_tracker.reset()
                if self.target_selector is not None:
                    self.target_selector.reset()
                self._tracks = []
            except Exception:  # noqa: BLE001
                pass
        self._locked_target = None
        self._target = None
        self._target_status = status
        self._target_acquire_n = 0
        self._target_acquire_center = None
        self._target_missing_n = 0
        self._target_atk = 0
        self._target_unreachable_since = None
        self._target_fresh = False

    @property
    def has_active_target(self) -> bool:
        """锁定目标是否仍由状态机持有（短暂漏检期间也保持占用）。"""
        with self._lock:
            return self._locked_target is not None

    @property
    def owns_movement(self) -> bool:
        """路线优先模式下战斗永不冻结导航；非路线模式保留旧占权语义。"""
        if self.route_first_attack:
            return False
        with self._lock:
            return self._target_status in {"acquiring", "missing", "locked"}

    @property
    def target_status(self) -> str:
        """当前 MIMI 目标状态（searching/acquiring/missing/locked/...）。"""
        with self._lock:
            return self._target_status

    def _target_snapshot_locked(self) -> dict:
        """返回攻击线程可直接消费的目标快照。

        可攻击 = 本帧真的有命中 (status=="locked" 且 _target 非空)。
        漏检期 (missing) 只保留 _locked_target 供找回, **不** 让攻击线程出手:
        否则目标消失后还会按 target_lost_frames 挥空若干个扫描周期。
        """
        target = self._target
        status = self._target_status
        now = time.monotonic()
        age = max(0.0, now - self._target_seen_t) \
            if self._target_seen_t > 0.0 else 0.0
        fresh = bool(
            target is not None and status == "locked"
            and (self._target_seen_t <= 0.0
                 or (self._target_fresh
                     and age <= self.tracker_buffer_s
                     and self._target_carry_n < self.target_max_misses)))
        actionable = target is not None and status == "locked" and fresh
        return {
            "target": target,
            "status": status,
            "locked": self._locked_target,
            "actionable": actionable,
            "fresh": fresh,
            "age_s": age,
            "carry_n": self._target_carry_n,
            "missing_n": self._target_missing_n,
            "scan_id": self._mobs_scan_id,
            "lock_serial": self._lock_serial,
        }

    def target_snapshot(self) -> dict:
        """原子读取目标状态，攻击线程不会拿到跨扫描批次的混合字段。"""
        with self._lock:
            return self._target_snapshot_locked()

    def mobs_snapshot(self) -> tuple:
        """原子读取当前怪物列表；UI 绘制只用这一次快照。"""
        with self._lock:
            return list(self._mobs), list(self._mobs_all)

    def _ignored_target(self, mob, now: float) -> bool:
        if (self._ignored_target_center is None
                or now >= self._ignored_target_until):
            self._ignored_target_name = ""
            self._ignored_target_center = None
            self._ignored_target_until = 0.0
            return False
        return (
            str(mob.get("name") or "") == self._ignored_target_name
            and self._dist(self._c(mob), self._ignored_target_center)
            <= max(1.0, self.target_lock_radius)
        )

    def _mark_target_seen(self, target, now: float) -> None:
        """目标新鲜度打点（检测器 _seen_t + MIMI carry 次数）。"""
        try:
            seen = float(target.get("_seen_t") or now)
        except (TypeError, ValueError):
            seen = now
        self._target_seen_t = seen
        try:
            self._target_carry_n = int(target.get("_carry_n", 0) or 0)
        except (TypeError, ValueError):
            self._target_carry_n = 0
        age = max(0.0, now - seen)
        self._target_fresh = bool(
            age <= self.tracker_buffer_s
            and self._target_carry_n < self.target_max_misses)

    def _mob_fresh(self, mob, now: float = None) -> bool:
        """检测项是否新鲜（无 _seen_t 的旧测试桩按 legacy 视为新鲜）。"""
        if mob is None:
            return False
        try:
            seen = float(mob.get("_seen_t") or 0.0)
        except (TypeError, ValueError):
            seen = 0.0
        if seen <= 0.0:
            return True
        _now = time.monotonic() if now is None else float(now)
        if _now - seen > self.tracker_buffer_s:
            return False
        try:
            carry = int(mob.get("_carry_n", 0) or 0)
        except (TypeError, ValueError):
            carry = 0
        return carry < self.target_max_misses

    def _release_unreachable_target(self, now: float) -> None:
        target = self._locked_target or self._target
        if target is None:
            self._clear_locked_target("unreachable")
            return
        self._ignored_target_name = str(target.get("name") or "")
        self._ignored_target_center = self._c(target)
        self._ignored_target_until = now + max(
            0.0, self.target_unreachable_cooldown)
        self._clear_locked_target("unreachable")

    def _update_target_from_scan(self, dets, anchor, scan_id: int):
        """按 MIMI 的目标状态机消费一次真实检测结果。

        路线优先模式下，只有中心落在攻击矩形内的怪才有资格成为目标；左右两侧
        和背后都允许。新目标按 target_acquire_frames 确认；已锁目标只接受同名且
        160px 内的候选。单帧漏检保留 _locked_target 供后续找回，但清空 _target
        (漏检帧不出手)；连续 target_lost_frames 帧找不到才释放。
        同一 scan_id 重复调用不会推进任何帧计数。
        """
        scan_id = int(scan_id)
        if scan_id == self._target_scan_id:
            return self._target
        self._target_scan_id = scan_id
        now = time.monotonic()
        matches = [
            m for m in (dets or [])
            if not self._ignored_target(m, now)
        ]
        if self.route_first_attack:
            matches = [
                m for m in matches
                if self._center_in_engage_at(m, anchor)
            ]

        if self._locked_target is not None:
            previous = self._locked_target
            previous_name = str(previous.get("name") or "")
            previous_center = self._c(previous)
            nearby = [
                m for m in matches
                if str(m.get("name") or "") == previous_name
                and self._dist(self._c(m), previous_center)
                <= self.target_lock_radius
            ]
            if nearby:
                target = min(
                    nearby, key=lambda m: self._dist(self._c(m), previous_center))
                self._locked_target = target
                self._target = target
                self._target_status = "locked"
                self._mark_target_seen(target, now)
                self._target_missing_n = 0
                self._target_acquire_n = 0
                self._target_acquire_center = None
                return target

            # V4/05 新鲜度缓冲: 已锁目标在 tracker_buffer 内允许少量连续漏扫
            # 继续沿用上一帧坐标出手，避免 MIMI 抖动造成 30Hz 目标丢失/重锁震荡。
            # 超过 buffer 或 miss 次数即落到下面的清空/丢失流程。
            _age = (now - self._target_seen_t) if self._target_seen_t > 0 else 1e9
            _miss1 = int(self._target_missing_n) + 1
            if (self._target is not None and self._target_fresh
                    and _age <= self.tracker_buffer_s
                    and _miss1 < max(1, self.target_max_misses)):
                self._target_missing_n = _miss1
                self._target_status = "locked"
                return self._target

            # 单帧漏检: **_target 必须清空** (攻击线程只在 status=locked 时出手)。
            # _locked_target 继续保留, 用于宽限期内的同名 160px 找回;
            # 宽限期过了才释放 (见 target_lost_scans)。若这里保留旧框,
            # 攻击线程会对着已经消失的怪继续挥空 (MIMI 契约: 漏检不攻击)。
            self._target = None
            self._target_status = "missing"
            self._target_fresh = False
            self._target_missing_n += 1
            if self._target_missing_n >= self.target_lost_scans:
                _was_engaged = self._target_atk > 0
                self._clear_locked_target(
                    "killed" if _was_engaged else "lost")
                return None
            return None

        if not matches:
            self._target = None
            self._target_status = "searching"
            self._target_fresh = False
            self._target_acquire_n = 0
            self._target_acquire_center = None
            return None

        target = min(matches, key=lambda m: self._dist(self._c(m), anchor))
        center = self._c(target)
        if (self._target_acquire_center is not None
                and self._dist(center, self._target_acquire_center)
                <= self.target_lock_radius):
            self._target_acquire_n += 1
        else:
            self._target_acquire_n = 1
        self._target_acquire_center = center
        self._target = None
        self._target_status = "acquiring"
        if self._target_acquire_n < self.target_acquire_scans:
            return None

        self._locked_target = target
        self._target = target
        self._target_status = "locked"
        self._mark_target_seen(target, now)
        self._target_unreachable_since = None
        self._target_missing_n = 0
        self._target_acquire_n = 0
        self._target_acquire_center = None
        self._target_atk = 0
        self._lock_serial += 1          # 新目标 -> 攻击线程可立刻打第一下
        return target

    def promote_in_range(self, frame, now: float = None):
        """目标不可用(missing/acquiring)时**立刻**补锁攻击框内最近的怪。

        旧口径: 主循环按"框内有怪"冻结导航, 攻击线程却只认 status=="locked",
        于是怪刚死/被遮挡的那几个扫描周期里: 不走、也不打 = 原地发呆。
        这里在漏检窗口内直接切换, 不等 target_acquire_frames。
        """
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.tracker_enabled:
                if (self._target_status == "locked"
                        and self._target is not None):
                    return self._target
                self._tracks = (self.mob_tracker.target_snapshot(now)
                                if self.mob_tracker is not None else [])
                self._apply_tracker_selection(now)
                return self._target
            if self._target_status == "locked" and self._target is not None:
                return self._target
            # ★ 只接管"原目标丢失(missing)"：acquiring 的确认帧必须保留
            #   (MIMI 契约: 新目标要经过 target_acquire_frames 才出手,
            #    否则同帧切框 = 见怪就砍, 会把刚死/被遮挡的旧框当成新目标)
            if self._target_status != "missing":
                return None
            _lost = self._locked_target
            _lost_name = str((_lost or {}).get("name") or "")
            _lost_c = self._c(_lost) if _lost else None

            def _is_lost(m):
                if _lost is None or _lost_c is None:
                    return False
                return (str(m.get("name") or "") == _lost_name
                        and self._dist(self._c(m), _lost_c)
                        <= max(1.0, self.target_lock_radius))

            matches = [m for m in (self._mobs or [])
                       if not self._ignored_target(m, now) and not _is_lost(m)]
            if self.route_first_attack:
                try:
                    anchor = self._anchor
                except Exception:                      # noqa: BLE001
                    anchor = None
                if anchor is not None:
                    matches = [m for m in matches
                               if self._center_in_engage_at(m, anchor)]
            if not matches:
                return None
            try:
                anchor = self._anchor
            except Exception:                          # noqa: BLE001
                anchor = None
            best = min(matches, key=lambda m: self._dist(
                self._c(m), anchor if anchor is not None else self._c(matches[0])))
            self._locked_target = best
            self._target = best
            self._target_status = "locked"
            self._mark_target_seen(best, now)
            self._target_missing_n = 0
            self._target_acquire_n = 0
            self._target_acquire_center = None
            self._target_unreachable_since = None
            self._target_atk = 0
            self._lock_serial += 1
            return best

    # ---------- 判定 ----------
    def _center_in_range(self, mob, frame, band_y=None) -> bool:
        """MIMI 原版交战判定：目标中心 abs(dx)<=150, abs(dy)<=80。"""
        if frame is None or mob is None or self.engage <= 0:
            return False
        return self._center_in_engage_at(mob, self.ref_pt(frame), band_y)

    def _center_in_engage_at(self, mob, anchor, band_y=None) -> bool:
        """目标中心是否落在交战矩形内（attack ∪ rear，等价旧的左右对称范围）。"""
        if (mob is None or anchor is None or self.engage <= 0
                or not self._mob_fresh(mob)):
            return False
        cx, cy = anchor
        mx, my = self._c(mob)
        boxes = self._attack_boxes_at(cx, cy, self.current_facing(),
                                      band_y=band_y)
        return (self._box_contains(boxes.attack, mx, my)
                or self._box_contains(boxes.rear_attack, mx, my))

    def _overlap(self, m, box):
        """怪框与攻击框的交集面积 (px^2)"""
        bx, by, bw, bh = self._box(m)
        ix = max(0.0, min(box[2], bx + bw) - max(box[0], bx))
        iy = max(0.0, min(box[3], by + bh) - max(box[1], by))
        return ix * iy

    def n_mobs_in_range(self, frame) -> int:
        """中心落入 MIMI 交战矩形的怪数量。"""
        if not self._mobs or frame is None:
            return 0
        return sum(1 for m in self._mobs if self._center_in_range(m, frame))

    def sides_in_range(self, frame, band_y: float = 0.0) -> tuple:
        """攻击框内、重叠达标的怪按左右侧计数 -> (n_left, n_right)

        band_y>0 时用更紧的高度带 (只算"同层够得着"的怪): 停步打/夹怪判定用它,
        上下台阶的怪不该让我们停下挥空。
        """
        if not self._mobs or frame is None:
            return 0, 0
        cx, _ = self.ref_pt(frame)
        nl = nr = 0
        for m in self._mobs:
            if not self._center_in_range(m, frame, band_y=band_y):
                continue
            if self._c(m)[0] < cx:
                nl += 1
            else:
                nr += 1
        return nl, nr

    def nearest_in_range(self, frame):
        """当前锁定目标中心进入 MIMI 交战矩形 -> 检测项 | None。"""
        if not self._center_in_range(self._target, frame):
            return None
        return self._target

    def in_range(self, frame) -> bool:
        """范围内怪 >= 最低攻击怪物数 -> 可打"""
        if not self.attack_on_mob:
            return True
        return self.n_mobs_in_range(frame) >= self.attack_min_mobs

    def travel_due(self, frame, now):
        """无怪赶路: 有移动技能键 且 射程内无怪 -> 轮流返回一个技能键, 否则 None"""
        if not self.travel_keys:
            return None
        if self.n_mobs_in_range(frame) > 0:
            return None
        if now < self._next_travel:
            return None
        self._next_travel = now + self.travel_gap_s
        k = self.travel_keys[self._travel_i % len(self.travel_keys)]
        self._travel_i += 1
        return k

    def mob_near(self, frame) -> bool:
        """攻击框(左右并集)内有怪 (不分朝向, 不受攻击门控影响) — 过渡点清怪判定"""
        return self.n_mobs_in_range(frame) > 0

    def approach_dir(self, frame):
        """锁定目标水平超距时返回接近方向；纵向超带时不横移。"""
        if frame is None or self._target is None or self.engage <= 0:
            return None
        cx, cy = self.ref_pt(frame)
        mx, my = self._c(self._target)
        if abs(my - cy) > (self.band_y if self.band_y > 0 else 80):
            return None
        if abs(mx - cx) <= self.engage:
            return None
        return "right" if mx >= cx else "left"

    def target_delta(self, frame, target=None):
        """当前锁定目标中心相对角色的 (dx,dy)；无目标返回 None。"""
        if target is None:
            target = self._target
        if frame is None or target is None:
            return None
        cx, cy = self.ref_pt(frame)
        mx, my = self._c(target)
        return mx - cx, my - cy

    def tick_unreachable(self, frame, now: float) -> None:
        """攻击线程每 tick 调一次 (2026-10-24 审查修 P0-A)。

        以前 note_target_vertical_unreachable 定义了**没有任何调用者** ->
        mob.target_unreachable_timeout_s/cooldown_s 完全失效: 隔层/隔墙、够不着的怪
        一直占着锁, 旁边能打的选不上, 攻击线程只能空挥到它自然消失。
        """
        if frame is None:
            return
        with self._lock:
            try:
                self.note_target_vertical_unreachable(frame, now)
            except Exception:  # noqa: BLE001 — 释放逻辑不该把攻击线程带崩
                pass

    def note_target_vertical_unreachable(self, frame, now: float) -> bool:
        """MIMI 不纵向追怪；纵向超带持续 3s 后释放并冷却 2s。"""
        delta = self.target_delta(frame)
        if delta is None:
            return False
        _band = self.band_y if self.band_y > 0 else 80
        if abs(delta[1]) <= _band:
            self._target_unreachable_since = None
            return False
        if self.combat_vertical_chase:
            return True
        if self._target_unreachable_since is None:
            self._target_unreachable_since = now
            return True
        if (now - self._target_unreachable_since
                >= self.target_unreachable_timeout):
            print(f"[mob] 目标纵向不可达 {self.target_unreachable_timeout:.1f}s "
                  f"-> 释放并冷却 {self.target_unreachable_cooldown:.1f}s")
            self._release_unreachable_target(now)
        return True

    def ensure_target(self, frame, facing, now, target=None):
        """返回锁定目标是否进入 MIMI 交战矩形。

        是否死亡只由连续扫描帧里目标消失来确认；血条观察器和攻击次数
        都不能在交战中抢走目标。
        """
        if target is None:
            target = self._target
        if target is None:
            return False
        return self._center_in_range(target, frame)

    def target_dir(self, frame, target=None):
        """当前目标的水平方向 ('left'/'right'); 无目标 None (攻击前转身用)"""
        if target is None:
            target = self._target
        if frame is None or target is None:
            return None
        cx, _ = self.ref_pt(frame)
        mx, _ = self._c(target)
        return "right" if mx >= cx else "left"

    def note_attack(self, now, frame, facing, target=None):
        """记录一次锁定目标攻击；目标过近时可返回走杀反向。"""
        if target is None:
            target = self._target
        self._target_atk += 1
        if (now < self._reverse_cd_until or frame is None
                or target is None):
            return None
        cx, cy = self.ref_pt(frame)
        mx, my = self._c(target)
        if self.band_y > 0 and abs(my - cy) > self.band_y:
            return None
        boxes = self._attack_boxes_at(cx, cy, facing)
        if (self._box_contains(boxes.front_skirmish, mx, my)
                or self._box_contains(boxes.rear_skirmish, mx, my)):
              # 目标在右 -> 往左退; 反之往右退 (拉开距离)
              self._reverse_cd_until = now + self.reverse_cd_s
              return "left" if mx >= cx else "right"
        return None

    # ---------- Buff / 攻击时机 ----------
    def buff_due(self, now):
        """到 CD 的 Buff 键 (无则 None)"""
        if not self.buff_keys or now < min(self._buff_next):
            return None
        i = int(min(range(len(self._buff_next)), key=lambda k: self._buff_next[k]))
        cd = (self.buff_cd[i] if i < len(self.buff_cd) else self.buff_default_cd)
        self._buff_next[i] = now + max(1.0, float(cd))
        return self.buff_keys[i]

    def next_attack_ms(self) -> float:
        return max(150.0, self.rng.gauss(self.atk_iv, self.atk_iv * self.atk_jit))
