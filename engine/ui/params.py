# -*- coding: utf-8 -*-
"""UI Mixin: params (从 ui/app.py 拆出)"""
from ui.common import (APP_TITLE, COUNTER_KEYS, FEATURE_KEYS, FEATURE_LABELS, FEATURE_OFF_BY_DEFAULT, JOB_LABELS, JOB_PRESETS, MapGate, NameTagDetector, SAVE_KEYS, load_config, messagebox, os, re, tk)


class ParamsMixin:
    def _init_vars(self, cfg):
        p, m, s, v, mo = (cfg["potion"], cfg["macro"], cfg["safety"], cfg["vision"], cfg.get("mob", {}))
        self.v_min = tk.StringVar(value="0")
        self.v_hp = tk.StringVar(value=str(p["hp_threshold"]))
        self.v_mp = tk.StringVar(value=str(p["mp_threshold"]))
        self.v_pot_cd = tk.StringVar(value=str(p.get("cooldown_ms", 1000)))
        self.v_atk_iv = tk.StringVar(value=str(m["attack_interval_ms"]))
        self.v_atk_jit = tk.StringVar(value=str(m["attack_jitter"]))
        self.v_jump = tk.StringVar(value=f"{m['jump_every_s'][0]:g}, {m['jump_every_s'][1]:g}")
        we = m.get("walk_every_s")
        self.v_walk = tk.StringVar(value="" if not we else f"{we[0]:g}, {we[1]:g}")
        self.v_walk_ms = tk.StringVar(value=str(m.get("walk_ms", 550)))
        self.v_break = tk.StringVar(value=f"{m['break_every_s'][0]:g}, {m['break_every_s'][1]:g}")
        self.v_brs = tk.StringVar(value=f"{m['break_s'][0]:g}, {m['break_s'][1]:g}")
        self.v_map = tk.StringVar(value=str(mo.get("map") or ""))
        self.v_det_conf = tk.StringVar(value=str(mo.get("detect_conf", 0.75)))
        # 2026-11-21: 用户反馈"阈值设置不生效" —— 这几个框以前只写界面变量,
        # 不按「保存」就不会进 self.cfg, 而试认/挂机都读 cfg。加 trace 即时回写内存。
        def _live_cfg(key, var, conv):
            def _cb(*_a):
                try:
                    if not hasattr(self, "cfg") or self.cfg is None:
                        return
                    self.cfg.setdefault("mob", {})[key] = conv(var.get())
                except Exception:  # noqa: BLE001
                    pass
                # 2026-11-24: 光回写 cfg 不够 —— 预览/挂机的检测器早就建好了,
                # 它自己存着 threshold, 不推过去就"设置不生效"。这里 300ms 去抖推送。
                try:
                    _a_prev = getattr(self, "_mob_live_after", None)
                    if _a_prev:
                        self.root.after_cancel(_a_prev)
                    self._mob_live_after = self.root.after(
                        300, self._mob_live_apply)
                except Exception:                  # noqa: BLE001
                    pass
            var.trace_add("write", _cb)
        _live_cfg("detect_conf", self.v_det_conf, float)
        self.v_scan_hz = tk.StringVar(value=str(mo.get("scan_hz", 30)))
        self.v_engage = tk.StringVar(value=str(mo.get("engage_range", 170)))
        self.v_turn_gap = tk.StringVar(value=str(mo.get("turn_gap_s", 1.5)))
        self.v_band = tk.StringVar(value=str(mo.get("engage_band_y", 120)))
        self.v_color = tk.StringVar(value=str(mo.get("color_dist", 0)))
        self.v_flip = tk.BooleanVar(value=bool(mo.get("flip", True)))
        self.v_mob_en = tk.BooleanVar(value=bool(mo.get("enabled", True)))
        self.v_face_first = tk.BooleanVar(
            value=bool(mo.get("face_first_attack", False)))
        # ---- 检测预设 (C1) + 战斗控制 (C3) ----
        self.v_preset = tk.StringVar(value=str(mo.get("preset") or ""))
        self.v_edge_min = tk.StringVar(value=str(mo.get("edge_min", 0.5)))
        self.v_dir_lock = tk.StringVar(value=str(mo.get("direction_lock_s", 0.6)))
        self.v_rev_dist = tk.StringVar(value=str(mo.get("reverse_max_distance", 40)))
        self.v_rev_hold = tk.StringVar(value=str(mo.get("reverse_hold_ms", 300)))
        self.v_rev_cd = tk.StringVar(value=str(mo.get("reverse_cooldown_s", 0.5)))
        self.v_post_obs = tk.StringVar(value=str(mo.get("post_observe_s", 0.4)))
        self.v_nav_hold = tk.StringVar(value=str(mo.get("combat_nav_hold_s", 0.8)))
        # ---- 最低攻击怪物数 / 无怪赶路 ----
        self.v_min_mobs = tk.StringVar(value=str(mo.get("attack_min_mobs", 1)))
        self.v_travel_keys = tk.StringVar(value=str(mo.get("travel_skill_keys") or ""))
        self.v_travel_gap = tk.StringVar(value=str(mo.get("travel_skill_gap_s", 0.6)))
        # ---- 识别引擎 (V104: 界面上直接调 YOLO) ----
        self.v_mob_engine = tk.StringVar(value="mimi")   # 怪物 YOLO 已删除, 只用 MIMI 模板
        self.v_yolo_conf = tk.StringVar(value=str(mo.get("yolo_conf", 0.25)))
        # YOLO 只报 "mob"(没有名字): 单列一条门槛, 防 0.3x 草丛被当怪
        self.v_yolo_unlab = tk.StringVar(
            value=str(mo.get("yolo_unlabeled_min", 0.65)))
        self.v_yolo_persist = tk.StringVar(value=str(mo.get("yolo_persist", 2)))
        self.v_yolo_tiles = tk.StringVar(value=str(mo.get("yolo_tiles", 2)))
        self.v_yolo_min_w = tk.StringVar(value=str(mo.get("yolo_min_w", 40)))
        self.v_yolo_max_w = tk.StringVar(value=str(mo.get("yolo_max_w", 220)))
        # 模板三层校验里的"连续确认帧数" (颜色/边缘复用原有的 v_color / v_edge_min)
        self.v_confirm_frames = tk.StringVar(value=str(mo.get("confirm_frames", 2)))
        for _k, _v, _c in (("detect_conf", self.v_det_conf, float),
                           ("confirm_frames", self.v_confirm_frames, int)):
            try:
                _v.trace_add("write", lambda *_a: self._mob_live_kick())
            except Exception:              # noqa: BLE001
                pass
        # ---- 自动 Buff: 5 个键槽, 各自间隔, 固定长按 (2026-11-23) ----
        _bf = cfg.get("buff") or {}
        _sl = _bf.get("slots") or []
        self.buff_keys = []
        self.buff_ivs = []
        for n in range(5):
            _s = _sl[n] if n < len(_sl) and isinstance(_sl[n], dict) else {}
            self.buff_keys.append(tk.StringVar(value=str(_s.get("key") or "")))
            self.buff_ivs.append(tk.StringVar(value=str(_s.get("interval_s", 60))))
        self.v_buff_hold = tk.StringVar(value=str(_bf.get("hold_ms", 1000)))
        # ---- 宠物自动喂食 (2026-11-23; 开关在控制中心「自动行为」勾选) ----
        _pet = cfg.get("pet") or {}
        self.v_pet_key = tk.StringVar(value=str(_pet.get("key") or ""))
        self.v_pet_hold = tk.StringVar(value=str(_pet.get("hold_ms", 120)))
        self.v_pet_iv = tk.StringVar(value=str(_pet.get("interval_s", 300)))
        self.v_pet_jit = tk.StringVar(value=str(_pet.get("jitter_s", 5)))
        # ---- 自动拾取 (启停在「运行」页勾「自动拾取」; 这里只管"怎么按") ----
        pk = cfg.get("pickup") or {}
        self.v_pk_mode = tk.StringVar(value=str(pk.get("mode") or "tap").strip().lower())
        _pe = pk.get("tap_every_s") or [0.15, 0.35]
        try:
            self.v_pk_every = tk.StringVar(value=f"{float(_pe[0]):g}, {float(_pe[1]):g}")
        except (TypeError, ValueError, IndexError):
            self.v_pk_every = tk.StringVar(value="0.15, 0.35")
        self.v_pk_rel = tk.BooleanVar(value=bool(pk.get("release_on_monster", False)))
        # ---- 怪物状态观察器 (C2 击杀确认) ----
        ob = cfg.get("observer") or {}
        self.v_ob_bar_above = tk.StringVar(value=str(ob.get("hp_bar_above_px", 16)))
        self.v_ob_bar_h = tk.StringVar(value=str(ob.get("hp_bar_height_px", 6)))
        self.v_ob_bar_pad = tk.StringVar(value=str(ob.get("hp_bar_x_pad_px", 4)))
        self.v_ob_bar_sat = tk.StringVar(value=str(ob.get("hp_bar_min_sat", 90)))
        self.v_ob_bar_val = tk.StringVar(value=str(ob.get("hp_bar_min_val", 110)))
        self.v_ob_bar_ratio = tk.StringVar(value=str(ob.get("hp_bar_min_fill_ratio", 0.45)))
        self.v_ob_death = tk.StringVar(value=str(ob.get("death_confirm_frames", 6)))
        self.v_ob_dmg_above = tk.StringVar(value=str(ob.get("damage_above_px", 70)))
        self.v_ob_dmg_val = tk.StringVar(value=str(ob.get("damage_min_val", 235)))
        self.v_ob_dmg_ratio = tk.StringVar(value=str(ob.get("damage_min_pixel_ratio", 0.006)))
        self.v_ob_dmg_hold = tk.StringVar(value=str(ob.get("damage_hold_sec", 0.6)))
        self.v_ob_dmg_pad = tk.StringVar(value=str(ob.get("damage_x_pad_px", 140)))
        pl = cfg.get("player") or {}
        rg = cfg.get("route") or {}
        # ---- 攻击门控 ----
        self.v_attack_on_mob = tk.BooleanVar(value=bool(m.get("attack_on_mob", False)))
        # ---- 门禁恢复延迟 ----
        rd = s.get("resume_delay_s", [0.5, 1.5])
        self.v_resume = tk.StringVar(value=f"{rd[0]:g}, {rd[1]:g}")
        # ---- 名牌定位 ----
        self.v_pl_en = tk.BooleanVar(value=bool(pl.get("enabled", True)))
        self.v_pl_conf = tk.StringVar(value=str(pl.get("conf", 0.75)))
        # ---- 黄点检测 (route_point) ----
        rp = cfg.get("route_point") or {}
        self.v_rp_en = tk.BooleanVar(value=bool(rp.get("enabled", True)))
        self.v_rp_lo = tk.StringVar(value=",".join(str(x) for x in rp.get("hsv_lo", [20, 180, 180])))
        self.v_rp_hi = tk.StringVar(value=",".join(str(x) for x in rp.get("hsv_hi", [38, 255, 255])))
        self.v_rp_min = tk.StringVar(value=str(rp.get("min_area", 3)))
        self.v_rp_max = tk.StringVar(value=str(rp.get("max_area", 400)))
        self.v_rp_cf = tk.StringVar(value=str(rp.get("confirm_frames", 2)))
        self.v_rp_tol = tk.StringVar(value=str(rp.get("tol_px", 6)))
        # ---- 路线导航调参 ----
        self.v_rt_burst = tk.StringVar(value=str(rg.get("burst_ms", 100)))
        self.v_rt_air = tk.StringVar(value=str(rg.get("air_ms", 520)))
        self.v_rt_airg = tk.StringVar(value=str(rg.get("air_grace_s", 0.5)))
        self.v_rt_tolp = tk.StringVar(value=str(rg.get("tol_px", 10)))
        self.v_rt_step_to = tk.StringVar(value=str(rg.get("step_timeout_s", 6.0)))
        self.v_rt_retries = tk.StringVar(value=str(rg.get("max_retries", 2)))
        self.v_rt_edgef = tk.StringVar(value=str(rg.get("max_edge_fails", 2)))
        self.v_rt_pen = tk.StringVar(value=str(rg.get("penalty_cost", 400)))
        self.v_rt_portal = tk.StringVar(value=str(rg.get("portal_key", "up")))
        self.v_rt_tpkey = tk.StringVar(value=str(rg.get("teleport_key", "teleport")))
        self.v_rt_stuck = tk.BooleanVar(value=bool(rg.get("stuck_jump", True)))
        # ---- Buff ----
        bf = cfg.get("buff") or {}
        self.v_bf_keys = tk.StringVar(value=",".join(str(x) for x in (bf.get("keys") or [])))
        self.v_bf_cd = tk.StringVar(value=",".join(str(x) for x in (bf.get("cooldown") or [])))
        self.v_bf_def = tk.StringVar(value=str(bf.get("default_cooldown", 60)))
        # ---- 看门狗 ----
        wd = cfg.get("watchdog") or {}
        self.v_wd_en = tk.BooleanVar(value=bool(wd.get("enable", True)))
        self.v_wd_range = tk.StringVar(value=str(wd.get("range", 10)))
        self.v_wd_to = tk.StringVar(value=str(wd.get("timeout", 10)))
        # ---- 自动卖装 / 任务自动化 ----
        asl = cfg.get("autosell") or {}
        self.v_as_en = tk.BooleanVar(value=bool(asl.get("enabled", False)))
        self.v_as_iv = tk.StringVar(value=str(asl.get("interval_minutes", 60)))
        self.v_as_item = tk.StringVar(value=str(asl.get("item_threshold", 0.9)))
        self.v_as_btn = tk.StringVar(value=str(asl.get("button_threshold", 0.9)))
        tkc = cfg.get("task") or {}
        self.v_tk_en = tk.BooleanVar(value=bool(tkc.get("enabled", False)))
        self.v_tk_front = tk.BooleanVar(value=bool(tkc.get("bring_window_front", False)))
        self.v_tk_dlg = tk.StringVar(value=str(tkc.get("dialog_threshold", 0.5)))
        self.v_tk_btn = tk.StringVar(value=str(tkc.get("button_threshold", 0.9)))
        self.v_tk_npc = tk.StringVar(value=str(tkc.get("npc_threshold", 0.82)))
        self.v_tk_cd = tk.StringVar(value=str(tkc.get("click_cd_s", 0.6)))
        pl = cfg.get("player") or {}
        job_key = str(pl.get("job") or "")
        self.v_job = tk.StringVar(value=JOB_LABELS.get(job_key, job_key or "不联动"))
        self.v_offx = tk.StringVar(value=str(pl.get("offset_x", 0)))
        self.v_offy = tk.StringVar(value=str(pl.get("offset_y", 45)))
        nt = str(pl.get("name_template") or "vision/templates/player/name.png")
        has_nt = os.path.isfile(nt)
        self.v_name_state = tk.StringVar(
            value=(f"{os.path.basename(nt)} ✓ 已截取" if has_nt else "未截取 — 点「框选角色名字」"))
        bt = str(pl.get("bulb_template") or "vision/templates/player/bulb.png")
        has_bt = os.path.isfile(bt)
        self.v_bulb_state = tk.StringVar(
            value=(f"{os.path.basename(bt)} ✓ 已截取 (第二锚点)"
                   if has_bt else "未截取 — 点「框选角色灯泡」(可选, 比名牌稳)"))
        self.v_ov_name = tk.BooleanVar(value=True)
        mm = cfg.get("minimap") or {}
        self.v_map_en = tk.BooleanVar(value=bool(mm.get("enabled", True)))
        self.v_map_enf = tk.BooleanVar(value=bool(mm.get("enforce", False)))
        self.v_map_thr = tk.StringVar(value=str(mm.get("threshold", 0.8)))
        self.v_map_state = tk.StringVar(value="-")
        _rc = cfg.get("reconnect") or {}
        _rc_t = str(_rc.get("template") or "vision/templates/disconnect.png")
        self.v_rc_state = tk.StringVar(
            value=(f"{os.path.basename(_rc_t)} ✓ 已截取"
                   if os.path.isfile(_rc_t) else "未截取 — 点「▶ 截取掉线对话框」"))
        self.v_rl_on = tk.BooleanVar(value=bool(_rc.get("auto_login", False)))
        # 账号/密码不再由本工具输入: 交给**游戏内「自动登录」**(记住账号密码)
        # 「连接」按钮: 模板 + 坐标 (截取后写入; 有模板优先模板匹配, 更稳)
        _cc = _rc.get("connect_click") or [0, 0]
        _ctp = str(_rc.get("connect_template") or "vision/templates/reconnect_connect.png")
        self.v_conn_state = tk.StringVar(
            value=(f"{os.path.basename(_ctp)} ✓ 已截取 ({_cc[0]},{_cc[1]})"
                   if os.path.isfile(_ctp) else "未截取 — 点「▶ 截取连接按钮」"))
        self.v_rl_rec = tk.BooleanVar(value=bool(_rc.get("record_login", False)))
        # 大区/频道/角色 (登录后键盘选择; 0=跳过该步)
        self.v_rl_srv = tk.StringVar(value=str(_rc.get("server_idx", 0) or 0))
        self.v_rl_chan = tk.StringVar(value=str(_rc.get("channel_idx", 0) or 0))
        self.v_rl_char = tk.StringVar(value=str(_rc.get("char_idx", 0) or 0))
        self.v_rl_step_wait = tk.StringVar(value=str(_rc.get("step_wait_s", 1.5)))
        rg = cfg.get("route") or {}
        self.v_rt_en = tk.BooleanVar(value=bool(rg.get("enabled", False)))
        self.v_rt_name = tk.StringVar(value=str(rg.get("file") or "untitled"))
        # 地图别名自动跟随所选路线 (原来这段 trace 挂在已删的旧页里, 删页后要接手,
        # 否则选路线不再同步 v_map -> 本图怪清单挑错)
        def _sync_map_alias(*_a):
            try:
                self.v_map.set(str(self.v_rt_name.get()).strip())
            except Exception:  # noqa: BLE001
                pass
        try:
            self.v_rt_name.trace_add("write", _sync_map_alias)
            _sync_map_alias()
        except Exception:  # noqa: BLE001
            pass
        self.v_rt_src = tk.StringVar(value="")
        self.v_rt_snap = tk.StringVar(value=str(rg.get("snap_dist", 10)))
        self.v_rt_tol = tk.StringVar(value=str(rg.get("walk_tol", 14)))
        self.v_rt_hit_recent = tk.StringVar(value=str(rg.get("hit_recent_s", 1.5)))
        self.v_rt_hit_settle = tk.StringVar(value=str(rg.get("hit_settle_s", 0.4)))
        self.v_rt_mon_clear = tk.BooleanVar(value=bool(rg.get("monster_clear", True)))
        self.v_tmpl = tk.StringVar(value="-")
        self.v_anchor = tk.StringVar(value="锚点: 未运行")
        self.v_pv_fps = tk.StringVar(value="50")   # 预览帧率: PNG 时代只能 10fps(渲染 245ms),
        self.v_ov_roi = tk.BooleanVar(value=True)
        self.v_ov_anchor = tk.BooleanVar(value=True)
        self.v_ov_mob = tk.BooleanVar(value=True)
        self.v_update_ms = tk.StringVar(value=str(v["update_ms"]))
        self.v_ema = tk.StringVar(value=str(v["ema_alpha"]))
        self.v_gate_bad = tk.StringVar(value=str(s["gate_bad_frames"]))
        self.v_gate_good = tk.StringVar(value=str(s["gate_good_frames"]))
        self.v_min_fps = tk.StringVar(value=str(s["min_fps"]))
        self.v_stale = tk.StringVar(value=str(s["stale_s"]))
        self.v_ack = tk.StringVar(value=str(s["max_ack_fail"]))
        feat = cfg.get("features", {})
        self.feat_vars = {
            k: tk.BooleanVar(value=bool(feat.get(k, k not in FEATURE_OFF_BY_DEFAULT)))
            for k in FEATURE_KEYS}
        self.v_lastkey = tk.StringVar(value="—")
        self.v_state = tk.StringVar(value="未运行")
        self.v_stat = tk.StringVar(value="—")
        self.v_cnt = tk.StringVar(value=" ".join(f"{k}=0" for k in COUNTER_KEYS))
        self.v_summary = tk.StringVar(value="-")

    @staticmethod
    def _f(s, name, lo=None, hi=None):
        try:
            x = float(s)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 不是数字: {s!r}")
        if lo is not None and x < lo:
            raise ValueError(f"{name} 不能小于 {lo}")
        if hi is not None and x > hi:
            raise ValueError(f"{name} 不能大于 {hi}")
        return x

    @classmethod
    def _i(cls, s, name, lo=None, hi=None):
        return int(cls._f(s, name, lo, hi))

    @classmethod
    def _pair(cls, s, name, allow_empty=False):
        t = str(s).strip()
        if not t:
            if allow_empty:
                return None
            raise ValueError(f"{name} 不能为空")
        parts = [p for p in t.replace("，", ",").split(",") if p.strip()]
        if len(parts) != 2:
            raise ValueError(f"{name} 需两个数, 逗号分隔: {s!r}")
        a, b = cls._f(parts[0], name), cls._f(parts[1], name)
        if a <= 0 or b <= 0:
            raise ValueError(f"{name} 必须为正")
        return [min(a, b), max(a, b)]

    def _p_potion(self):
        return {"hp_threshold": self._f(self.v_hp.get(), "HP阈值", 0.001, 1.0),
                "mp_threshold": self._f(self.v_mp.get(), "MP阈值", 0.001, 1.0),
                "cooldown_ms": self._i(self.v_pot_cd.get(), "药冷却", 200, 10000)}

    def _p_macro(self):
        return {"attack_interval_ms": self._i(self.v_atk_iv.get(), "攻击间隔", 100, 5000),
                "attack_jitter": self._f(self.v_atk_jit.get(), "攻击抖动", 0.0, 1.0),
                "jump_every_s": self._pair(self.v_jump.get(), "跳跃区间"),
                "walk_every_s": self._pair(self.v_walk.get(), "走动区间", allow_empty=True),
                "walk_ms": self._i(self.v_walk_ms.get(), "走动时长", 50, 5000),
                "break_every_s": self._pair(self.v_break.get(), "休息间隔"),
                "break_s": self._pair(self.v_brs.get(), "休息时长"),
                "attack_on_mob": bool(self.v_attack_on_mob.get())}

    def _p_vision(self):
        # 下限 10ms: 随包配置就是 update_ms=10 (主循环 ~30fps, 实际周期由循环决定);
        # 旧下限 30 会让"配置=10"的用户一保存就被拒 ("识别周期 不能小于 30")
        return {"update_ms": self._i(self.v_update_ms.get(), "识别周期", 10, 2000),
                "ema_alpha": self._f(self.v_ema.get(), "EMA系数", 0.01, 1.0)}

    def _p_safety(self):
        return {"gate_bad_frames": self._i(self.v_gate_bad.get(), "坏帧数", 1, 60),
                "gate_good_frames": self._i(self.v_gate_good.get(), "好帧数", 1, 60),
                "min_fps": self._f(self.v_min_fps.get(), "最低fps", 1, 240),
                "stale_s": self._f(self.v_stale.get(), "陈旧秒", 0.1, 10),
                "max_ack_fail": self._i(self.v_ack.get(), "ACK失败上限", 1, 100),
                "resume_delay_s": self._pair(self.v_resume.get(), "恢复延迟")}

    def _cur_map(self):
        """当前地图 = 当前路线图名 (麦嘟嘟「当前地图」); 无则用地图别名"""
        rt = ""
        try:
            rt = str(self.v_rt_name.get()).strip()
        except Exception:  # noqa: BLE001
            pass
        al = str(self.v_map.get()).strip() if hasattr(self, "v_map") else ""
        return rt or al

    def _mob_map_name(self):
        """怪物识别用的图名: **地图别名优先**, 留空才用当前路线名。

        用途: 按图选怪 (攻略库 map_mobs.json)、手动补怪的归属 (_map_extra.json)。
        为什么别名优先: 界面提示写的就是"手动填=钉死某张图的怪";
        且路线文件名常和攻略库里的地图名不一致 (如 地铁1区 vs 地铁一号线1区)。
        """
        al = str(self.v_map.get()).strip() if hasattr(self, "v_map") else ""
        if al:
            return al
        try:
            return str(self._cur_map() or "")
        except Exception:  # noqa: BLE001
            return ""

    def _p_mob(self):
        mp = str(self.v_map.get()).strip()
        cur = self._cur_map()
        _d = {"enabled": bool(self.v_mob_en.get()),
                # 2026-10-27 修: 以前 cur(当前路线名) 优先 -> 手填的地图别名被静默丢弃,
                # 保存后永远是路线名。改为**手填优先**, 留空才用当前路线名。
                "map": (mp or cur or None),
                "detect_conf": self._f(self.v_det_conf.get(), "怪物置信度", 0.1, 0.99),
                # 同步写一份 mimi_threshold: 检测器/试认/日志都用它, 避免两处不一致
                "mimi_threshold": self._f(self.v_det_conf.get(), "怪物置信度",
                                          0.1, 0.99),
                "scan_hz": self._f(self.v_scan_hz.get(), "扫描频率", 1, 30),
                "engage_range": self._f(self.v_engage.get(), "射程", 20, 1000),
                "engage_band_y": self._f(self.v_band.get(), "高度带", 0, 2000),
                # 感知页保存即视为"用户显式设定" -> 路线加载时不再被逐图 attack_range 覆盖
                "range_explicit": True,
                "color_dist": self._f(self.v_color.get(), "颜色校验", 0.0, 255.0),
                "flip": bool(self.v_flip.get()),
                "face_first_attack": bool(self.v_face_first.get()),
                "turn_gap_s": self._f(self.v_turn_gap.get(), "转身间隔", 0.2, 60),
                "preset": (str(self.v_preset.get()).strip() or None),
                "edge_min": self._f(self.v_edge_min.get(), "边缘阈值", 0.0, 1.0),
                "confirm_frames": self._i(self.v_confirm_frames.get(),
                                          "连续确认帧数", 0, 10),
                "direction_lock_s": self._f(self.v_dir_lock.get(), "朝向锁", 0.0, 30),
                "reverse_max_distance": self._f(self.v_rev_dist.get(), "反向距离", 0, 1000),
                "reverse_hold_ms": self._f(self.v_rev_hold.get(), "反向时长", 50, 2000),
                "reverse_cooldown_s": self._f(self.v_rev_cd.get(), "反向冷却", 0.0, 30),
                "post_observe_s": self._f(self.v_post_obs.get(), "攻击后观察", 0.0, 30),
                "combat_nav_hold_s": self._f(self.v_nav_hold.get(), "战斗压制导航", 0.0, 30),
                "attack_min_mobs": self._i(self.v_min_mobs.get(), "最低攻击怪物数", 1, 50),
                "travel_skill_keys": str(self.v_travel_keys.get()).strip(),
                "travel_skill_gap_s": self._f(self.v_travel_gap.get(), "无怪赶路间隔", 0.05, 10),
                # ---- 识别引擎 (V104) ----
                "engine": "mimi",
                "yolo_conf": self._f(self.v_yolo_conf.get(), "YOLO 置信度", 0.01, 0.99),
                "yolo_unlabeled_min": self._f(self.v_yolo_unlab.get(),
                                               "YOLO 无名单类门槛", 0.1, 0.99),
                "yolo_persist": self._i(self.v_yolo_persist.get(), "YOLO 连续确认帧数", 0, 10),
                "yolo_tiles": self._i(self.v_yolo_tiles.get(), "YOLO 分块", 1, 3),
                "yolo_min_w": self._i(self.v_yolo_min_w.get(), "怪框最小宽", 1, 2000),
                "yolo_max_w": self._i(self.v_yolo_max_w.get(), "怪框最大宽", 2, 4000)}
        # 引擎白名单: 打错字不该静默退化成模板 (用户会以为 YOLO 没生效)
        if _d["engine"] not in ("mimi",):
            raise ValueError(f"识别引擎只能是 mimi / yolo / hybrid / hpbar, "
                             f"现在是 {_d['engine']!r}")
        # 交叉校验: 最小宽 >= 最大宽 -> 所有框都会被过滤掉 ("YOLO 一只都认不出")
        if _d["yolo_min_w"] >= _d["yolo_max_w"]:
            raise ValueError(f"怪框最小宽({_d['yolo_min_w']}) 必须小于 "
                             f"最大宽({_d['yolo_max_w']})")
        return _d

    def _mob_live_kick(self, *_a):
        """控件的 trace -> 300ms 去抖后推送到运行中的检测器"""
        try:
            _prev = getattr(self, "_mob_live_after", None)
            if _prev:
                self.root.after_cancel(_prev)
            self._mob_live_after = self.root.after(300, self._mob_live_apply)
        except Exception:                          # noqa: BLE001
            pass

    def _mob_live_apply(self, *_a):
        """把当前"匹配相似度/确认帧"推到运行中的检测器（预览 + 挂机各一份）"""
        mo = dict((getattr(self, "cfg", None) or {}).get("mob") or {})
        try:
            mo = {**mo, **self._p_mob()}
        except Exception:                          # noqa: BLE001
            pass
        try:
            from vision import moblib as _ml
        except Exception:                          # noqa: BLE001
            return
        done = []
        loop = getattr(getattr(self, "session", None), "loop", None)
        combat = getattr(loop, "combat", None)
        for tag, det in (("预览", getattr(self, "preview_det", None)),
                         ("挂机", getattr(combat, "detector", None))):
            if det is None:
                continue
            try:
                if _ml.apply_detector_cfg(det, mo):
                    done.append(tag)
            except Exception:                      # noqa: BLE001
                pass
        if done:
            try:
                self._append(f"[mob] 阈值实时生效 {mo.get('detect_conf')}"
                             f"（已应用到 {'/'.join(done)}）\n", "head")
            except Exception:                      # noqa: BLE001
                pass
        return done

    def _save_map_thresholds(self):
        """把当前阈值写进本图；写完立刻推到运行中的检测器"""
        _ret = self._save_map_thresholds_impl() if hasattr(
            self, "_save_map_thresholds_impl") else None
        try:
            self._mob_live_apply()
        except Exception:                          # noqa: BLE001
            pass
        return _ret

    def _save_map_thresholds_impl(self):
        """把「阈值/颜色/边缘/确认帧数」写进**当前路线文件**的 params (逐图生效)"""
        try:
            mo = self._p_mob()
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, str(e))
            return
        name = str(((self.cfg.get("route") or {}).get("file")) or "").strip()
        if not name:
            messagebox.showwarning(APP_TITLE, "还没有选择路线, 无法写入本图参数")
            return
        path = os.path.join("routes", name + ".json")
        if not os.path.isfile(path):
            messagebox.showwarning(APP_TITLE, f"路线文件不存在: {path}")
            return
        try:
            from route import RouteMap
            rm = RouteMap.load(path)
            for k in ("detect_conf", "color_dist", "edge_min", "confirm_frames"):
                rm.params[k] = mo[k]
            rm.save(path)
        except Exception as e:  # noqa: BLE001
            messagebox.showwarning(APP_TITLE, f"写入本图参数失败: {e}")
            return
        self._append(
            f"[mob] 已写入本图参数 ({name}): 阈值={mo['detect_conf']} "
            f"颜色={mo['color_dist']} 边缘={mo['edge_min']} "
            f"确认帧={mo['confirm_frames']}\n", "head")
        # 立刻按新值重建检测器 (不用再点重载)
        try:
            self._reload_mob()
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 重载失败: {e!r}\n", "err")

    def _p_observer(self):
        return {"hp_bar_above_px": self._f(self.v_ob_bar_above.get(), "血条上距", 0, 500),
                "hp_bar_height_px": self._f(self.v_ob_bar_h.get(), "血条高", 1, 100),
                "hp_bar_x_pad_px": self._f(self.v_ob_bar_pad.get(), "血条外扩", 0, 200),
                "hp_bar_min_sat": self._i(self.v_ob_bar_sat.get(), "血条饱和", 0, 255),
                "hp_bar_min_val": self._i(self.v_ob_bar_val.get(), "血条亮度", 0, 255),
                "hp_bar_min_fill_ratio": self._f(self.v_ob_bar_ratio.get(), "血条填充比", 0.0, 1.0),
                "death_confirm_frames": self._i(self.v_ob_death.get(), "死亡确认帧", 1, 120),
                "damage_above_px": self._f(self.v_ob_dmg_above.get(), "伤害上距", 0, 500),
                "damage_min_val": self._i(self.v_ob_dmg_val.get(), "伤害亮度", 0, 255),
                "damage_min_pixel_ratio": self._f(self.v_ob_dmg_ratio.get(), "伤害像素比", 0.0, 1.0),
                "damage_hold_sec": self._f(self.v_ob_dmg_hold.get(), "伤害保持", 0.0, 30),
                "damage_x_pad_px": self._f(self.v_ob_dmg_pad.get(), "伤害外扩", 0, 500)}

    def _p_minimap(self):
        return {"enabled": bool(self.v_map_en.get()),
                "enforce": bool(self.v_map_enf.get()),
                "threshold": self._f(self.v_map_thr.get(), "地图阈值", 0.1, 1.0)}

    def _p_player(self):
        disp = str(self.v_job.get()).strip()
        job = next((k for k, v in JOB_LABELS.items() if v == disp), "")
        if job and job not in JOB_PRESETS:
            raise ValueError(f"未知职业: {disp}")
        return {"job": job,
                "enabled": bool(self.v_pl_en.get()),
                "conf": self._f(self.v_pl_conf.get(), "名牌置信度", 0.1, 0.99),
                "offset_x": self._f(self.v_offx.get(), "角色X偏移", -500, 500),
                "offset_y": self._f(self.v_offy.get(), "角色Y偏移", -500, 500)}

    def _p_route_point(self):
        def _hsv(s, name):
            parts = [p for p in str(s).replace("，", ",").split(",") if p.strip()]
            if len(parts) != 3:
                raise ValueError(f"{name} 需三个数 (H,S,V): {s!r}")
            return [int(self._f(p, name, 0, 255)) for p in parts]
        return {"enabled": bool(self.v_rp_en.get()),
                "hsv_lo": _hsv(self.v_rp_lo.get(), "黄点下限"),
                "hsv_hi": _hsv(self.v_rp_hi.get(), "黄点上限"),
                "min_area": self._i(self.v_rp_min.get(), "最小面积", 1, 100000),
                "max_area": self._i(self.v_rp_max.get(), "最大面积", 1, 1000000),
                "confirm_frames": self._i(self.v_rp_cf.get(), "确认帧数", 1, 20),
                "tol_px": self._i(self.v_rp_tol.get(), "两帧容差", 0, 100)}

    def _p_buff(self):
        def _list(s):
            return [p.strip() for p in str(s).replace("，", ",").split(",") if p.strip()]
        def _flist(s):
            return [float(p) for p in _list(s)]
        return {"keys": _list(self.v_bf_keys.get()),
                "cooldown": _flist(self.v_bf_cd.get()),
                "default_cooldown": self._f(self.v_bf_def.get(), "Buff默认冷却", 1, 3600)}

    def _p_watchdog(self):
        return {"enable": bool(self.v_wd_en.get()),
                "range": self._f(self.v_wd_range.get(), "看门狗位移", 0, 2000),
                "timeout": self._f(self.v_wd_to.get(), "看门狗超时", 1, 600)}

    def _p_autosell(self):
        return {"enabled": bool(self.v_as_en.get()),
                "interval_minutes": self._i(self.v_as_iv.get(), "卖装间隔分钟", 1, 1440),
                "item_threshold": self._f(self.v_as_item.get(), "物品阈值", 0.1, 1.0),
                "button_threshold": self._f(self.v_as_btn.get(), "按钮阈值", 0.1, 1.0)}

    def _p_task(self):
        return {"enabled": bool(self.v_tk_en.get()),
                "bring_window_front": bool(self.v_tk_front.get()),
                "dialog_threshold": self._f(self.v_tk_dlg.get(), "对话阈值", 0.1, 1.0),
                "button_threshold": self._f(self.v_tk_btn.get(), "按钮阈值", 0.1, 1.0),
                "npc_threshold": self._f(self.v_tk_npc.get(), "NPC阈值", 0.1, 1.0),
                "click_cd_s": self._f(self.v_tk_cd.get(), "点击冷却", 0.0, 60)}

    def _p_route(self):
        name = str(self.v_rt_name.get()).strip()
        if name and not re.fullmatch(r"[\w\u4e00-\u9fa5-]+", name):
            raise ValueError(f"路线名只能是中文/字母/数字/-/_: {name}")
        return {"enabled": bool(self.v_rt_en.get()),
                "file": name,
                "snap_dist": self._i(self.v_rt_snap.get(), "吸附距离", 2, 50),
                "walk_tol": self._i(self.v_rt_tol.get(), "连接容差", 0, 100),
                "hit_recent_s": self._f(self.v_rt_hit_recent.get(), "受击窗口", 0.0, 30),
                "hit_settle_s": self._f(self.v_rt_hit_settle.get(), "受击停顿", 0.0, 10),
                "monster_clear": bool(self.v_rt_mon_clear.get()),
                "burst_ms": self._i(self.v_rt_burst.get(), "段式爆发", 20, 2000),
                "air_ms": self._i(self.v_rt_air.get(), "起跳保持", 50, 3000),
                "air_grace_s": self._f(self.v_rt_airg.get(), "弧线宽限", 0.0, 10),
                "tol_px": self._i(self.v_rt_tolp.get(), "到达容差", 0, 100),
                "step_timeout_s": self._f(self.v_rt_step_to.get(), "单步超时", 0.5, 120),
                "max_retries": self._i(self.v_rt_retries.get(), "单步重试", 0, 20),
                "max_edge_fails": self._i(self.v_rt_edgef.get(), "边失败上限", 1, 20),
                "penalty_cost": self._i(self.v_rt_pen.get(), "边惩罚成本", 0, 100000),
                "portal_key": str(self.v_rt_portal.get()).strip() or "up",
                "teleport_key": str(self.v_rt_tpkey.get()).strip() or "teleport",
                "stuck_jump": bool(self.v_rt_stuck.get())}

    def _p_feat(self):
        return {k: bool(self.feat_vars[k].get()) for k in FEATURE_KEYS}

    def _p_buff(self):
        """自动 Buff: 5 个键槽 (键 + 各自间隔) + 固定长按时长"""
        slots = []
        for n in range(5):
            key = str(self.buff_keys[n].get() or "").strip()
            try:
                iv = self._f(self.buff_ivs[n].get(), f"Buff{n + 1} 间隔", 1, 86400)
            except (ValueError, TypeError):
                iv = 60.0
            slots.append({"key": key, "interval_s": iv})
        # 旧字段原样带过去 (老配置/老界面还在用 keys+cooldown, 不能丢)
        _old = (self.cfg or {}).get("buff") or {}
        try:
            _dcd = int(self._i(self.v_bf_def.get(), "Buff 默认CD", 1, 86400))
        except (ValueError, TypeError, AttributeError):
            _dcd = int(_old.get("default_cooldown", 60) or 60)
        return {"hold_ms": int(self._i(self.v_buff_hold.get(), "Buff 长按时段".replace("段", "长"), 100, 5000)),
                "slots": slots,
                "keys": list(_old.get("keys") or []),
                "cooldown": list(_old.get("cooldown") or []),
                "default_cooldown": _dcd}
    def _p_pet(self):
        """宠物自动喂食: 按键 / 按键时长 / 间隔 / 抖动 (开关在 features.pet)"""
        key = str(self.v_pet_key.get() or "").strip()
        return {"key": key,
                "hold_ms": int(self._i(self.v_pet_hold.get(), "喂食按键时长", 30, 2000)),
                "interval_s": self._f(self.v_pet_iv.get(), "喂食间隔", 5, 86400),
                "jitter_s": self._f(self.v_pet_jit.get(), "喂食抖动", 0, 3600)}

    def _p_pickup(self):
        """自动拾取 (启停 = 运行页「自动拾取」勾选; 这里只管"怎么按")。"""
        mode = str(self.v_pk_mode.get()).strip().lower() or "tap"
        if mode not in ("tap", "hold"):
            raise ValueError(f"拾取模式只能是 tap(点按) / hold(长按): {mode!r}")
        return {"mode": mode,
                "tap_every_s": self._pick_pair(self.v_pk_every.get(), "点按间隔"),
                "release_on_monster": bool(self.v_pk_rel.get())}

    def _pick_pair(self, s, name):
        """点按间隔: 允许 "0.3" (固定) 或 "0.15, 0.35" (随机区间, 小的自动排前)"""
        parts = [p for p in str(s).replace("，", ",").split(",") if p.strip()]
        if len(parts) == 1:
            v = self._f(parts[0], name, 0.01, 60.0)
            return [v, v]
        return self._pair(s, name)

    def _collect(self):
        """磁盘配置为底 + UI 字段覆盖 -> 完整 cfg (校验失败抛 ValueError)"""
        cfg = load_config()
        cfg["potion"] = {**cfg.get("potion", {}), **self._p_potion()}
        cfg["macro"] = {**cfg.get("macro", {}), **self._p_macro()}
        cfg["vision"] = {**cfg.get("vision", {}), **self._p_vision()}
        cfg["safety"] = {**cfg.get("safety", {}), **self._p_safety()}
        cfg["mob"] = {**cfg.get("mob", {}), **self._p_mob()}
        cfg["minimap"] = {**cfg.get("minimap", {}), **self._p_minimap()}
        cfg["player"] = {**cfg.get("player", {}), **self._p_player()}
        cfg["route"] = {**cfg.get("route", {}), **self._p_route()}
        cfg["observer"] = {**cfg.get("observer", {}), **self._p_observer()}
        cfg["route_point"] = {**cfg.get("route_point", {}), **self._p_route_point()}
        cfg["buff"] = {**cfg.get("buff", {}), **self._p_buff()}
        cfg["watchdog"] = {**cfg.get("watchdog", {}), **self._p_watchdog()}
        cfg["autosell"] = {**cfg.get("autosell", {}), **self._p_autosell()}
        cfg["task"] = {**cfg.get("task", {}), **self._p_task()}
        cfg["reconnect"] = {**cfg.get("reconnect", {}), **self._p_reconnect()}
        cfg["pickup"] = {**cfg.get("pickup", {}), **self._p_pickup()}
        cfg["pet"] = {**cfg.get("pet", {}), **self._p_pet()}
        cfg["buff"] = {**cfg.get("buff", {}), **self._p_buff()}
        cfg["features"] = self._p_feat()
        return cfg

    # ---------------- UI 构建 ----------------
    def _p_reconnect(self):
        """掉线自动重连 (运行页/感知页)。

        账号/密码**不由本工具输入** —— 依赖游戏内「自动登录」(记住账号密码);
        这里只配置: 开关 + 大区/频道/角色 三步怎么选 + 是否录帧校准。
        """
        return {"auto_login": bool(self.v_rl_on.get()),
                "record_login": bool(self.v_rl_rec.get()),
                # 大区/频道/角色: 1 起序号 (0=跳过该步); 键盘选择 = 方向键×(序号-1)+回车
                "server_idx": self._i(self.v_rl_srv.get(), "大区序号", 0, 99),
                "channel_idx": self._i(self.v_rl_chan.get(), "频道序号", 0, 99),
                "char_idx": self._i(self.v_rl_char.get(), "角色序号", 0, 99),
                "step_wait_s": self._f(self.v_rl_step_wait.get(), "每步等待(秒)", 0.3, 10.0)}

    def _refresh_route_badge(self) -> None:
        """一行显示"当前生效来源"：legacy / auto→legacy / newmap <map>[/<方案>]"""
        try:
            import yaml as _y
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            p = os.path.join(os.getcwd(), "config", "farm.yaml")
            if not os.path.exists(p):
                p = os.path.join(root, "config", "farm.yaml")
            d = _y.safe_load(open(p, encoding="utf-8")) or {}
            world = d.get("world") or {}
            route = d.get("route") or {}
            src = str(route.get("source", "auto") or "auto").lower()
            mid = str(world.get("map_id") or "")
            nm = str(route.get("newmap_file") or mid or "")
            tail = mid if (not nm or nm == mid) else f"{mid}/{nm[:8]}"
            if src == "legacy":
                txt = "legacy"
            elif src == "newmap":
                txt = f"newmap {tail}".strip()
            else:
                cand = os.path.join(root, "config", "routes_new", f"{nm or mid}.json")
                txt = (f"auto→newmap {tail}".strip() if os.path.exists(cand)
                       else "auto→legacy")
            self.v_rt_src.set(txt)
        except Exception:                              # noqa: BLE001
            self.v_rt_src.set("-")

    def _save_route_cfg(self, name):
        """route.file 逐键回写 farm.yaml (ruamel 保留注释)"""
        from ruamel.yaml import YAML
        y = YAML()
        y.width = 4096
        y.preserve_quotes = True
        from core.configio import dump_yaml_atomic
        with open("config/farm.yaml", encoding="utf-8") as f:
            data = y.load(f)
        data.setdefault("route", {})["file"] = name
        dump_yaml_atomic("config/farm.yaml", data, y)     # 原子写 (P1-8)
        self.cfg.setdefault("route", {})["file"] = name

    def _refresh_summary(self):
        try:
            cfg = self._collect()
            m, p, mo = cfg["macro"], cfg["potion"], cfg["mob"]
            walk = "关" if not m["walk_every_s"] else f"{m['walk_every_s'][0]:g}-{m['walk_every_s'][1]:g}s"
            self.v_summary.set(
                f"HP<={p['hp_threshold']:.2f}  MP<={p['mp_threshold']:.2f}\n"
                f"攻 {m['attack_interval_ms']}ms±{m['attack_jitter']}\n"
                f"跳 {m['jump_every_s'][0]:g}-{m['jump_every_s'][1]:g}s\n"
                f"走 {walk}  休 {m['break_s'][0]:g}-{m['break_s'][1]:g}s\n"
                f"怪图 {mo.get('map') or '关'}  射程 {mo.get('engage_range'):.0f}px  "
                f"职业 {JOB_LABELS.get(cfg['player'].get('job') or '', cfg['player'].get('job'))}\n"
                f"识别 {cfg['vision']['update_ms']}ms ({1000 / cfg['vision']['update_ms']:.1f}Hz)")
        except ValueError as e:
            self.v_summary.set(f"参数有误:\n{e}")

    @staticmethod
    def _val_eq(old, new) -> bool:
        """数值等价(25 == 25.0, [25,60] == [25.0,60.0]) -> 视为未改动"""
        if isinstance(old, list) and isinstance(new, list):
            return len(old) == len(new) and all(
                ParamsMixin._val_eq(a, b) for a, b in zip(old, new))
        if isinstance(old, bool) or isinstance(new, bool):
            return old is new or old == new
        if isinstance(old, (int, float)) and isinstance(new, (int, float)):
            return float(old) == float(new)
        return old == new

    def _save(self):
        try:
            cfg = self._collect()
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, str(e))
            return
        try:
            from ruamel.yaml import YAML
            from ruamel.yaml.comments import CommentedSeq
            y = YAML()
            y.width = 4096
            y.preserve_quotes = True
            with open("config/farm.yaml", encoding="utf-8") as f:
                data = y.load(f)
            for sec, keys in SAVE_KEYS.items():
                data.setdefault(sec, {})
                for k in keys:
                    # 值未变(数值等价)则不回写 -> 零改动时文件字节不变, 注释/排版零扰动
                    if self._val_eq(data[sec].get(k), cfg[sec][k]):
                        continue
                    v = cfg[sec][k]
                    if isinstance(v, list):
                        # 列表写成行内 [a, b] (不然 ruamel 会展开成多行, 排版变丑)
                        _seq = CommentedSeq(v)
                        _seq.fa.set_flow_style()
                        data[sec][k] = _seq
                    else:
                        data[sec][k] = v
            from core.configio import dump_yaml_atomic
            dump_yaml_atomic("config/farm.yaml", data, y)   # 原子写 (P1-8)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"保存失败: {e}")
            return
        self.cfg = cfg
        # 保存后立刻静态校验 (照 GameAuto 的做法): 有问题当场说, 不阻断保存
        try:
            from farm.runner import validate_config, invalidate_config
            invalidate_config("config/farm.yaml")
            _probs = validate_config(cfg)
        except Exception as _e:  # noqa: BLE001
            _probs = []
            print(f"[cfg] 校验器异常(忽略): {_e!r}")
        if _probs:
            for _p in _probs[:12]:
                self._append(f"[cfg!] {_p}\n", "err")
            if len(_probs) > 12:
                self._append(f"[cfg!] … 还有 {len(_probs) - 12} 条\n", "err")
            try:
                messagebox.showwarning(
                    APP_TITLE,
                    "配置已保存, 但发现 {} 个问题:\n\n{}\n\n"
                    "(不影响保存; 挂机前建议先改掉)".format(
                        len(_probs), "\n".join(_probs[:10])))
            except Exception:  # noqa: BLE001
                pass
        else:
            self._append("[cfg] 静态校验通过\n", "head")
        self.map_gate = MapGate(cfg.get("minimap") or {})
        # M6b: 保存后热更新名牌定位 (offset/conf 生效无须重启/重载)
        pl = cfg.get("player") or {}
        nt_path = pl.get("name_template")
        nd = None
        if pl.get("enabled", True) and nt_path:
            cand = NameTagDetector(nt_path, conf=float(pl.get("conf", 0.75)))
            nd = cand if cand else None
        if self._session_live() and self.session.loop is not None:
            lp = self.session.loop
            lp.combat.namedet = nd
            lp.combat.p_offx = float(pl.get("offset_x", 0))
            lp.combat.p_offy = float(pl.get("offset_y", 45))
        if self.preview_on and not self._session_live():
            self.preview_nt = nd
        self._refresh_summary()
        self._count_templates()
        self._append("[cfg] 已保存 config/farm.yaml (注释保留)\n", "head")

    # ---------------- 启停 ----------------
    def _auto_key_warnings(self, cfg):
        """检查 Buff/宠物 按键设置, 返回要在日志里明说的提示列表

        用户最常见的两个坑:
          ① 填了键, 但没勾「自动加Buff / 宠物自动喂食」-> 永远不会按
          ② 键名写法不对 (填 9 / a / f9) -> 注入层认不出 -> 静默失效
        这里在启动/保存时一次性说清楚。
        """
        out = []
        try:
            from core.keynames import validate
        except Exception:  # noqa: BLE001
            return out
        feat = cfg.get("features") or {}
        buff = cfg.get("buff") or {}
        slots = [s for s in (buff.get("slots") or []) if isinstance(s, dict)]
        filled = [(i + 1, str(sl.get("key") or "").strip())
                  for i, sl in enumerate(slots) if str(sl.get("key") or "").strip()]
        if filled and not feat.get("buff"):
            out.append(f"[buff] 已填键 {'/'.join(k for _n, k in filled)} "
                       f"但没勾「自动加Buff」-> 不会按 (到控制中心勾上)")
        for n, k in filled:
            canon, ok, msg = validate(k)
            if not ok:
                out.append(f"[buff] 键{n}={k!r} {msg}")
            elif canon != k:
                out.append(f"[buff] 键{n}={k!r} 会按 {canon} 处理")
        pet = cfg.get("pet") or {}
        pkey = str(pet.get("key") or "").strip()
        if pkey:
            canon, ok, msg = validate(pkey)
            if not ok:
                out.append(f"[pet] 喂食键={pkey!r} {msg}")
            elif canon != pkey:
                out.append(f"[pet] 喂食键={pkey!r} 会按 {canon} 处理")
        if pkey and not feat.get("pet"):
            out.append(f"[pet] 已填喂食键 {pkey} 但没勾「宠物自动喂食」-> 不会按")
        return out

    def _persist_quick(self, cfg=None):
        """把 features / pet.enabled / buff.enabled 立刻落盘 (原子写)

        2026-11-23: 用户反馈"设置好了似乎没生效"。原因之一是勾选框只在**运行中**
        才同步到 session.cfg, 不点保存就不会进文件 —— 一重启/一刷新界面就回到旧值。
        现在勾选立刻写盘 (只动 features 与 pet/buff 的开关, 不碰其它字段)。
        """
        try:
            from ruamel.yaml import YAML
            y = YAML()
            y.width = 4096
            y.preserve_quotes = True
            with open("config/farm.yaml", encoding="utf-8") as f:
                data = y.load(f)
            src = cfg if isinstance(cfg, dict) else (self.cfg or {})
            feat = dict((src.get("features") or {}))
            data.setdefault("features", {})
            for k, v in feat.items():
                data["features"][k] = bool(v)
            for sec in ("pet", "buff"):
                if sec in src and isinstance(src[sec], dict):
                    data.setdefault(sec, {})["enabled"] = bool(src[sec]["enabled"])
            # 键位/间隔也要落盘: 否则关掉程序再开, 界面上填的 9/8 又变回空的
            if isinstance(src.get("pet"), dict):
                _p = src["pet"]
                data.setdefault("pet", {})
                for _k in ("key", "hold_ms", "interval_s", "jitter_s"):
                    if _k in _p:
                        data["pet"][_k] = _p[_k]
            if isinstance(src.get("buff"), dict) and src["buff"].get("slots") is not None:
                _b = src["buff"]
                data.setdefault("buff", {})
                from ruamel.yaml.comments import CommentedSeq
                seq = CommentedSeq()
                for sl in (_b.get("slots") or []):
                    d2 = {}
                    d2["key"] = str((sl or {}).get("key") or "")
                    d2["interval_s"] = (sl or {}).get("interval_s", 60)
                    seq.append(d2)
                data["buff"]["slots"] = seq
                if "hold_ms" in _b:
                    data["buff"]["hold_ms"] = _b["hold_ms"]
            from core.configio import dump_yaml_atomic
            dump_yaml_atomic("config/farm.yaml", data, y)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[cfg] 勾选落盘失败(忽略, 本次运行仍生效): {e!r}")
            return False

    # ---------------- 首次启动引导 (P1.5) ----------------
    def _license_bootstrap(self) -> bool:
        """未激活/到期/封禁时, 在主界面开始前弹**模态**激活窗。

        返回值:
            True  -> 已可用（已激活 / 演练模式 / 刚激活成功），继续进主界面
            False -> 用户选择退出（launch() 会销毁窗口并结束进程）
        """
        try:
            from ui import theme as _T
            from core.license import state as _st, status_line as _line, LIC, hwid
        except Exception as _e:                     # noqa: BLE001
            print(f"[lic] 引导页不可用(放行): {_e!r}")
            return True

        st = _st()
        if str(st.get("status")) == "bypass":
            return True
        if st.get("ok") and st.get("status") in ("ok", "warn", "offline"):
            return True

        # —— 模态窗口 ——
        dlg = tk.Toplevel(self.root)
        dlg.title(f"{APP_TITLE} · 激活")
        dlg.configure(bg=_T.BG_APP)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: _quit())

        pad = {"padx": 22}
        tk.Label(dlg, text="首次使用需要激活", bg=_T.BG_APP, fg=_T.TEXT,
                 font=(_T.FONT, 15, "bold")).pack(pady=(18, 2), **pad)
        tk.Label(dlg, text=f"当前状态：{_line(st)}\n{st.get('msg', '')}",
                 bg=_T.BG_APP, fg=_T.TEXT_MUTED, font=_T.F_SM,
                 wraplength=420, justify="left").pack(pady=(0, 10), **pad)

        tk.Label(dlg, text="卡密（KM-XXXX-XXXX-XXXX-XXXX）", bg=_T.BG_APP,
                 fg=_T.TEXT_MUTED, font=_T.F_SM).pack(anchor="w", **pad)
        var = tk.StringVar(value="")
        ent = tk.Entry(dlg, textvariable=var, width=40, font=("Consolas", 12),
                       bg=_T.BG_INPUT, fg=_T.TEXT, relief="flat",
                       insertbackground=_T.ACCENT)
        ent.pack(pady=(2, 6), **pad)
        ent.focus_set()

        tk.Label(dlg, text=f"本机机器码：{hwid()}", bg=_T.BG_APP,
                 fg=_T.TEXT_MUTED, font=_T.F_CAP).pack(anchor="w", **pad)
        tk.Label(dlg, text="月卡 30 天 / 永久卡；1 卡 1 机，换绑 1 次。",
                 bg=_T.BG_APP, fg=_T.TEXT_MUTED, font=_T.F_CAP).pack(anchor="w", **pad)

        msg = tk.Label(dlg, text="", bg=_T.BG_APP, fg=_T.TEXT_MUTED, font=_T.F_SM,
                       wraplength=420, justify="left")
        msg.pack(pady=(8, 0), **pad)

        from ui.widgets import PillButton as _PB
        row = tk.Frame(dlg, bg=_T.BG_APP)
        row.pack(pady=(10, 16), **pad)
        result = {"ok": False}

        def _do():
            card = str(var.get() or "").strip()
            if not card:
                msg.configure(text="卡密不能为空", fg=_T.DANGER)
                return
            msg.configure(text="正在连接授权服务器…", fg=_T.TEXT_MUTED)
            try:
                dlg.update_idletasks()
            except Exception:                        # noqa: BLE001
                pass
            r = LIC.activate(card)
            if r.get("ok"):
                result["ok"] = True
                msg.configure(text=f"{r.get('msg')}（{_line(LIC.state())}）", fg=_T.OK)
                self._append(f"[lic] 激活成功: {_line(LIC.state())}\n", "head")
                try:
                    self._license_refresh()
                except Exception:                    # noqa: BLE001
                    pass
                dlg.after(700, dlg.destroy)
            else:
                msg.configure(text=str(r.get("msg") or "激活失败"), fg=_T.DANGER)
                self._append(f"[lic] 激活失败: {r.get('msg')}\n", "err")

        def _quit():
            result["ok"] = False
            dlg.destroy()

        _PB(row, "🔑  激活并进入", command=_do, kind="accent",
            width=150, height=34).pack(side="left")
        _PB(row, "退出", command=_quit, kind="ghost",
            width=90, height=34).pack(side="left", padx=(10, 0))
        ent.bind("<Return>", lambda _e: _do())

        try:
            dlg.grab_set()
            dlg.update_idletasks()
            # 居中到主窗
            x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dlg.winfo_width()) // 2)
            y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dlg.winfo_height()) // 3)
            dlg.geometry(f"+{x}+{y}")
            self.root.wait_window(dlg)
        except Exception as e:                       # noqa: BLE001
            print(f"[lic] 引导窗异常(放行): {e!r}")
            return True
        return bool(result["ok"])

    # ---------------- 授权 / 卡密 (P1) ----------------
    def _license_refresh(self):
        try:
            from ui import theme as _T
            from core.license import state as _st, status_line as _line
            st = _st()
            lbl = getattr(self, "lbl_lic_state", None)
            if lbl is not None:
                lbl.configure(text=f"授权: {_line(st)}\n{st.get('msg', '')}",
                              fg=(_T.OK if st.get("ok") else _T.DANGER))
            if hasattr(self, "v_lic"):
                self.v_lic.set(_line(st))
            self._append(f"[lic] {_line(st)} — {st.get('msg', '')}\n", "head")
        except Exception as e:                       # noqa: BLE001
            self._append(f"[lic] 读取授权状态失败: {e!r}\n", "err")

    def _license_dialog(self):
        """输入卡密 -> 激活；成功写本地 DPAPI 缓存并立刻刷新界面"""
        try:
            from ui import theme as _T
            from core.license import LIC, hwid, status_line
        except Exception as e:                       # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"授权模块不可用: {e!r}")
            return
        dlg = tk.Toplevel(self.root)
        dlg.title(f"{APP_TITLE} · 输入卡密")
        dlg.configure(bg=_T.BG_APP)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        tk.Label(dlg, text="请输入卡密（形如 KM-XXXX-XXXX-XXXX-XXXX）",
                 bg=_T.BG_APP, fg=_T.TEXT, font=_T.F_BODY).pack(padx=18, pady=(14, 4))
        var = tk.StringVar(value="")
        ent = tk.Entry(dlg, textvariable=var, width=34, font=("Consolas", 11),
                       bg=_T.BG_INPUT, fg=_T.TEXT, relief="flat",
                       insertbackground=_T.ACCENT)
        ent.pack(padx=18, pady=4)
        ent.focus_set()
        tk.Label(dlg, text=f"本机机器码: {hwid()}", bg=_T.BG_APP, fg=_T.TEXT_MUTED,
                 font=_T.F_CAP).pack(padx=18, pady=(2, 0))
        msg = tk.Label(dlg, text="", bg=_T.BG_APP, fg=_T.TEXT_MUTED, font=_T.F_SM,
                       wraplength=360, justify="left")
        msg.pack(padx=18, pady=(6, 0))

        def _do():
            card = str(var.get() or "").strip()
            if not card:
                msg.configure(text="卡密不能为空", fg=_T.DANGER)
                return
            msg.configure(text="正在连接授权服务器…", fg=_T.TEXT_MUTED)
            try:
                dlg.update_idletasks()
            except Exception:                        # noqa: BLE001
                pass
            r = LIC.activate(card)
            if r.get("ok"):
                st = LIC.state()
                msg.configure(text=f"{r.get('msg')}（{status_line(st)}）", fg=_T.OK)
                self._append(f"[lic] 激活成功: {status_line(st)}\n", "head")
                self._license_refresh()
                dlg.after(900, dlg.destroy)
            else:
                msg.configure(text=str(r.get("msg") or "激活失败"), fg=_T.DANGER)
                self._append(f"[lic] 激活失败: {r.get('msg')}\n", "err")

        from ui.widgets import PillButton as _PB
        _PB(dlg, "激活", command=_do, kind="accent", width=110, height=32).pack(pady=(8, 0))
        _PB(dlg, "取消", command=dlg.destroy, kind="ghost", width=90, height=28).pack(pady=(6, 14))
        ent.bind("<Return>", lambda _e: _do())

    def _license_rebind(self):
        from core.license import LIC
        if not messagebox.askyesno(
                APP_TITLE,
                "换绑会把本卡绑定到**这台**机器，每张卡只允许 1 次。\n确认换绑到本机吗？"):
            return
        r = LIC.rebind()
        if r.get("ok"):
            self._append(f"[lic] {r.get('msg')}\n", "head")
            messagebox.showinfo(APP_TITLE, str(r.get("msg")))
            self._license_refresh()
        else:
            self._append(f"[lic] 换绑失败: {r.get('msg')}\n", "err")
            messagebox.showwarning(APP_TITLE, str(r.get("msg")))

    def _feat_toggled(self, key):
        val = bool(self.feat_vars[key].get())
        # 内存 cfg 也更新 (未运行时 _start 会用它; 刷新界面不会把勾选冲掉)
        try:
            self.cfg = self.cfg or {}
            self.cfg.setdefault("features", {})[key] = val
            if key in ("pet", "buff"):
                self.cfg.setdefault(key, {})["enabled"] = val
        except Exception:  # noqa: BLE001
            pass
        self._persist_quick()
        if self._session_live() and self.session is not None:
            self.session.cfg.setdefault("features", {})[key] = val
            # 宠物喂食: features.pet 是线程每轮的判断依据; 同时把 pet 段同步过去
            if key == "buff":
                try:
                    if self.session.loop is not None:
                        self.session.loop._feat["buff"] = val
                except Exception:  # noqa: BLE001
                    pass
            if key == "pet":
                try:
                    self.session.cfg.setdefault("pet", {})["enabled"] = val
                    if self.session.loop is not None:
                        self.session.loop._feat["pet"] = val
                        self.session.loop._pet_cfg = dict(
                            self.session.cfg.get("pet") or {})
                        self.session.loop._pet_next = 0.0   # 打开后立刻喂一次
                except Exception:  # noqa: BLE001
                    pass
            self._append(f"[feat] {FEATURE_LABELS[key]} -> {'开' if val else '关'} (即时)\n", "head")

