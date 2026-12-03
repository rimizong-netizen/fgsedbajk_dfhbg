# -*- coding: utf-8 -*-
"""UI Mixin: preview (从 ui/app.py 拆出)"""
from core.capture import shared as _shared_capture
from ui.common import (APP_TITLE, CaptureThread, Decision, Extractor, JOB_LABELS, JOB_PRESETS, MapGate, NameTagDetector, ROI_COLORS, Tip, WindowAnchor, base64, cv2, filedialog, imread_u, load_config, messagebox, os, threading, time, tk, ttk)


class PreviewMixin:
    def _count_templates(self):
        """只读: 本图怪清单里一共多少张模板 (与挂机/预览实际加载的帧库一致)"""
        try:
            from vision import moblib
            from vision.mimi_mob import DEATH_RE, MimiMobDetector
            lib = moblib.lib_dir(self.cfg)
            if not lib:
                self.v_tmpl.set("0 (无帧库)")
                return
            sel = moblib.get_selection(lib)
            dirs = [d for d in os.listdir(lib)
                    if os.path.isdir(os.path.join(lib, d)) and not d.startswith("_")]
            if sel:
                dirs = [d for d in dirs
                        if any(MimiMobDetector.dir_match(str(s), d) for s in sel)]
            n = 0
            for d in dirs:
                n += len([f for f in os.listdir(os.path.join(lib, d))
                          if f.lower().endswith(".png") and not DEATH_RE.search(f)])
            self.v_tmpl.set(str(n))
        except Exception:
            self.v_tmpl.set("?")

    def _build_detector(self, cfg):
        """预览用检测器: 与挂机(combat.controller)完全同库同参

        (以前预览页另造检测器并硬编码旧模板目录, 与挂机结果不一致; 现在统一走 moblib)
        """
        from vision import moblib
        mo = cfg.get("mob") or {}
        if not mo.get("enabled"):
            return None
        # 与挂机**同库同参** (唯一入口): 新 MIMI 引擎 + 帧库 mob/_frames
        moblib.ensure_selection(cfg, self._mob_map_name()
                                or str(self._cur_map() or ""))
        _ex = []
        try:
            for _lv in (True, False):
                _r = self._roi_rect_px("minimap", _lv)
                if _r:
                    _ex = [tuple(int(v) for v in _r)]
                    break
        except Exception:  # noqa: BLE001
            _ex = []
        # 2026-10-27 修: 以前这里用的是 self.cfg (界面保存前的旧值), 传进来的
        # cfg (刚填的表单) 只用来判断 enabled -> "改了阈值/参数点重载不生效"。
        # 预览只需要看到框, 不用 YOLO 融合 (省 60% CPU)
        try:
            cfg = dict(cfg or {})
            _mob = dict(cfg.get("mob") or {})
            if str(_mob.get("engine", "")).lower() in ("hybrid", "yolo"):
                _mob["engine"] = "mimi"
                cfg["mob"] = _mob
        except Exception:  # noqa: BLE001
            pass
        det = moblib.make_detector(cfg, selected_only=True, exclude=_ex)
        if det:
            self._append(f"[预览] 检测器: 库={moblib.lib_dir(cfg)} "
                         f"模板 {det.count} 张 ({len(det.loaded_dirs)} 种) "
                         f"阈值={det.threshold} 缩放={sorted({t[3] for t in det.templates})}\n",
                         "head")
        else:
            self._append("[预览] 没有可用怪物模板 -> 识别关闭 "
                         "(检查 mob/_frames 是否存在)\n", "err")
        return det if det else None

    def _reload_mob(self):
        """按当前表单重载怪物参数，并把检测器热更新到运行中的会话。"""
        try:
            mo = self._p_mob()
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, str(e))
            return False
        self._count_templates()
        # 先把表单值写回内存配置, 再建检测器 (顺序反了会用到旧值)
        self.cfg.setdefault("mob", {}).update(mo)
        # **必须用完整 cfg**: 只传 {"mob": mo} 会丢 mob.lib_dir/_map，find_lib 找不到库
        # -> 检测器直接 None, 表现就是"加了模板也不生效" (2026-11-22 实测)
        def _full():
            _c = dict(self.cfg)
            _c["mob"] = {**dict(self.cfg.get("mob") or {}), **mo}
            _c["route"] = dict(self.cfg.get("route") or {})
            return _c
        det = self._build_detector(_full())
        if self._session_live():
            loop = self.session.loop
            if loop is not None:
                # 走 set_detector(): 一起刷新 _center_coords/scan_s/射程/高度带,
                # 并**补建扫描线程**(会话启动时没模板是没建的, 直接赋属性等于没装)
                loop.combat.set_detector(det, _full())
                _sb = mo.get("stand_band_y")
                if _sb is not None and float(_sb) > 0:
                    loop.stand_band_y = float(_sb)
                # turn_gap 已由 set_detector 同步
                # 标记"射程/高度带是用户显式设的": 之后重新加载路线不再被 attack_range 覆盖
                loop.range_explicit = True
                self.session.cfg.setdefault("mob", {}).update(mo)
                self.session.cfg.setdefault("features", {})["mob"] = bool(mo["enabled"])
                self.feat_vars["mob"].set(bool(mo["enabled"]))
        # 预览**另造一份**检测器: 之前预览和运行中的会话共用同一个对象,
        # 关预览时 _pv_close() 会 close() 它 -> 会话侧的 detect() 直接返回 [],
        # **怪物识别静默死亡** (界面毫无报错)。这里两份各管各的。
        pdet = self._build_detector(_full())
        _old_pv = self.preview_det
        self.preview_det = pdet
        if _old_pv is not None and _old_pv is not pdet:
            try:
                _old_pv.close()          # 旧的预览检测器 -> 释放线程池
            except Exception:  # noqa: BLE001
                pass
        n = det.count if det else 0
        # 打印**检测器实际阈值**: 和引擎横幅同一个数, 不再打印表单值
        _eff = (f"{det.threshold:.2f}" if det is not None
                else f"{mo['detect_conf']}")
        self._append(f"[mob] 参数/模板已重载: map={mo['map']} 模板={n} "
                     f"阈值={_eff} hz={mo['scan_hz']} "
                     f"射程={mo['engage_range']:.0f}\n",
                     "head" if n else "err")
        # 重载只改当前会话: 与磁盘不一致时明确提示, 否则用户会以为已经保存
        try:
            _disk = {}
            from core.configio import load_yaml_safe
            _d = load_yaml_safe("config/farm.yaml", {}) or {}
            _disk = _d.get("mob") or {}
        except Exception:  # noqa: BLE001
            _disk = {}
        if _disk:
            _chg = [k for k in mo
                    if k in _disk and _disk.get(k) != mo.get(k)]
            if _chg:
                self._append(
                    f"[mob] 注意: 以上改动只作用于本次运行; 想永久保存请点「保存」"
                    f" (未落盘的项: {', '.join(sorted(_chg)[:6])}"
                    f"{' …' if len(_chg) > 6 else ''})\n", "head")
        if self._session_live() and n == 0:
            self._append("[mob] 无模板 -> 转身功能停用\n", "err")

        return True
    def _seed_map_gate(self):
        """把当前画面的小地图 ROI 存为门禁模板 (无采集时回退校准帧)"""
        try:
            mmp = self._p_minimap()
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, str(e))
            return
        merged = {**load_config().get("minimap", {}), **mmp}
        gate = MapGate(merged)
        frame, dec, cap = None, None, None
        if self._session_live() and self.session.loop is not None:
            cap, dec = self.session.cap, self.session.loop.dec
        elif self.preview_on and self.preview_own and self.preview_dec is not None:
            cap, dec = self.preview_cap, self.preview_dec
        if cap is not None:
            frame, _, _ = cap.latest()
        if frame is None or dec is None or dec.box is None:
            frame = cv2.imread(os.path.join("frames", "calib_0.png"))
            if frame is None:
                messagebox.showerror(APP_TITLE, "无可用画面 (预览/挂机/校准帧均取不到)")
                return
            dec = Decision(WindowAnchor(), Extractor(), load_config())
            for _ in range(6):
                dec.update(frame)
            if dec.box is None:
                messagebox.showerror(APP_TITLE, "校准帧锚点失败, 无法播种")
                return
        if not gate.seed(frame, dec):
            messagebox.showerror(APP_TITLE, "播种失败 (ROI 越界)")
            return
        self.map_gate = MapGate(merged)
        self.v_map_state.set(f"已播种 ({gate.path})")
        self._append(f"[map] 门禁模板已播种 thr={mmp['threshold']} — 换图后请重新播种\n", "head")

    # ---------------- M6b 角色定位 ----------------
    @staticmethod
    def _pick_box(a, b, geom, fw, fh):
        """canvas 拖框两点 -> 帧坐标框 (缩放/居中偏移换算 + 裁剪到帧内)"""
        scale, ox, oy = geom[:3]
        x0, x1 = sorted(((a[0] - ox) / scale, (b[0] - ox) / scale))
        y0, y1 = sorted(((a[1] - oy) / scale, (b[1] - oy) / scale))
        return (max(0, int(x0)), max(0, int(y0)),
                min(fw, int(x1)), min(fh, int(y1)))

    def _job_selected(self, _evt=None):
        """职业下拉联动: 按职业预设填充怪物感知页 射程/高度带 (可再手调)"""
        job = next((k for k, v in JOB_LABELS.items() if v == str(self.v_job.get()).strip()), "")
        pr = JOB_PRESETS.get(job)
        if not pr:
            return
        self.v_engage.set(str(pr[0]))
        self.v_band.set(str(pr[1]))
        self._append(f"[player] 职业 {JOB_LABELS[job]} 预设已填充: "
                     f"射程 {pr[0]}px 高度带 {pr[1]}px (可手调后保存)\n", "head")

    def _pick_toggle(self):
        """框选角色名字: 弹 1:1 大图窗口 (预览太小画不准) -> 拖框 -> 存模板并回验"""
        if self._pick_active:
            if self._pick_win is not None:
                self._pick_win.lift()
                self._pick_win.focus_force()
            return
        if not self._pv_ensure_live("框选角色名字"):
            return
        self._pick_start(self._pv_live_frame().copy())

    def _pick_bulb_toggle(self):
        """框选角色头顶灯泡 (第二锚点): 同 1:1 大图窗口, 拖框圈住灯泡。

        灯泡是高对比固定图标: 宠物/怪把名牌压住时它常常还看得见 -> 两个锚点互为备份,
        偏移在运行中自动标定 (不用手调)。
        """
        if self._pick_active:
            if self._pick_win is not None:
                self._pick_win.lift()
                self._pick_win.focus_force()
            return
        if not self._pv_ensure_live("框选角色灯泡"):
            return
        frame = self._pv_live_frame().copy()
        self._bulb_verify_frame = frame
        self._pick_start(frame, cb=self._on_pick_bulb, btn=self.btn_bulb,
                         title="框选角色灯泡 — 拖框圈住角色头顶的灯泡 (滚轮/滚动条找角色, 右键/Esc 取消)",
                         min_size=(6, 6))

    def _on_pick_bulb(self, crop, box):
        """灯泡模板落盘 + 同帧回验 + 挂机中热更新 (清掉自动标定的旧偏移)"""
        path = os.path.join("vision", "templates", "player", "bulb.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not cv2.imwrite(path, crop):
            self._append("[name] 灯泡模板写盘失败\n", "err")
            self._bulb_verify_frame = None
            return
        pl = self.cfg.setdefault("player", {})
        pl["bulb_template"] = path
        fr = self._bulb_verify_frame
        self._bulb_verify_frame = None
        score = 0.0
        if fr is not None:
            det = NameTagDetector(path, conf=0.5)
            hit = det.locate(fr)
            score = hit["conf"] if hit else 0.0
        w, h = box[2] - box[0], box[3] - box[1]
        self.v_bulb_state.set(f"bulb.png ✓ {score:.2f} ({w}x{h})")
        self._append(f"[name] 灯泡模板已保存: {w}x{h}px 回验 {score:.2f} @帧({box[0]},{box[1]}) "
                     f"— 与名牌互为备份/互校验 (偏移自动标定)\n", "head")
        if self._session_live() and self.session.loop is not None:
            lp = self.session.loop
            bd = NameTagDetector(path, conf=float(pl.get("bulb_conf", 0.8)))
            if bd:
                lp.combat.bulbdet = bd
                lp.combat.bulb_off, lp.combat._bulb_off_logged = None, False

    # ---------------- 掉线对话框模板 (reconnect 第1步) ----------------
    def _pick_disconnect(self):
        """框选掉线对话框 -> vision/templates/disconnect.png
        趁掉线画面还在时截 (截完那个画面自己会消失)。"""
        if self._pick_active:
            if self._pick_win is not None:
                self._pick_win.lift()
                self._pick_win.focus_force()
            return
        if not self._pv_ensure_live("框选掉线对话框"):
            return
        frame = self._pv_live_frame().copy()
        self._pick_start(frame, cb=self._on_pick_disconnect, scale=0.5,
                         title="框选掉线对话框 — 圈住整个木牌对话框(含下方【确定】按钮), "
                               "右键/Esc 取消",
                         min_size=(120, 60))

    def _on_pick_disconnect(self, crop, box):
        """掉线模板落盘 + 挂机中热更新检测器"""
        import cv2 as _cv
        path = os.path.join("vision", "templates", "disconnect.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not _cv.imwrite(path, crop):
            self._append("[reconnect] 模板写盘失败\n", "err")
            return
        pl = self.cfg.setdefault("reconnect", {})
        pl["template"] = path
        w, h = box[2] - box[0], box[3] - box[1]
        if hasattr(self, "v_rc_state"):
            self.v_rc_state.set(f"disconnect.png ✓ {w}x{h}")
        self._append(f"[reconnect] 掉线模板已保存: {w}x{h}px @({box[0]},{box[1]}) — "
                     f"挂机中掉线会自动认出并点【确定】\n", "head")
        if self._session_live() and self.session.loop is not None:
            lp = self.session.loop
            dd = getattr(lp, "discdet", None)
            if dd is not None:
                dd.reload()
                lp._recon_on = True
                self._append("[reconnect] 挂机中热更新检测器 ✓\n", "head")

    def _test_disconnect(self):
        """用**当前画面**测一次掉线模板匹配 -> 直接报分数 (判断模板截得对不对, 不必等真掉线)"""
        if not self._pv_ensure_live("测试掉线识别"):
            return
        frame = self._pv_live_frame()
        if frame is None:
            self._append("[reconnect] 测试失败: 没取到画面\n", "err")
            return
        from vision.disconnect import DisconnectDetector
        dd = DisconnectDetector(self.cfg.get("reconnect") or {})
        if not dd.exists:
            self._append("[reconnect] 测试失败: 没有掉线模板 -> 先点「▶ 截取掉线对话框」\n", "err")
            return
        b = dd.best(frame)
        if b is None:
            self._append("[reconnect] 测试失败: 画面不可用\n", "err")
            return
        ok = b["conf"] >= dd.conf
        self._append(
            f"[reconnect] 掉线模板匹配: conf={b['conf']:.3f} (阈值 {dd.conf:.2f}) "
            f"@({b['x']},{b['y']}) {b['w']}x{b['h']} -> "
            + ("能认出 ✓\n" if ok else "认不出 ✗ (模板截错/画面不符 -> 重截「掉线对话框」)\n"),
            "head" if ok else "err")
        # 顺带报【连接】按钮: 层0 "人已在登录界面就自动开跑" 全靠它, 也一并验一下
        _rc = self.cfg.get("reconnect") or {}
        _ctp = str(_rc.get("connect_template") or "")
        if _ctp and os.path.isfile(_ctp):
            _t = imread_u(_ctp, cv2.IMREAD_COLOR)
            _thr = float(_rc.get("connect_thres", 0.8) or 0.8)
            if (_t is not None and frame.shape[0] >= _t.shape[0]
                    and frame.shape[1] >= _t.shape[1]):
                _r = cv2.matchTemplate(frame, _t, cv2.TM_CCOEFF_NORMED)
                _mx = float(cv2.minMaxLoc(_r)[1])
                _ok2 = _mx >= _thr
                self._append(
                    f"[reconnect] 【连接】按钮: conf={_mx:.3f} (阈值 {_thr:.2f}) -> "
                    + ("在登录界面 ✓ (会自动开始登录流程)\n" if _ok2 else
                       "没看到 ✗ (不在登录界面, 或模板过期 -> 重截「连接按钮」)\n"),
                    "head" if _ok2 else "err")

    def _login_now(self):
        """手动**立刻**走一遍登录流程 (不必等掉线对话框) —— 人已经停在登录界面时用。

        和自动触发(层0)做同一件事: 把状态机推进到"点【连接】"这一步。
        """
        if not self._session_live() or self.session.loop is None:
            messagebox.showinfo(APP_TITLE, "先「启动挂机」, 再点这个按钮")
            return
        lp = self.session.loop
        if getattr(lp, "_recon_stage", None) is not None:
            self._append("[reconnect] 已经在登录流程里了\n", "err")
            return
        if not getattr(lp, "_rl_on", False):
            self._append("[reconnect] 自动重连没开 -> 先勾「开启」并保存\n", "err")
            return
        lp.holds.pause("disconnect")
        lp.st["state"] = "DISCONNECT"
        lp._recon_stage = "click_connect"
        lp._recon_until = 0.0
        lp._conn_tries = 0
        lp._conn_deadline = time.monotonic() + 12.0
        lp._ok_cnt = 0
        lp._login_auto_next = time.monotonic() + 20.0
        self._append("[reconnect] 手动触发登录流程: 点【连接】 -> 大区/频道/角色 "
                     "-> 等游戏回来 (HP 有读数)\n", "head")

    def _pick_connect_btn(self):
        """框选登录界面的【连接】按钮 -> vision/templates/reconnect_connect.png
        + 记下中心坐标 (画面=桌面坐标, 可直接点)。"""
        if self._pick_active:
            if self._pick_win is not None:
                self._pick_win.lift()
                self._pick_win.focus_force()
            return
        if not self._pv_ensure_live("框选连接按钮"):
            return
        frame = self._pv_live_frame().copy()
        self._pick_start(frame, cb=self._on_pick_connect,
                         title="框选【连接】按钮 — 圈住那块木牌按钮即可, 右键/Esc 取消",
                         min_size=(40, 18))

    def _on_pick_connect(self, crop, box):
        """连接按钮模板落盘 + 写中心坐标到 reconnect.connect_click"""
        import cv2 as _cv
        path = os.path.join("vision", "templates", "reconnect_connect.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not _cv.imwrite(path, crop):
            self._append("[reconnect] 连接按钮模板写盘失败\n", "err")
            return
        cx, cy = int((box[0] + box[2]) / 2), int((box[1] + box[3]) / 2)
        pl = self.cfg.setdefault("reconnect", {})
        pl["connect_template"] = path
        pl["connect_click"] = [cx, cy]
        w, h = box[2] - box[0], box[3] - box[1]
        if hasattr(self, "v_conn_state"):
            self.v_conn_state.set(f"reconnect_connect.png ✓ {w}x{h} ({cx},{cy})")
        self._append(f"[reconnect] 连接按钮已保存: {w}x{h}px @({cx},{cy}) — "
                     f"掉线后会自动点它 (画面坐标=桌面坐标)\n", "head")

    def _pick_start(self, frame, cb=None, title=None, min_size=(12, 6),
                    preset=None, target=None, btn=None, scale=1.0):
        """框选窗口统一入口: 已在框选中 -> 只把现有窗口提到前面 (绝不叠第二个).

        以前这里没有 `_pick_active` 守卫: 连点两次(第一次没看到窗口/以为没反应)会
        建出第二个 Toplevel 并覆盖 `_pick_win`, 第一个窗口从此关不掉、预览也一直被
        `_pick_active` 冻住 -> 看起来就是"程序卡死"。打开失败也统一复位状态。
        """
        if self._pick_active:
            win = self._pick_win
            if win is not None:
                try:
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                except tk.TclError:
                    pass
            self._append("[ui] 框选窗口已打开 — 先完成/关闭当前框选\n", "err")
            return
        try:
            self._pick_start_inner(frame, cb=cb, title=title, min_size=min_size,
                                   preset=preset, target=target, btn=btn,
                                   scale=scale)
        except Exception as e:  # noqa: BLE001 — 任何异常都不能把 UI 卡在"框选中"
            self._append(f"[ui] 框选窗口打开失败: {e!r}\n", "err")
            try:
                self._pick_end(None)
            except Exception:  # noqa: BLE001
                pass

    def _pick_start_inner(self, frame, cb=None, title=None, min_size=(12, 6),
                          preset=None, target=None, btn=None, scale=1.0):
        """弹出 1:1 原分辨率窗口: 预览缩 ~0.15 名字只剩 16px, 大图+滚动条精确框选

        M8b 泛化: cb=crop,box 完成回调 (非 None = 换用途, 如框选小地图底图);
        默认 cb=None 保持名字模板原行为. preset=(x0,y0,x1,y1) ROI 预选提示框,
        target=(x,y) 初始视口中心 (None=名字模式对准角色/框选模式对准 ROI 或左上)。
        btn=触发按钮 (用于「框选中…」文案与复位, 默认名字按钮)。
        scale=显示缩放 (1.0=1:1)。**裁剪永远取原分辨率帧**, 只是显示缩小 —— 因为
        `tk.PhotoImage(master=self.pv_canvas, data=<PNG>)` 解码 1920x1080 要 **224ms** (实测), 0.5 倍只要
        ~56ms -> 点开不再"卡死"。坐标由 `_pick_box` 按 scale 还原 (误差 ±2px,
        对小地图 40x30 起步的框完全够; 名字模板仍用 1.0)。
        """
        fh, fw = frame.shape[:2]
        _s = max(0.25, min(1.0, float(scale)))
        self._pick_active = True
        self._pick_cb = cb
        self._pick_min = tuple(min_size)
        self._pick_preset = preset
        self._pick_frame = frame                 # 冻结原帧: 所见=所裁 (裁剪取它)
        self._pick_geom = (_s, 0, 0)             # canvas -> 帧坐标换算 (含缩放)
        _disp = frame if _s > 0.999 else cv2.resize(
            frame, None, fx=_s, fy=_s, interpolation=cv2.INTER_AREA)
        dh, dw = _disp.shape[:2]                 # 显示尺寸
        self._pick_a = None
        self._pick_btn = btn if btn is not None else getattr(self, "btn_pick", None)
        if self._pick_btn is not None:
            self._pick_btn_text = str(self._pick_btn.cget("text"))
            self._pick_btn.configure(text="■ 框选中 (大图窗口)")
        else:
            self._pick_btn_text = ""
        win = tk.Toplevel(self.root)
        # 先登记窗口, 后面任何一步失败都能被 _pick_end 正确销毁 (不留孤儿窗口)
        self._pick_win, self._pick_cv = win, None
        win.title(title or "框选角色名字 — 按住左键拖框圈住名字, 滚轮/滚动条找角色, 右键或 Esc 取消")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        vw, vh = max(720, min(1560, sw - 100)), max(480, min(920, sh - 140))
        win.geometry(f"{vw}x{vh}+{max(0, (sw - vw) // 2)}+{max(0, (sh - vh) // 2)}")
        win.transient(self.root)
        fr = ttk.Frame(win)
        fr.pack(fill="both", expand=True, padx=4, pady=4)
        cv = tk.Canvas(fr, bg="#101010", highlightthickness=0,
                       width=vw - 48, height=vh - 56)
        self._pick_cv = cv
        vsb = ttk.Scrollbar(fr, orient="vertical", command=cv.yview)
        hsb = ttk.Scrollbar(fr, orient="horizontal", command=cv.xview)
        cv.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        cv.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        fr.rowconfigure(0, weight=1)
        fr.columnconfigure(0, weight=1)
        cv.configure(scrollregion=(0, 0, dw, dh))
        ok, buf = cv2.imencode(".ppm", _disp)
        if not ok:
            self._pick_end("冻结帧编码失败")
            return
        self._pick_photo = tk.PhotoImage(master=self.pv_canvas, data=buf.tobytes(), format="PPM")
        cv.create_image(dw // 2, dh // 2, image=self._pick_photo)
        if preset is not None:               # ROI 预选提示 (M8b): 黄虚线, 拖框覆盖
            cv.create_rectangle(preset[0] * _s, preset[1] * _s,
                                preset[2] * _s, preset[3] * _s,
                                outline="#ffd400", width=2, dash=(6, 4),
                                tags=("preset",))
        # 初始视口: 名字模式对准角色 (上次命中 > 挂机名牌 > 画面中心, 相机跟随);
        # 框选模式对准 ROI 中心 > 小地图常态的左上角
        if target is not None:
            tx, ty = target
        elif cb is None:
            tgt = self._pv_name
            if tgt is None and self._session_live() and self.session.loop is not None:
                tgt = self.session.loop.combat.anchor_snapshot()["box"]
            tx = tgt["x"] + tgt["w"] * 0.5 if tgt else fw * 0.5
            ty = tgt["y"] + tgt["h"] * 0.5 if tgt else fh * 0.5
        else:
            rect = self._roi_rect_px("minimap")   # 窗口基准; 没锚点退回画面左上
            if rect is not None:
                tx = (rect[0] + rect[2]) * 0.5
                ty = (rect[1] + rect[3]) * 0.5
            else:
                tx, ty = fw * 0.12, fh * 0.12
        # ⚠ 别用 win.update(): 它会把"待处理事件"全跑一遍 (含预览的定时渲染/检测),
        # 实测**在截图时直接卡死** (日志停在"大图窗口已打开"前一行, 用户反馈名牌/底图都卡)。
        # 改成: 只刷布局 + 短轮询等画布几何落定 (最多 ~0.3s), 不跑任何定时任务。
        for _ in range(30):
            try:
                win.update_idletasks()
                if cv.winfo_width() > 100 and cv.winfo_height() > 100:
                    break
            except tk.TclError:
                break
            time.sleep(0.01)
        vw_px, vh_px = cv.winfo_width(), cv.winfo_height()
        cv.xview_moveto(max(0.0, (tx * _s - vw_px * 0.5) / dw))
        cv.yview_moveto(max(0.0, (ty * _s - vh_px * 0.5) / dh))
        cv.bind("<ButtonPress-1>", self._pick_press)
        cv.bind("<B1-Motion>", self._pick_motion)
        cv.bind("<ButtonRelease-1>", self._pick_release)
        cv.bind("<ButtonPress-3>", lambda _e: self._pick_end("已取消框选"))
        cv.bind("<MouseWheel>", self._pick_wheel)
        win.bind("<Escape>", lambda _e: self._pick_end("已取消框选"))
        win.protocol("WM_DELETE_WINDOW", lambda: self._pick_end("已取消框选"))
        self._pick_win, self._pick_cv = win, cv
        if cb is None:
            self._append(f"[name] 大图窗口 {fw}x{fh} (1:1) 已打开 — 拖框圈住角色名字\n", "head")
        else:
            self._append(f"[route] 框选窗口 {fw}x{fh} (1:1) 已打开 — "
                         f"黄虚线=ROI 预选, 拖框圈住整个小地图\n", "head")

    def _pick_wheel(self, ev):
        """滚轮纵向滚动找角色, Shift+滚轮横向"""
        if self._pick_cv is None:
            return
        if ev.state & 0x0001:  # Shift
            self._pick_cv.xview_scroll(-1 if ev.delta > 0 else 1, "units")
        else:
            self._pick_cv.yview_scroll(-1 if ev.delta > 0 else 1, "units")
        return "break"

    def _pick_press(self, ev):
        if self._pick_cv is None:
            return
        x, y = self._pick_cv.canvasx(ev.x), self._pick_cv.canvasy(ev.y)
        self._pick_a = (x, y)
        self._pick_cv.delete("pick")
        self._pick_cv.create_rectangle(x, y, x, y,
                                       outline="#00e5ff", width=2, tags=("pick",))

    def _pick_motion(self, ev):
        if self._pick_a is not None and self._pick_cv is not None:
            x, y = self._pick_cv.canvasx(ev.x), self._pick_cv.canvasy(ev.y)
            self._pick_cv.coords("pick", self._pick_a[0], self._pick_a[1], x, y)

    def _pick_release(self, ev):
        if (self._pick_a is None or self._pick_frame is None or self._pick_geom is None
                or self._pick_cv is None):
            self._pick_end("框选失败 (状态异常), 已复位")
            return
        b = (self._pick_cv.canvasx(ev.x), self._pick_cv.canvasy(ev.y))
        fh, fw = self._pick_frame.shape[:2]
        x0, y0, x1, y1 = self._pick_box(self._pick_a, b, self._pick_geom, fw, fh)
        mw, mh = self._pick_min
        if x1 - x0 < mw or y1 - y0 < mh:     # 名字文本 ~100x18 / 小地图 >= 40x30
            self._pick_end(f"框太小 ({x1 - x0}x{y1 - y0}) < {mw}x{mh}, 已取消 — 重新框选")
            return
        if self._pick_cb is not None:
            # M8b 换用途 (框选小地图底图): 先摘回调再收尾, 防止重入
            crop = self._pick_frame[y0:y1, x0:x1].copy()
            cb = self._pick_cb
            self._pick_end(None)
            cb(crop, (x0, y0, x1, y1))
            return
        crop = self._pick_frame[y0:y1, x0:x1]
        path = os.path.join("vision", "templates", "player", "name.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not cv2.imwrite(path, crop):
            self._pick_end("模板写盘失败")
            return
        # 同帧回验: TM 对同图同框应满分附近, 低分=模板没存对
        det = NameTagDetector(path, conf=0.5)
        hit = det.locate(self._pick_frame)
        score = hit["conf"] if hit else 0.0
        w, h = x1 - x0, y1 - y0
        self.v_name_state.set(f"name.png ✓ {score:.2f} ({w}x{h})")
        self.preview_nt = det
        if score < 0.9:
            self._append(f"[name] 已保存但回验偏低 ({score:.2f}) — 名字可能被遮挡/框偏了, "
                         f"建议重新框选\n", "err")
        else:
            self._append(f"[name] 名字模板已保存: {w}x{h}px 回验 {score:.2f} "
                         f"@帧({x0},{y0}) — 挂机/预览将用它定位角色\n", "head")
        # 挂机中热更新 (无须重启)
        if self._session_live() and self.session.loop is not None:
            lp = self.session.loop
            pl = self.cfg.get("player") or {}
            lp.combat.namedet = NameTagDetector(path, conf=float(pl.get("conf", 0.75)))
            lp.combat.p_offx = float(pl.get("offset_x", 0))
            lp.combat.p_offy = float(pl.get("offset_y", 45))
            lp.combat.reset_anchor()
        self._pick_end(None)

    def _pick_end(self, msg):
        cb, self._pick_cb = self._pick_cb, None
        self._pick_preset = None
        self._pick_active = False
        self._pick_frame = None
        self._pick_geom = None
        self._pick_a = None
        win, self._pick_win = self._pick_win, None
        self._pick_cv = None
        self._pick_photo = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
        btn = getattr(self, "_pick_btn", None)
        if btn is not None:                     # 复位触发按钮的文案 (名字/灯泡各一个)
            try:
                btn.configure(text=getattr(self, "_pick_btn_text", "▶ 框选"))
            except tk.TclError:
                pass
            self._pick_btn = None
        if msg:
            self._append(f"[{'name' if cb is None else 'route'}] {msg}\n", "head")

    # ---------------- 感知: 预览 ----------------
    def _pv_open(self):
        if self.preview_on:
            return
        self.preview_on = True
        self._pv_mobs = []
        self._pv_n = 0
        self._pv_roi_logged = False
        # 后台检测线程: 带蒙版彩色匹配慢, 放主线程会卡/跟不上 -> 后台算, 主线程只画
        # 后台检测线程: 提醒一下 —— 状态在 app.__init__ 里已预建, 所以这里不能再用
        # hasattr 判断 (否则线程永远起不来, 决策/名字检测会退回 UI 线程, 界面就卡)
        if getattr(self, "_pvd_thread", None) is None or not self._pvd_thread.is_alive():
            self._pvd_job = None
            self._pvd_djob = None
            self._pv_dec_hit = None
            self._pvd_anchor = None
            self._pvd_stop.clear()
            self._pvd_thread = threading.Thread(target=self._pvd_worker,
                                                daemon=True, name="pv-det")
            self._pvd_thread.start()
        _bo = getattr(self, "btn_pv_on", None)
        if _bo is not None:
            _bo.configure(state="disabled")
        _bf = getattr(self, "btn_pv_off", None)
        if _bf is not None:
            _bf.configure(state="normal")
        if not self._session_live():
            # 预览页是懒构建的: 先把它的控件建出来 (不切页)
            try:
                self._ensure_named_page("游戏画面预览")
            except Exception:  # noqa: BLE001
                pass
            self.preview_own = True
            self.preview_dec = Decision(WindowAnchor(), Extractor(), self.cfg)
            self.preview_det = self._build_detector(self.cfg)
            pl = self.cfg.get("player") or {}
            self.preview_nt = None
            self.preview_bulb = None
            if pl.get("enabled", True) and pl.get("name_template"):
                nd = NameTagDetector(pl["name_template"], conf=float(pl.get("conf", 0.75)))
                if nd:
                    self.preview_nt = nd
            if pl.get("enabled", True) and pl.get("bulb_template"):
                bd = NameTagDetector(pl["bulb_template"], conf=float(pl.get("bulb_conf", 0.8)))
                if bd:
                    self.preview_bulb = bd
            self.preview_cap = _shared_capture()

            def _go():
                if not self.preview_cap.acquire("preview"):
                    try:
                        self.q.put("[预览] FAIL: 采集卡打不开/无信号 "
                                   "(点「采集体检」看详情)\n")
                    except Exception:                 # noqa: BLE001
                        pass
            threading.Thread(target=_go, daemon=True, name="pv-cap").start()
            self._append("[预览] 已接入共享采集链 (与挂机同一条流, 不再抢设备)\n", "head")
        else:
            self.preview_own = False
            self._append("[预览] 复用挂机会话画面 (零重复算力)\n", "head")
        self._pv_cancel_tick()
        self._pv_after = self.root.after(100, self._pv_tick)

    def _pv_cancel_tick(self):
        """取消已排队的预览 tick (防关闭→重开时残留两条 _pv_tick 链)"""
        _a = getattr(self, "_pv_after", None)
        self._pv_after = None
        if _a is not None:
            try:
                self.root.after_cancel(_a)
            except Exception:  # noqa: BLE001
                pass

    def _pv_close(self):
        if self._pick_active:
            self._pick_end("预览关闭, 框选已取消")
        self._pv_cancel_tick()          # 2026-10-24 审查修: 关预览要停掉 tick 链
        self.preview_on = False
        if self.preview_own and self.preview_cap is not None:
            cap, self.preview_cap = self.preview_cap, None
            # ⚠ 只**注销**自己的消费方, 不关设备: 挂机可能正在读同一条流。
            # 以前这里是 cap.stop() -> 预览一关, 挂机的画面就断了(反之亦然)。
            try:
                cap.release("preview")
            except Exception as e:  # noqa: BLE001
                self._append(f"[预览] 释放采集异常: {e!r}\n", "err")
        self.preview_own = False
        self.preview_dec = None
        det, self.preview_det = self.preview_det, None
        if det is not None:
            try:
                det.close()
            except Exception:  # noqa: BLE001
                pass
        self.btn_pv_on.configure(state="normal")
        self.btn_pv_off.configure(state="disabled")
        self.pv_canvas.delete("img")
        self._photo = None
        self._pv_geom = None
        self._pv_geom_t = 0.0
        self._pv_name = None
        self._pv_bulb = None
        self._pv_msg("预览已关闭 — 点「预览」重新捕获")

    def _pv_live_frame(self, max_age=1.5):
        """当前预览帧 — 仅当画面足够新鲜时返回, 冻结/停更的旧画面返回 None

        (换地图后若预览停更, _pv_geom 里留着的是上一张地图的画面; 用它截底图/框选
         会截到旧图 — 所以截取前必须先过这一关。)
        """
        g = self._pv_geom
        if g is None or (time.monotonic() - getattr(self, "_pv_geom_t", 0.0)) > max_age:
            return None
        return g[3]

    def _pv_ensure_live(self, what=""):
        """截取/框选前确保有实时画面; 没有就(重)开预览。返回 False = 还没画面(调用方提示等待)"""
        if self._pv_live_frame() is not None:
            return True
        # 挂机已停/独立采集已释放: 预览虽"开着"却再也拿不到帧 -> 重开采集链
        if self.preview_on and not self._session_live() and not self.preview_own:
            self._pv_close()
        if not self.preview_on:
            self._pv_open()
            self._append(f"[预览] {what} 无实时画面 -> 已启动预览, "
                         f"等画面出来(1~2秒)再点一次\n", "head")
        else:
            self._append(f"[预览] {what} 画面未就绪/已停更 — 等实时画面出来再点 "
                         f"(不截旧画面)\n", "head")
        return False

    def _pv_detach(self):
        """挂机接管采集卡: 只停"独立采集链", 保持预览渲染 (改读挂机会话帧)"""
        if self.preview_own and self.preview_cap is not None:
            # ⚠ 挂机接管时**不要**注销预览的消费方:
            #   注销 -> 引用计数归零 -> 共享采集真的会被停掉 -> 挂机再 acquire
            #   就得重开设备(实测直接"重开设备失败", 预览永久黑屏)。
            # 这里只丢掉自己的"独立检测器", 采集引用留给 _pv_close 释放。
            self.preview_cap = None
        self.preview_own = False
        self.preview_dec = None
        det, self.preview_det = self.preview_det, None
        if det is not None:
            try:
                det.close()
            except Exception:  # noqa: BLE001
                pass

    def _pvd_worker(self):
        """后台: 取最新完整画面 -> 检测 -> 写 self._pvd_mobs (主线程只读引用)"""
        while not self._pvd_stop.is_set():
            job = None
            with self._pvd_lock:
                if self._pvd_job is not None:
                    job, self._pvd_job = self._pvd_job, None
            # ---- 决策 / 门禁 (与怪物检测互不阻塞) ----
            djob = None
            with self._pvd_lock:
                if getattr(self, "_pvd_djob", None) is not None:
                    djob, self._pvd_djob = self._pvd_djob, None
            if djob is not None:
                try:
                    dec = self.preview_dec
                    if dec is not None:
                        st = dec.update(djob)
                        msc = None
                        try:
                            if (self.map_gate is not None and self.map_gate.enabled
                                    and self.map_gate.exists):
                                msc = self.map_gate.score(djob, dec)
                        except Exception:  # noqa: BLE001
                            msc = None
                        nm = bulb = None
                        try:
                            if getattr(self, "preview_nt", None) is not None:
                                nm = self.preview_nt.locate(djob)
                            if getattr(self, "preview_bulb", None) is not None:
                                bulb = self.preview_bulb.locate(djob)
                        except Exception:  # noqa: BLE001
                            nm = bulb = None
                        with self._pvd_lock:
                            self._pv_dec_hit = {"st": st,
                                                "box": getattr(dec, "box", None),
                                                "msc": msc,
                                                "name": nm, "bulb": bulb,
                                                "t": time.monotonic()}
                except Exception as e:  # noqa: BLE001
                    self.q.put(f"[预览] 决策异常: {e!r}\n")
            if job is None:
                time.sleep(0.01)
                continue
            sub, x0, y0 = job
            det = self.preview_det
            if det is None:
                continue
            try:
                ms = det.detect(sub)
            except Exception:  # noqa: BLE001
                ms = []
            for m in ms:
                m["x"] += x0
                m["y"] += y0
            with self._pvd_lock:
                self._pvd_mobs = ms

    def _pv_worker_alive(self) -> bool:
        """后台检测线程在跑 -> 决策/名字都用快照, 绝不在 UI 线程同步算"""
        t = getattr(self, "_pvd_thread", None)
        try:
            return bool(t is not None and t.is_alive())
        except Exception:  # noqa: BLE001
            return False

    def _pv_visible(self) -> bool:
        """预览页是不是当前页 (不可见就别全速渲染)"""
        try:
            return "预览" in str(self.nb.tab(self.nb.select(), "text"))
        except Exception:  # noqa: BLE001
            return True

    def _pv_msg(self, text):
        """预览区提示文字 (canvas 居中, 换行宽度随 canvas 实宽)"""
        if self._pv_gdi_ok() if hasattr(self, "_pv_gdi_ok") else False:
            try:
                lab = getattr(self, "_pv_gdi_label", None)
                if lab is None:
                    lab = tk.Label(self._pv_gdi_frame, text=text, fg="#888",
                                   bg="#000000", justify="center")
                    self._pv_gdi_label = lab
                lab.configure(text=text)
                lab.place(relx=0.5, rely=0.5, anchor="center")
                return
            except Exception:                  # noqa: BLE001
                pass
        return self._pv_msg_tk(text)

    def _pv_msg_tk(self, text):
        """Tk 兜底: canvas 居中文字"""
        cw = max(60, self.pv_canvas.winfo_width())
        ch = max(40, self.pv_canvas.winfo_height())
        self.pv_canvas.delete("msg")
        self.pv_canvas.create_text(cw // 2, ch // 2, text=text, fill="#888",
                                   width=cw - 24, tags=("msg",))

    # -------------------------------------------------- GDI 直刷（StretchDIBits）
    def _pv_gdi_ok(self) -> bool:
        """GDI 直刷是否可用；不可用则永久回退 Tk PhotoImage"""
        if getattr(self, "_pv_gdi_off", False):
            return False
        g = getattr(self, "_pv_gdi", None)
        if g is not None:
            return bool(g.ok)
        try:
            from ui.gdi_surface import GdiSurface
            cv = self.pv_canvas
            fr = tk.Frame(cv, bg="#000000", highlightthickness=0, bd=0)
            cw = max(120, int(cv.winfo_width()))
            chh = max(80, int(cv.winfo_height()))
            win = cv.create_window(0, 0, window=fr, anchor="nw",
                                   width=cw, height=chh)
            fr.update_idletasks()
            gdi = GdiSurface(fr.winfo_id(), log=lambda m: None)
            if not gdi.ok:
                cv.delete(win)
                fr.destroy()
                self._pv_gdi_off = True
                return False
            self._pv_gdi_frame = fr
            self._pv_gdi_win = win
            self._pv_gdi_size = (cw, chh)
            self._pv_gdi = gdi
            try:
                self.q.put("[预览] 渲染已切到 GDI StretchDIBits"
                           "（32bpp BGRA 直刷，替代 Tk PPM 软解码）\n")
            except Exception:                  # noqa: BLE001
                pass
            return True
        except Exception as e:                 # noqa: BLE001
            self._pv_gdi_off = True
            try:
                self.q.put(f"[预览] GDI 初始化失败，回退 Tk 渲染: {e!r}\n")
            except Exception:                  # noqa: BLE001
                pass
            return False

    def _pv_gdi_blit(self, img, cw: int, chh: int) -> bool:
        """已画好叠加的 BGR 图 -> 预分配 BGRA -> StretchDIBits 居中直刷

        关键: 不做 3->4 通道 paste（实测 5.17ms/帧），改用 cvtColor(dst=预分配)（0.08ms），
        留边交给 StretchDIBits 的目标矩形 + 黑色承载 Frame 搞定。
        """
        import numpy as np
        g = getattr(self, "_pv_gdi", None)
        if g is None or not g.ok:
            return False
        try:
            ih, iw = img.shape[:2]
            buf = getattr(self, "_pv_bgra", None)
            if buf is None or buf.shape[0] != ih or buf.shape[1] != iw:
                buf = np.zeros((ih, iw, 4), np.uint8)
                buf[..., 3] = 255
                self._pv_bgra = buf
            cv2.cvtColor(img, cv2.COLOR_BGR2BGRA, dst=buf)
            ox = max(0, (cw - iw) // 2)
            oy = max(0, (chh - ih) // 2)
            # 控件尺寸跟随 canvas（用户拉窗口时）
            if getattr(self, "_pv_gdi_size", None) != (cw, chh):
                self._pv_gdi_size = (cw, chh)
                try:
                    self.pv_canvas.itemconfigure(self._pv_gdi_win,
                                                 width=cw, height=chh)
                except Exception:              # noqa: BLE001
                    pass
            ok = g.blit(buf, min(iw, cw - ox), min(ih, chh - oy), x=ox, y=oy)
            if ok:
                lab = getattr(self, "_pv_gdi_label", None)
                if lab is not None and lab.winfo_ismapped():
                    lab.place_forget()
            return ok
        except Exception:                      # noqa: BLE001
            return False

    def _pv_gdi_release(self):
        g = getattr(self, "_pv_gdi", None)
        if g is not None:
            try:
                g.close()
            except Exception:                  # noqa: BLE001
                pass
        self._pv_gdi = None
        try:
            cv = self.pv_canvas
            for attr in ("_pv_gdi_label",):
                lab = getattr(self, attr, None)
                if lab is not None:
                    lab.destroy()
                    setattr(self, attr, None)
            win = getattr(self, "_pv_gdi_win", None)
            if win is not None:
                cv.delete(win)
                self._pv_gdi_win = None
            fr = getattr(self, "_pv_gdi_frame", None)
            if fr is not None:
                fr.destroy()
                self._pv_gdi_frame = None
        except Exception:                      # noqa: BLE001
            pass
        self._pv_canvas_buf = None

    def _pv_real_hz(self):
        """实测帧率 = 1000 / 单帧耗时EMA (Tk 解析 PPM 是硬瓶颈)"""
        try:
            ms = float(getattr(self, "_pv_ms_ema", 0.0) or 0.0)
            return 1000.0 / ms if ms > 0.5 else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def _pv_tick(self):
        if not self.preview_on or getattr(self, "_closing", False):
            return
        try:
            fps_i = max(2, min(60, int(float(self.v_pv_fps.get()))))
        except ValueError:
            fps_i = 10
        live = self._session_live()
        _vis = self._pv_visible()
        # 2026-11-23: 挂机时预览自动限帧 (实测 1043x586 渲染 13ms/帧 = 0.65 核;
        # 挂机本身怪物扫描已占 ~1 核, 预览再拉满就把整机压满了)
        _farm_cap = None
        try:
            _farm_cap = int((self.cfg.get("ui") or {}).get("preview_fps_farm", 25) or 0)
        except Exception:  # noqa: BLE001
            _farm_cap = 25
        _gdi_now = False
        try:
            _gdi_now = self._pv_gdi_ok()
        except Exception:                          # noqa: BLE001
            _gdi_now = False
        if live and _farm_cap and not _gdi_now:
            # Tk 渲染 33ms/帧才需要压帧；GDI 单帧 4ms，挂机时不该被锁死在 10Hz
            fps_i = min(fps_i, max(5, _farm_cap))
        # 用实测单帧耗时给"有效帧率"封顶 (渲染跟不上时不再排队, 直接跳过)
        try:
            _ema = float(getattr(self, "_pv_ms_ema", 0.0) or 0.0)
        except Exception:  # noqa: BLE001
            _ema = 0.0
        if _ema > 0:
            _ceil = 1000.0 / max(1.0, _ema * 1.15)
            if fps_i > _ceil:
                fps_i = max(5, int(_ceil))
        # 采集线程降频: 没人看 + 没挂机 -> 10fps (满速解码 1080p 会白吃一个核)
        try:
            if not live and self.preview_cap is not None:
                self.preview_cap.set_fps(None if _vis else 10, "preview")
        except Exception:  # noqa: BLE001
            pass
        # 预览页不可见时没人看画面 -> 2Hz 空转 (挂机中不降, 挂机页也可能在看)
        if not live and not _vis:
            fps_i = 2
        else:
            # 渲染已改成"先缩放再画叠加"(单帧约 6~10ms), 按用户选的值跑;
            # 上限 60 防止误填把 UI 拖死
            fps_i = min(fps_i, 60)
        self._pv_fps_now = fps_i
        # 取帧永远走**共享实例**: 挂机/预览本来就是同一条流。
        # 以前用 session.cap, 而挂机线程要几百毫秒才把它赋上 -> 命中
        # "挂机态但没有会话帧: session.cap=None" -> 预览一直是空的。
        cap = getattr(self, "preview_cap", None)
        if cap is None:
            cap = _shared_capture()
            self.preview_cap = cap
        if not live:
            try:
                cap.set_fps(None if _vis else 10, "preview")
            except Exception:                       # noqa: BLE001
                pass
        # 采集没在跑(启动失败/被停) -> 自动(重)acquire, 按钮不再"形同虚设"
        # 约束: ① 只对真采集实例(retry 桩/测试 stub 不管) ② 每 5 秒最多试一次
        #       ③ KINGSMAN_NO_CAPTURE=1 时绝不去碰设备(自动化/自检)
        _running = getattr(cap, "_running", None)
        _need = (_running is False)
        _now3 = time.monotonic()
        if (_need and not getattr(self, "_pv_acq_busy", False)
                and _now3 - getattr(self, "_pv_acq_t", 0.0) > 5.0
                and str(os.environ.get("KINGSMAN_NO_CAPTURE", "")).lower()
                not in ("1", "true", "yes", "on")):
            self._pv_acq_busy = True
            self._pv_acq_t = _now3

            def _retry(_cap=cap):
                try:
                    _cap.acquire("preview")
                except Exception:                   # noqa: BLE001
                    pass
                finally:
                    self._pv_acq_busy = False

            threading.Thread(target=_retry, daemon=True, name="pv-cap-retry").start()
        if self._pick_active:
            # 框选中冻结画面 (所见=所裁), 仍轮询以便取消后立即恢复
            self._pv_after = self.root.after(int(1000 / fps_i), self._pv_tick)
            return
        got = False
        if cap is not None:
            frame, _, t = cap.latest()
            if frame is not None and (time.monotonic() - t) <= 1.0:
                try:
                    self._pv_render(frame, live, fps_hint=fps_i)
                    got = True
                except Exception as e:  # noqa: BLE001
                    import traceback as _tb
                    _last = _tb.format_exc().strip().splitlines()
                    _where = _last[-2].strip() if len(_last) > 1 else ""
                    # 只跳过这一帧: 以前这里 _pv_close() 会把预览关掉,
                    # 用户看到的就是"点开/挂机后预览直接没了"(挂机态 anchor["box"] 是 tuple
                    # 曾触发 TypeError)。预览必须自己活下来, 异常只记一次。
                    _now2 = time.monotonic()
                    if _now2 - getattr(self, "_pv_render_err_t", 0.0) > 5.0:
                        self._pv_render_err_t = _now2
                        print(f"[预览] 渲染异常(已忽略, 预览保持开启): "
                              f"{e!r} @ {_where}", flush=True)
                        try:
                            self.q.put(f"[预览] 渲染异常(已忽略, 预览保持开启): "
                                       f"{e!r} @ {_where}\n")
                        except Exception:            # noqa: BLE001
                            pass
        if not got and live:
            if not getattr(self, "_pv_live_warned", False):
                self._pv_live_warned = True
                try:
                    _cap = getattr(self, "preview_cap", None)
                    if _cap is None and self.session is not None:
                        _cap = getattr(self.session, "cap", None)
                    _fr = _t = None
                    if _cap is not None:
                        _fr, _seq, _t = _cap.latest()
                    self._append(
                        "[预览] 挂机态但没有会话帧: session.cap="
                        + ("有" if _cap is not None else "None")
                        + " frame=" + ("有" if _fr is not None else "None")
                        + " age=" + ("%.2f" % (time.monotonic() - _t)
                                     if _t else "-1") + "s\n", "err")
                except Exception as e:  # noqa: BLE001
                    self._append(f"[预览] 挂机态取帧异常: {e!r}\n", "err")
            self._pv_msg("等待会话帧…（挂机刚启动时约 1 秒）"
                          + self._pv_cap_hint())
        if not got and not live:
            self._pv_live_warned = False
        if got:
            self._pv_live_t0 = None          # 出画面了: 暖机计时归零
        if not got and live:
            # 关键: 会话刚接管采集卡时**有 ~1 秒暖机**, 这期间不能清画面,
            # 否则用户一点"启动挂机"图就没了(实测就是"开始挂机把预览停了")。
            _now = time.monotonic()
            if getattr(self, "_pv_live_t0", None) is None:
                self._pv_live_t0 = _now
            if _now - float(self._pv_live_t0) < 3.0:
                if self._photo is not None:
                    self.pv_canvas.delete("msg")
                self._pv_msg("等待会话帧…（采集暖机中，约 1 秒）")
            else:
                # 真·长时间无帧 = 采集掉线, 才清掉旧图并明确提示
                self.pv_canvas.delete("img")
                self._photo = None
                self._pv_geom = None
                self._pv_geom_t = 0.0
                self._pv_msg("挂机无画面 — 采集掉线" + self._pv_cap_hint())
        elif not got and not live and self._photo is not None:
            # 未挂机且独立采集已释放: 清掉旧图, 免得被当成"当前画面"截成底图/框选
            self.pv_canvas.delete("img")
            self._photo = None
            self._pv_geom = None
            self._pv_geom_t = 0.0
            self._pv_msg("无实时画面 — 正在自动重试采集" + self._pv_cap_hint())
        elif not got and not live and self.preview_cap is None and self._photo is None:
            # 独立采集启动失败 (后台 _go 已置 None): 明示而不是停在"正在捕获"
            self._pv_msg("采集卡未就绪 — 检查采集卡/驱动 (详情见诊断页日志)")
        self._pv_after = self.root.after(int(1000 / fps_i), self._pv_tick)

    def _pv_cap_hint(self) -> str:
        """采集健康状态 -> 一句人话 (贴在预览提示后面, 让按钮不再是"死按钮")"""
        try:
            from core.capture import shared_status as _st
            d = _st()
        except Exception:                           # noqa: BLE001
            return ""
        st = str(d.get("state") or "")
        age = d.get("age_s")
        mapping = {
            "idle": "｜采集未启动",
            "ok": "｜采集正常",
            "static": "｜采集有画面但静止(菜单/加载)",
            "nosignal": "｜**无 HDMI 信号(黑屏)**：查游戏机开机/HDMI线/输出分辨率",
            "open_failed": "｜**采集卡打不开**：被占用或驱动异常",
            "lost": "｜采集掉线(>3 秒没新帧)",
            "stuck": "｜采集线程未退出(正在收尾)",
            "dead": "｜采集线程卡死(已作废, 正在重建)",
        }
        txt = mapping.get(st, f"｜采集状态={st}")
        if age is not None and st in ("ok", "static"):
            txt += f" 帧龄 {age:.1f}s"
        return txt

    def _roi_rect_px(self, name, live=None, frame=None):
        """rois.yaml 窗口相对矩形 -> 帧绝对像素 (x0,y0,x1,y1) | None

        约定与 Extractor.roi_px 同一变换: 锚点窗口原点 + 矩形*窗口外框尺寸 —
        rois 是相对窗口外框 0~1 (窗口移动由锚点跟踪), 不是相对采集帧。
        2026-10-08 基准核验: 窗口基准贴合小地图/HP/MP, 帧基准落到桌面与任务栏
        -> 此前 r*frame宽 的用法是错位 bug, 统一走本方法。
        锚点未定位 -> None (不画/不截, 明示而不是错位)。
        """
        r = self._rois.get(name)
        if not r:
            return None
        if live is None:
            live = self._session_live()
        box = self._roi_basis(frame)
        if not box:
            return None
        # 小地图: 优先用"本图框选底图"记下的位置 (面板大小随地图变; 见 _rt_crop_done)
        if name == "minimap":
            _mr = getattr(getattr(self, "rt_map", None), "minimap_rect", None)
            if _mr and len(_mr) == 4 and _mr[2] > 0 and _mr[3] > 0:
                return (int(box[0] + _mr[0]), int(box[1] + _mr[1]),
                        int(box[0] + _mr[0] + _mr[2]), int(box[1] + _mr[1] + _mr[3]))
        W, H = int(box[2]), int(box[3])
        if W <= 0 or H <= 0:
            return None
        return (int(box[0] + r["x"] * W), int(box[1] + r["y"] * H),
                int(box[0] + (r["x"] + r["w"]) * W),
                int(box[1] + (r["y"] + r["h"]) * H))

    def _roi_basis(self, frame=None):
        """当前 ROI 基准 = 锚点窗口外框 (x, y, W, H)

        2026-11-24: 锚点没定位时**回退到整帧基底**。
        以前直接返回 None -> 所有 ROI 框都不画(用户看到"标定框全没了"),
        而 1080p 全屏采集时窗口就是整帧, 这样做与原来的 (0,0,1920,1080) 等价。
        """
        live = self._session_live()
        box = None
        if live and self.session is not None and self.session.loop is not None:
            box = getattr(getattr(self.session.loop, "dec", None), "box", None)
        if box is None and self.preview_dec is not None:
            box = getattr(self.preview_dec, "box", None)
        if box:
            return box
        fr = frame if frame is not None else self._pv_live_frame(3.0)
        if fr is not None and getattr(fr, "size", 0):
            H, W = fr.shape[:2]
            if not getattr(self, "_roi_fallback_logged", False):
                self._roi_fallback_logged = True
                try:
                    self.q.put("[roi] 窗口锚点未定位 -> ROI 用整帧基底绘制"
                               f" ({W}x{H}); 想让锚点生效: 把游戏窗口切到前台\n")
                except Exception:                  # noqa: BLE001
                    pass
            return (0, 0, int(W), int(H))
        return None

    def _save_now_frame(self):
        """把当前预览帧(原始, 不带叠加)存到 frames/now.png — 发给我看 ROI/识别对不对"""
        frame = self._pv_live_frame()
        if frame is None:
            self._pv_msg("无实时画面 — 先开预览")
            return
        os.makedirs("frames", exist_ok=True)
        from core.imgio import imwrite_u
        p = os.path.join("frames", "now.png")
        if imwrite_u(p, frame):
            self._append(f"[预览] 当前画面已保存: {os.path.abspath(p)} "
                         f"({frame.shape[1]}x{frame.shape[0]})\n", "head")
        else:
            self._append("[预览] 画面保存失败\n", "err")

    def _roi_calibrate(self):
        """框选标定 ROI: 在 1:1 大图上拖框圈住目标区域 -> 写回 config/rois.yaml

        治"全屏标定的 ROI 用在窗口模式上全错位": 你框一下就是对的。
        """
        name = str(self.v_roi_pick.get()).strip() or "minimap"
        if not self._pv_ensure_live("标定 ROI"):
            return
        frame = self._pv_live_frame()
        if frame is None:
            return
        rect = self._roi_rect_px(name)
        tgt = ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2) if rect else None
        self._pick_start(
            frame.copy(),
            cb=lambda crop, box: self._roi_calib_done(name, box),
            min_size=(8, 4), preset=rect, target=tgt,
            title=f"标定 {name} — 拖框圈住目标区域 (黄虚线=当前值), 右键/Esc 取消")
        self._append(f"[roi] 标定 {name}: 在 1:1 大图上拖框圈住区域 "
                     f"(黄虚线=当前值)\n", "head")

    def _roi_calib_done(self, name, box):
        import io
        import re
        box_basis = self._roi_basis()
        if box_basis:
            bx, by = int(box_basis[0]), int(box_basis[1])
            W, H = int(box_basis[2]), int(box_basis[3])
        elif self._pv_geom is not None:
            fr = self._pv_geom[3]
            H, W, bx, by = fr.shape[0], fr.shape[1], 0, 0
        else:
            return
        if W <= 0 or H <= 0:
            return
        x0, y0, x1, y1 = (int(v) for v in box)
        nx, ny = (x0 - bx) / W, (y0 - by) / H
        nw, nh = (x1 - x0) / W, (y1 - y0) / H
        p = "config/rois.yaml"
        txt = io.open(p, encoding="utf-8").read()
        line = (f"  {name}: {{x: {nx:.4f}, y: {ny:.4f}, w: {nw:.4f}, h: {nh:.4f}}}"
                f"      # 框选标定")
        txt2, n = re.subn(rf"  {name}: \{{[^}}]*\}}[^\n]*", line, txt, count=1)
        if n == 0:
            txt2 = txt.rstrip() + "\n" + line + "\n"
        io.open(p, "w", encoding="utf-8", newline="\n").write(txt2)
        import yaml
        try:
            self._rois = yaml.safe_load(io.open(p, encoding="utf-8"))["rois"]
        except Exception:  # noqa: BLE001
            pass
        self._append(f"[roi] 已标定 {name}: 帧像素 ({x0},{y0})-({x1},{y1}) "
                     f"= {x1 - x0}x{y1 - y0} -> 写回 config/rois.yaml "
                     f"(重开挂机/预览后生效)\n", "head")
        if name == "minimap":
            # 逐图 minimap_rect 会盖过全局 ROI -> 必须一起更新
            self._sync_route_minimap_rect(x0, y0, x1 - x0, y1 - y0)
            self._roi_hot_apply(name, (x0, y0, x1 - x0, y1 - y0))
            self._roi_selfcheck(name, (x0, y0, x1 - x0, y1 - y0))

    def _roi_frame(self):
        """取一帧用于 ROI 自检 (挂机会话优先, 其次预览采集, 最后预览缓存)"""
        try:
            sess = getattr(self, "session", None)
            if sess is not None and getattr(sess, "loop", None) is not None \
                    and getattr(sess, "cap", None) is not None:
                fr, _, _ = sess.cap.latest()
                if fr is not None:
                    return fr
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "preview_cap", None) is not None:
                fr = self.preview_cap.latest()[0]
                if fr is not None:
                    return fr
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "_pv_geom", None) is not None:
                return self._pv_geom[3]
        except Exception:  # noqa: BLE001
            pass
        return None

    def _roi_hot_apply(self, name, rect):
        """标定后热更新正在跑的黄点裁剪 (不用重开挂机)"""
        if name != "minimap":
            return False
        try:
            loop = getattr(getattr(self, "session", None), "loop", None)
            pp = getattr(loop, "ppoint", None)
            if pp is None:
                return False
            pp.clear_roi_rect()
            pp.set_roi_rect(rect, pad=6)
            self._append("[roi] 已热更新到当前挂机会话 (立即生效)\n", "head")
            return True
        except Exception as e:  # noqa: BLE001
            self._append(f"[roi] 热更新失败: {e!r} (重开挂机后生效)\n", "err")
            return False

    def _roi_selfcheck(self, name, rect):
        """标定后立刻自检: 裁剪 vs 路线底图 的对齐分 asc"""
        if name != "minimap":
            return
        fr = self._roi_frame()
        base = None
        try:
            base = getattr(getattr(self, "session", None), "loop", None)
            base = getattr(base, "route_base", None) if base is not None else None
        except Exception:  # noqa: BLE001
            base = None
        if base is None:
            try:                       # 预览态: 用路线页当前图
                rt = getattr(self, "rt_map", None)
                if rt is not None and getattr(rt, "base_image", None):
                    import numpy as np
                    base = cv2.imdecode(
                        np.fromfile(os.path.join("routes", rt.base_image),
                                    dtype=np.uint8), cv2.IMREAD_COLOR)
            except Exception:  # noqa: BLE001
                base = None
        if fr is None or base is None:
            self._append("[roi] 自检跳过 (没有实时画面 / 当前图没有底图)\n", "head")
            return
        try:
            x, y, w, h = (int(v) for v in rect)
            pad = 6
            crop = fr[max(0, y - pad):y + h + pad,
                      max(0, x - pad):x + w + pad]
            if crop.size == 0:
                self._append("[roi] 自检跳过 (裁剪为空)\n", "err")
                return
            from vision.marker import align_base
            _dx, _dy, asc = align_base(crop, base)
            ok = asc >= 0.6
            tip = ("对齐正常, 可以直接挂机"
                   if ok else
                   "对不上 -> 这张图的**路线底图**要重截: 路线页选中该图 -> "
                   "「保存(含底图)」, 底图与裁剪框会一起更新")
            self._append(f"[roi] 自检: 裁剪 {crop.shape[1]}x{crop.shape[0]} vs "
                         f"底图 {base.shape[1]}x{base.shape[0]} -> "
                         f"asc={asc:.2f} ({tip})\n", "head" if ok else "err")
        except Exception as e:  # noqa: BLE001
            self._append(f"[roi] 自检失败: {e!r}\n", "err")

    def _sync_route_minimap_rect(self, rx, ry, rw, rh):
        """标定小地图后同步到**当前路线 JSON** 的 minimap_rect。

        运行期若路线自带 minimap_rect (逐图裁剪, 优先于全局 rois.yaml),
        只改 rois.yaml 是不生效的 —— 用户"重新标定后不生效"就是这个原因。
        坐标与 rois.yaml 同空间 (窗口像素), 存 [x, y, w, h] 整数。
        """
        import io as _io
        import json
        import os as _os
        try:
            nm = str((self.cfg.get("route") or {}).get("file") or "").strip()
        except Exception:  # noqa: BLE001
            return
        if not nm:
            return
        p = _os.path.join("routes", nm + ".json")
        if not _os.path.isfile(p):
            return
        rect = [int(rx), int(ry), int(rw), int(rh)]
        try:
            d = json.loads(_io.open(p, encoding="utf-8-sig").read() or "{}")
            if [int(v) for v in (d.get("minimap_rect") or [])] == rect:
                return
            d["minimap_rect"] = rect
            tmp = p + ".tmp"
            _io.open(tmp, "w", encoding="utf-8", newline="\n").write(
                json.dumps(d, ensure_ascii=False, indent=2))
            _os.replace(tmp, p)
            self._append(f"[roi] 已同步路线 {nm} 的 minimap_rect="
                         f"{rect} (逐图裁剪优先于全局, 不改它就不生效) "
                         f"-> 重开挂机生效\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[roi] 同步路线 minimap_rect 失败: {e!r}\n", "err")

    def _pv_render(self, frame, live, fps_hint=None):
        _t_begin = time.monotonic()
        _c_begin = time.thread_time()
        h, w = frame.shape[:2]
        # ---- 显示尺寸: 适应框内(contain) + 居中，整幅画面都看得见 ----
        # 2026-11-29 用户要求: 原来 cover(铺满+裁剪) 会让画面超出框, 改成按短边缩放
        try:
            cw0 = max(120, int(self.pv_canvas.winfo_width()))
            ch0 = max(80, int(self.pv_canvas.winfo_height()))
        except Exception:  # noqa: BLE001
            cw0, ch0 = 1167, 690
        _fit = min(float(cw0) / float(w), float(ch0) / float(h))
        # 目标帧率 -> 单帧预算 -> Tk 解析(≈36ns/px)能承受的最大像素
        try:
            _tfps = max(5.0, min(60.0, float(fps_hint if fps_hint else
                                             self.v_pv_fps.get())))
        except Exception:  # noqa: BLE001
            _tfps = 30.0
        # 挂机时预览只是"看一眼", 再压一档: 采集线程要 10fps 以上门禁才放行,
        # 预览把 CPU 吃满 -> 采集掉到 5fps -> 门禁永远 hold=gate(人物原地不动)
        _gdi = self._pv_gdi_ok()
        if live and not _gdi:
            _tfps = min(_tfps, 12.0)
        elif _gdi:
            # GDI 单帧 1~3ms：挂机时不用再压到 12Hz，按 ui.preview_fps_farm 跑
            _tfps = max(_tfps, float((self.cfg.get("ui") or {})
                                     .get("preview_fps_farm", 25) or 25))
        _budget_ms = (1000.0 / _tfps) * 0.72      # 留 28% 给缩放/叠加/调度
        _max_px = max(120000.0, _budget_ms / 3.6e-5)
        _cap = (_max_px / float(max(1, w * h))) ** 0.5
        # 适应框内: 只按画布取短边; 小图不放大超过 1:1 (避免糊)
        _sc = min(_fit, 1.0) if _fit < 1.0 else 1.0
        if _sc > _cap and _tfps >= 45.0:
            _sc = max(_cap, _fit * 0.85)      # 极高帧率且跑不动时才再压一档
        sw, sh = max(64, int(round(w * _sc))), max(64, int(round(h * _sc)))
        _base = frame if frame.ndim == 3 else cv2.cvtColor(frame,
                                                          cv2.COLOR_GRAY2BGR)
        _interp = cv2.INTER_LINEAR if _gdi else cv2.INTER_AREA
        _base = cv2.resize(_base, (sw, sh), interpolation=_interp)
        if sw >= cw0 and sh >= ch0:
            # cover: 比画布大 -> 居中裁剪 = 铺满
            _ox = max(0, (sw - cw0) // 2)
            _oy = max(0, (sh - ch0) // 2)
            img = _base[_oy:_oy + ch0, _ox:_ox + cw0].copy()
        else:
            # 高帧率模式: 图像比画布小 -> 居中, 不裁剪 (四周留边但帧率跟得上)
            img = _base.copy()
            _ox = _oy = 0
        self._pv_fill = (sw >= cw0 and sh >= ch0)
        if not getattr(self, "_pv_mode_logged", None) == self._pv_fill:
            self._pv_mode_logged = self._pv_fill
            try:
                self.q.put(
                    f"[预览] {'铺满' if self._pv_fill else '高帧率'}模式: "
                f"图像 {img.shape[1]}x{img.shape[0]} 画布 {cw0}x{ch0} "
                    f"目标 {_tfps:.0f}Hz (Tk 解析上限≈"
                    f"{1000.0 / (_sc * _sc * w * h * 3.6e-5 + 12):.0f}Hz)\n")
            except Exception:  # noqa: BLE001
                pass
        self._pv_k = _sc
        self._pv_ox, self._pv_oy = _ox, _oy

        def SX(x):
            return int(round(float(x) * _sc - _ox))

        def SY(y):
            return int(round(float(y) * _sc - _oy))

        _ST = self._ov_style()
        _fs = float(_ST["font"])          # 固定字号(显示像素), 不再随预览缩放变小

        if not getattr(self, "_pv_roi_logged", False) and self._pv_geom is not None:
            self._pv_roi_logged = True      # 等锚点定位后再打 (首帧 box 还没算)
            try:
                _b = self._roi_basis()
                _parts = []
                for _n in ("minimap", "hp_bar", "mp_bar", "exp_bar"):
                    _parts.append(f"{_n}={self._roi_rect_px(_n, live, frame)}")
                self.q.put(f"[roi] 帧 {w}x{h} 基准box="
                           f"{None if not _b else tuple(int(v) for v in _b)} | "
                           + " ".join(_parts) + "\n")
            except Exception:  # noqa: BLE001
                pass
        conf, state = None, ""
        live_name_score = None
        loop = (getattr(getattr(self, 'session', None), 'loop', None)
                if live else None)
        if live and loop is not None:
            st = loop.st
            conf, state = st.get("conf"), st.get("state", "")
            cb = loop.combat
            perception = cb.perception_snapshot()
            anchor = perception["anchor"]
            live_name_score = anchor["score"]
            # 攻击距离框 (绿): 左右并集 ±射程 + 高度带; 当前朝向那半加粗
            _cx, _cy = anchor["xy"] or (w * 0.5, h * 0.5)
            _ex = float(cb.engage)
            _bd = float(cb.band_y) if cb.band_y > 0 else 320.0
            _ax0, _ay0 = SX(_cx - _ex), SY(_cy - _bd)
            _ax1, _ay1 = SX(_cx + _ex), SY(_cy + _bd)
            _th = int(_ST["range_th"])          # 固定 2px (config 可调)
            _th_hot = int(_ST["range_th_hot"])  # 朝向那半 3px
            cv2.rectangle(img, (_ax0, _ay0), (_ax1, _ay1), (0, 150, 0), _th)
            if loop._get_facing() == "left":
                cv2.rectangle(img, (_ax0, _ay0), (SX(_cx), _ay1), (0, 255, 0),
                              _th_hot)
            else:
                cv2.rectangle(img, (SX(_cx), _ay0), (_ax1, _ay1), (0, 255, 0),
                              _th_hot)
            cv2.putText(img, f"攻击距离 ±{_ex:.0f}px 带±{_bd:.0f}",
                        (_ax0 + 2, max(14, _ay0 - 6)), cv2.FONT_HERSHEY_SIMPLEX,
                        _fs, (0, 255, 0), _th, cv2.LINE_AA)
            if self.v_ov_anchor.get():
                box = getattr(loop.dec, "box", None)
                if box:
                    self._draw_box(img, box, (120, 200, 255),
                                   f"anchor {conf or 0:.2f}",
                                   k=_sc, ox=_ox, oy=_oy,
                                   th=_ST["box_th"], font=_fs)
            if self.v_ov_mob.get():
                # 只画攻击范围附近(±射程+150px)的: 范围外的多半是地形误报, 不画
                _rx = float(cb.engage) + 150.0
                _ry = (float(cb.band_y) if cb.band_y > 0 else 320.0) + 150.0
                # 橙=已确认(会打) 黄=未确认(单帧假匹配, 不打)
                for m in perception["mobs_all"]:
                    if (abs(m["x"] + m["w"] * 0.5 - _cx) > _rx
                            or abs(m["y"] + m["h"] * 0.5 - _cy) > _ry):
                        continue
                    _ok = m.get("confirmed", True)
                    self._draw_box(img, (m["x"], m["y"], m["w"], m["h"]),
                                   (0, 60, 255) if _ok else (0, 200, 255),
                                   f"{m['name']} {m['conf']:.2f}"
                                   + ("" if _ok else " ?未确认"),
                                   k=_sc, ox=_ox, oy=_oy,
                                   th=_ST["box_th"], font=_fs)
            if self.v_ov_name.get() and anchor["box"] is not None:
                self._draw_name(img, anchor["box"], anchor["xy"],
                                k=_sc, ox=_ox, oy=_oy, style=_ST)
            if anchor["xy"] is not None:
                cv2.drawMarker(img, (SX(anchor["xy"][0]), SY(anchor["xy"][1])),
                               (255, 255, 0), cv2.MARKER_CROSS,
                               26, int(_ST["marker_th"]))
        elif not live:
            # 决策(锚点/血条读数/门禁分)在后台线程算, 这里只读快照 —— 原来这两件
            # 事每帧在 UI 线程跑 30~60ms, 是"整个界面一卡一卡"的根因
            with self._pvd_lock:
                hit = getattr(self, "_pv_dec_hit", None)
                _dfirst = getattr(self, "_pv_dec_t", 0.0) == 0.0
                if (self.preview_dec is not None
                        and (self._pv_visible() or _dfirst)
                        and time.monotonic() - getattr(self, "_pv_dec_t", 0.0) >= 0.25):
                    self._pv_dec_t = time.monotonic()
                    self._pvd_djob = frame.copy()      # 背压: 只留最新一帧
            st = (hit or {}).get("st") or {}
            if (not st and self.preview_dec is not None
                    and not self._pv_worker_alive()):
                # 后台还没出快照 (测试直调/刚开预览): 同步兜底一次, 保证锚点/ROI 可用
                st = self.preview_dec.update(img)
            self._pv_st = st or None
            conf, state = st.get("conf"), st.get("state", "")
            if self.v_ov_anchor.get() and hit and hit.get("box"):
                self._draw_box(img, hit["box"], (0, 255, 0),
                               f"anchor {conf or 0:.2f}",
                               k=_sc, ox=_ox, oy=_oy,
                               th=_ST["box_th"], font=_fs)
            self._pv_n += 1
            # 怪物检测的节流看下面的 _due (按时间 0.10s), 不是按帧计数
            # 检测限频: 可见 4Hz / 不可见不做 (每帧检测会把 CPU 吃满 -> UI 抢不到 GIL)
            _vis = self._pv_visible()
            _now = time.monotonic()
            _first = getattr(self, "_pv_det_t", 0.0) == 0.0
            # 0.25 -> 0.10: worker 有背压 (只保留最新一帧), 提频不会堆积,
            # 但框的刷新从 4Hz 提到 ~10Hz (上限受检测耗时约束, 实测 ~180ms)
            _due = ((self.v_ov_mob.get())
                    and (_now - getattr(self, "_pv_det_t", 0.0) >= 0.10)
                    and (_vis or _first))   # 第一帧总跑一次 (启动/测试直接调也能出框)
            if _due:
                self._pv_det_t = _now
            if _due and self.preview_det is not None:
                # 与 MIMI 一样扫描完整 ROI；后台有背压，只保留最新一帧。
                # 不能裁中心区，否则画面两侧和上方的怪永远不会进入识别。
                sub, x0, y0 = frame, 0, 0
                with self._pvd_lock:
                    self._pvd_job = (sub, x0, y0)
                    # 记下"提交这一帧时的锚点", 检测结果回来时用它算画面平移量
                    _ab = (hit or {}).get("box") if hit else None
                    self._pvd_anchor = (int(_ab[0]), int(_ab[1])) if _ab else None
            if self.v_ov_mob.get() and not live:
                # ⚠ 关键: 框必须**每帧**都画。原来只在 _due(4Hz) 的时候画,
                # 而预览是 10fps -> 10 帧里只有 4 帧有框, 看起来就是"一闪一闪"。
                with self._pvd_lock:
                    mobs = list(self._pvd_mobs)
                    _a0 = getattr(self, "_pvd_anchor", None)
                # 检测是在更早的帧上做的: 用玩家锚点的位移把框平移回当前位置,
                # 否则玩家一走动 (整屏平移) 框就跟不上怪
                dx = dy = 0
                _ab = (hit or {}).get("box") if hit else None
                if _a0 and _ab:
                    dx = int(_ab[0]) - int(_a0[0])
                    dy = int(_ab[1]) - int(_a0[1])
                    if abs(dx) > 240 or abs(dy) > 240:      # 换图/瞬移: 别乱移
                        dx = dy = 0
                for m in mobs:
                    self._draw_box(img, (m["x"] + dx, m["y"] + dy, m["w"], m["h"]),
                                   (0, 60, 255),
                                   f"{m['name']} {m['conf']:.2f}",
                                   k=_sc, ox=_ox, oy=_oy,
                                   th=_ST["box_th"], font=_fs)
            if self.v_ov_name.get():
                if hit and hit.get("name") is not None:
                    self._pv_name = hit["name"]      # 后台算好的名字
                    self._pv_bulb = hit.get("bulb")
                elif self.preview_nt is not None and not self._pv_worker_alive():
                    # 后台还没产出快照 (刚开预览/测试直接调渲染): 同步兜底一次
                    self._pv_name = self.preview_nt.locate(frame)
                    self._pv_bulb = (self.preview_bulb.locate(frame)
                                     if getattr(self, "preview_bulb", None) else None)
                if self._pv_name is not None:
                    pl = self.cfg.get("player") or {}
                    px = self._pv_name["x"] + self._pv_name["w"] * 0.5 \
                        + float(pl.get("offset_x", 0))
                    py = self._pv_name["y"] + self._pv_name["h"] \
                        + float(pl.get("offset_y", 45))
                    self._draw_name(img, self._pv_name, (px, py),
                                    k=_sc, ox=_ox, oy=_oy, style=_ST)
                if getattr(self, "_pv_bulb", None) is not None:
                    # 第二锚点: 灯泡 (青框) — 与名牌一起看, 能直观看出谁被宠物挡住了
                    self._draw_box(img, (self._pv_bulb["x"], self._pv_bulb["y"],
                                         self._pv_bulb["w"], self._pv_bulb["h"]),
                                   (255, 255, 0),
                                   f"bulb {self._pv_bulb['conf']:.2f}",
                                   k=_sc, ox=_ox, oy=_oy,
                                   th=_ST["box_th"], font=_fs)
        if self.v_ov_roi.get():
            for name in self._rois:
                rect = self._roi_rect_px(name, live, frame)  # 锚点没定位自动用整帧基底
                if rect is None:
                    continue
                x0, y0, x1, y1 = rect
                c = ROI_COLORS.get(name, (180, 180, 180))
                _t2 = int(_ST["roi_th"])
                cv2.rectangle(img, (SX(x0), SY(y0)), (SX(x1), SY(y1)), c, _t2)
                cv2.putText(img, name, (SX(x0), max(12, SY(y0) - 5)),
                            cv2.FONT_HERSHEY_SIMPLEX, float(_ST["font_roi"]), c,
                            max(1, _t2), cv2.LINE_AA)
        msc = None
        if self.map_gate is not None and self.map_gate.enabled and self.map_gate.exists:
            if live and loop is not None and "map" in loop.st:
                msc = loop.st["map"]
            elif not live and hit is not None:
                msc = hit.get("msc")        # 后台算好的门禁分
        self._pv_map = msc
        ns = None                      # 名牌分数 (live 取 loop, 独立预览取缓存)
        if live and loop is not None:
            ns = live_name_score
        elif not live and self._pv_name is not None:
            ns = self._pv_name["conf"]
        hud = (f"conf={'-' if conf is None else f'{conf:.3f}'}  state={state or '-'}"
               + (f"  map={msc:.2f}" if msc is not None else "")
               + (f"  name={ns:.2f}" if ns is not None else "")
               + f"  预览{self._pv_real_hz():.0f}Hz/目标"
                 f"{getattr(self, '_pv_fps_now', 0)}Hz")
        _hf = float(_ST["font_hud"])
        cv2.putText(img, hud, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, _hf,
                    (0, 0, 0), 5, cv2.LINE_AA)
        cv2.putText(img, hud, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, _hf,
                    (80, 255, 80), 2, cv2.LINE_AA)
        # 按 canvas 实宽缩放 (canvas 请求尺寸固定不撑列), 超出部分由 canvas 裁剪
        cw = int(self.pv_canvas.winfo_width())
        chh = int(self.pv_canvas.winfo_height())
        if _gdi and self._pv_gdi_blit(img, cw, chh):
            self.pv_canvas.delete("msg")
            _ms = (time.monotonic() - _t_begin) * 1000.0
            try:
                from core.perfprobe import perf as _perf
                _perf.add("preview", time.thread_time() - _c_begin)
            except Exception:  # noqa: BLE001
                pass
            _ema = getattr(self, "_pv_ms_ema", None)
            self._pv_ms_ema = _ms if _ema is None else (_ema * 0.8 + _ms * 0.2)
            dh, dw = img.shape[:2]
            self._pv_geom = (float(_sc), cw // 2 - dw // 2 - _ox,
                             chh // 2 - dh // 2 - _oy, frame)
            self._pv_geom_t = time.monotonic()
            return
        scale = float(_sc)
        # 画面已经是画布尺寸(铺满), 直接编码
        # PPM 无压缩: 编码≈memcpy, Tk 解码也快 (不要再传 PNG 参数, 那是无效的)
        ok, buf = cv2.imencode(".ppm", img)
        if ok:
            self._photo = tk.PhotoImage(master=self.pv_canvas, data=buf.tobytes(), format="PPM")
            if not getattr(self, "_pv_ceiling_logged", False):
                self._pv_ceiling_logged = True
                try:
                    _px = float(img.shape[0] * img.shape[1])
                    _ms = _px * 3.6e-5        # Tk 解析 PPM 的实测系数
                    self.q.put(f"[预览] 图像 {img.shape[1]}x{img.shape[0]} "
                               f"· Tk 图像解析约 {_ms:.0f}ms/帧 -> 上限约 "
                               f"{1000.0 / max(1.0, _ms + 8):.0f}Hz "
                               f"(目标 {self.v_pv_fps.get()}Hz; 想更高就把窗口缩小)\n")
                except Exception:  # noqa: BLE001
                    pass
            self.pv_canvas.delete("msg")
            cx0, cy0 = max(1, cw // 2), max(1, chh // 2)
            # 复用同一个 image item (delete+create 每帧约 5ms)
            if getattr(self, "_pv_item", None) is not None:
                try:
                    self.pv_canvas.itemconfigure(self._pv_item, image=self._photo)
                    self.pv_canvas.coords(self._pv_item, cx0, cy0)
                except Exception:  # noqa: BLE001
                    self._pv_item = None
            if getattr(self, "_pv_item", None) is None:
                # 清掉历史遗留的 img 图元(重开预览/停止挂机后叠图就是这个)
                try:
                    self.pv_canvas.delete("img")
                except Exception:                  # noqa: BLE001
                    pass
                self._pv_item = self.pv_canvas.create_image(
                    cx0, cy0, image=self._photo, tags=("img",))
            _ms = (time.monotonic() - _t_begin) * 1000.0
            try:
                from core.perfprobe import perf as _perf
                _perf.add("preview", time.thread_time() - _c_begin)
            except Exception:  # noqa: BLE001
                pass
            _ema = getattr(self, "_pv_ms_ema", None)
            self._pv_ms_ema = _ms if _ema is None else (_ema * 0.8 + _ms * 0.2)
            # canvas<->帧 坐标映射 (框选/截图用): 图居中 + cover 裁剪偏移
            dh, dw = img.shape[:2]
            self._pv_geom = (scale, cx0 - dw // 2 - _ox, cy0 - dh // 2 - _oy,
                             frame)
            self._pv_geom_t = time.monotonic()
    def _ov_style(self) -> dict:
        """叠加层样式 (显示像素单位, 与预览缩放无关)

        以前字号/线宽全都乘 _sc: 预览窗口一小, 字缩到 0.35、线缩到 1px,
        同一类框在"挂机态"和"独立预览"下还是两套算法 —— 用户看到的就是
        "怪物框/字号/人物框/线粗细全都不对"。
        现在: 粗细/字号是**固定显示像素**, 想调就改 config/farm.yaml 的 ui.overlay。
        """
        d = {"box_th": 2, "range_th": 2, "range_th_hot": 3, "roi_th": 1,
             "line_th": 2, "marker_th": 2, "font": 0.55, "font_roi": 0.5,
             "font_hud": 0.75, "label_pad": 6}
        try:
            ov = ((self.cfg.get("ui") or {}).get("overlay") or {})
            for k, v in ov.items():
                if k in d and v is not None:
                    d[k] = float(v) if k.startswith("font") else int(v)
        except Exception:                           # noqa: BLE001
            pass
        return d

    @staticmethod
    def _draw_box(img, box, color, label, k=1.0, ox=0, oy=0,
                  th=None, font=None):
        """画框+标签; **box 必须是原图坐标**, k/ox/oy 负责换算到显示坐标。

        统一约定(2026-11-24 修): 所有调用点都传原图坐标 + k/ox/oy。
        以前一半调用点传"已经乘过 _sc 的像素"，另一半传原图坐标 -> 同一个框
        会得到 4px/0.75 或 2px/0.4 两种完全不同的粗细字号。
        """
        x, y, w, h = (float(v) for v in box)
        x, y = int(round(x * k - ox)), int(round(y * k - oy))
        w, h = max(2, int(round(w * k))), max(2, int(round(h * k)))
        _th = max(1, int(th or 2))
        _fs = float(font or 0.55)
        _ty = max(int(10 * _fs + 12), y - 6)
        cv2.rectangle(img, (x, y), (x + w, y + h), color, _th)
        cv2.putText(img, label, (x, _ty),
                    cv2.FONT_HERSHEY_SIMPLEX, _fs, (0, 0, 0), _th + 2,
                    cv2.LINE_AA)
        cv2.putText(img, label, (x, _ty),
                    cv2.FONT_HERSHEY_SIMPLEX, _fs, color, _th, cv2.LINE_AA)

    @staticmethod
    def _draw_name(img, box, player_xy, k=1.0, ox=0, oy=0, style=None):
        """名牌框 (青) + 人物位置十字 (短十字, 不再横贯整屏)

        2026-11-24 修: 以前这里硬编码 4px 框 / 0.75 字号 / 3px 十字线, 且
        完全无视预览缩放; 而 ROI 框是 2*_sc≈1px -> 同一屏里又粗又细。
        现在: 框线宽/十字线宽/字号统一取 style (ui.overlay 可配)。
        """
        st = style or {}
        th = int(st.get("box_th", 2))
        line_th = int(st.get("line_th", 2))
        fs = float(st.get("font", 0.55))
        h, w = img.shape[:2]
        # ⚠ 两种来源: 独立预览给 dict, 挂机态 perception_snapshot() 的 anchor["box"]
        #   是 tuple (x,y,w,h) —— 以前只按下标取值, 挂机态必然 TypeError,
        #   而 TypeError 又被 _pv_tick 当成"渲染异常"直接关掉预览 = "挂机就没画面"。
        if isinstance(box, dict):
            bx, by = box.get("x", 0), box.get("y", 0)
            bw0, bh0 = box.get("w", 0), box.get("h", 0)
            conf = float(box.get("conf", 0.0) or 0.0)
        else:
            bx, by, bw0, bh0 = (list(box) + [0, 0, 0, 0])[:4]
            conf = float(box[4]) if len(box) > 4 else 0.0
        x = int(round(float(bx) * k - ox))
        y = int(round(float(by) * k - oy))
        bw = max(2, int(round(float(bw0) * k)))
        bh = max(2, int(round(float(bh0) * k)))
        cv2.rectangle(img, (x, y), (x + bw, y + bh), (255, 255, 0), th)
        _lbl = f"name {conf:.2f}"
        cv2.putText(img, _lbl, (x, max(int(12 + 10 * fs), y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), th + 2, cv2.LINE_AA)
        cv2.putText(img, _lbl, (x, max(int(12 + 10 * fs), y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 0), th, cv2.LINE_AA)
        if player_xy is not None and player_xy[0] is not None and player_xy[1] is not None:
            px = int(round(float(player_xy[0]) * k - ox))
            py = int(round(float(player_xy[1]) * k - oy))
            _arm = 22                                  # 十字臂长 (显示像素)
            if 0 <= px < w:
                cv2.line(img, (px, max(0, py - _arm)), (px, min(h - 1, py + _arm)),
                         (255, 255, 0), line_th, cv2.LINE_AA)
            if 0 <= py < h:
                cv2.line(img, (max(0, px - _arm), py), (min(w - 1, px + _arm), py),
                         (255, 255, 0), line_th, cv2.LINE_AA)
                cv2.putText(img, f"p=({int(player_xy[0])},{int(player_xy[1])})",
                            (max(6, w - 240), max(int(12 + 10 * fs), py - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), th + 2,
                            cv2.LINE_AA)
                cv2.putText(img, f"p=({int(player_xy[0])},{int(player_xy[1])})",
                            (max(6, w - 240), max(int(12 + 10 * fs), py - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, fs, (255, 255, 0), th,
                            cv2.LINE_AA)
        cv2.circle(img, (px, py), max(3, line_th + 2), (255, 255, 0), -1, cv2.LINE_AA)

    # ---------------- 诊断 ----------------
