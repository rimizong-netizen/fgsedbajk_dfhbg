# -*- coding: utf-8 -*-
"""怪物模板页 (照 MaiDuDu「怪物模板」重做, 卡片式)

    ┌ 模板库 ──────────────────────────────────────────────────────────┐
    │ 当前地图 野猪的领土    库 mob/_frames                             │
    │ [▶ 试认当前画面] [按攻略库重建清单] [打开目录]                     │
    ├ 本图怪清单 (只识别这些怪) ──────────┬ 识别参数 ──────────────────┤
    │  ☑ 野猪 (8 帧)  ☑ 幼魔精灵 (8 帧)   │ 匹配相似度 [0.75]           │
    │  ☑ 黑斧木妖 (8 帧)                  │ 颜色校验   [40]  0=关       │
    │                                     │ 边缘复核   [0.5]            │
    │                                     │ 连续确认帧 [2]              │
    │                                     │ [📌 把当前阈值写入本图]      │
    ├ 高级: 检测引擎 (折叠) ─────────────┴────────────────────────────┤
    │ 引擎 [hybrid] YOLO 置信度 [0.25] 分块 [2] 最小宽 [40] 最大宽 [220] │
    └─────────────────────────────────────────────────────────────────┘

复用旧「怪物识别」页的全部逻辑: 列表由 self.mob2_map_frame + _mob2_refresh() 驱动,
按钮直接指向 _mob2_test / _mob2_rebuild / _mob2_open_dir / _save_map_thresholds。
"""
from __future__ import annotations

import io
import os

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, CheckSquare, FieldRow, PillButton, ScrollFrame


class MobPageMixin:
    def _mob2_state_init(self, host) -> None:
        """怪清单的状态容器 (原来由已删的旧「怪物识别」页创建)

        新页复用 pages.py 里的 _mob2_* 刷新逻辑, 但它们靠这些属性存状态;
        缺一个就是 AttributeError (实测 v_mob2_map -> 列表刷不出来)。
        这里只补**缺的**, 已存在的保持原样。
        """
        mk_sv = lambda v="": tk.StringVar(value=v)      # noqa: E731
        for nm, val in (("v_mob2_map", "当前地图: -"), ("v_mob2_pv", "未选中"),
                        ("v_mob2_q", ""), ("v_mob2_info", "")):
            if getattr(self, nm, None) is None:
                setattr(self, nm, mk_sv(val))
        for nm in ("_mob2_sel", "_mob2_thumbs", "_mob2_cache", "_mob2_cells"):
            if getattr(self, nm, None) is None:
                if nm == "_mob2_sel":
                    setattr(self, nm, None)
                elif nm == "_mob2_cache":
                    setattr(self, nm, {})      # 目录 -> 文件列表 的缓存 (dict.get)
                else:
                    setattr(self, nm, [])
        for nm in ("mob2_pv_frame", "mob2_lib_frame"):
            if getattr(self, nm, None) is None:
                f = tk.Frame(host, bg=T.BG_CARD)
                setattr(self, nm, f)

    def _mobtpl_maps(self):
        """地图下拉的候选: 攻略库全部地图名 (当前路线置顶)"""
        names = []
        try:
            from vision.mapmobs import MapMobs
            mm = MapMobs()
            by = getattr(mm, "_by_name", None)
            if by is None:
                import json
                d = json.load(io.open("vision/templates/map_mobs.json",
                                      encoding="utf-8"))
                by = d.get("by_name") or {}
            names = sorted(str(k) for k in by)
        except Exception:  # noqa: BLE001
            names = []
        cur = self._mobtpl_cur_map()
        if cur and cur not in names:
            names = [cur] + names
        if cur and cur in names:                 # 当前图置顶
            names = [cur] + [n for n in names if n != cur]
        return names

    def _mobtpl_live_map(self):
        """游戏里**实际**待着的图 (挂机时由认图/地图门禁给出), 拿不到返回 """""
        try:
            loop = getattr(getattr(self, "session", None), "loop", None)
            if loop is None:
                return ""
            st = getattr(loop, "st", {}) or {}
            m = str(st.get("map") or "").strip()
            if m and m not in ("-", "?", ""):
                return m
        except Exception:  # noqa: BLE001
            return ""
        return ""

    def _mobtpl_cur_map(self):
        """当前地图: **游戏实际地图优先**, 其次配置(路线/mob.map)"""
        live = self._mobtpl_live_map()
        if live:
            return live
        try:
            from vision import moblib
            return str(moblib.resolve_map_key(self.cfg) or "")
        except Exception:  # noqa: BLE001
            return ""

    def _mobtpl_filter_maps(self, _e=None):
        """输入即过滤地图下拉 (支持中文名/编号/拼音首字母随便打一段)"""
        try:
            q = str(self.v_mobtpl_map.get() or "").strip().lower()
        except Exception:  # noqa: BLE001
            return
        allv = list(getattr(self, "_mobtpl_all_maps", []) or [])
        if not allv:
            allv = list(self.cb_mobtpl_map.cget("values") or [])
            self._mobtpl_all_maps = allv
        if not q:
            self.cb_mobtpl_map.configure(values=allv)
            return
        idx = self._mobtpl_search_blob()
        hit = []
        for v in allv:
            if q in str(v).lower():
                hit.append(v)
                continue
            if any(q in t for t in idx.get(str(v), ())):
                hit.append(v)
        self.cb_mobtpl_map.configure(values=hit or allv)

    def _mobtpl_search_blob(self):
        """地图名 -> 可检索串集合（代号/区域/世界）；支持输入数字代号或区域名过滤"""
        cache = getattr(self, "_mobtpl_search_cache", None)
        if cache is not None:
            return cache
        idx = {}
        try:
            import json as _json
            d = _json.load(io.open("vision/templates/map_mobs.json",
                                   encoding="utf-8"))
            for mid, mp in (d.get("maps") or {}).items():
                mp = mp or {}
                nm = str(mp.get("name") or "").strip()
                if not nm:
                    continue
                idx.setdefault(nm, set()).update((
                    str(mid).lower(),
                    str(mp.get("street") or "").lower(),
                    str(mp.get("world") or "").lower()))
        except Exception:  # noqa: BLE001
            idx = {}
        self._mobtpl_search_cache = idx
        return idx

    def _mobtpl_keypress(self, _e=None):
        self._mobtpl_typing = True

    def _mobtpl_focusin(self, _e=None):
        """聚焦：结束旧输入态；全量候选 + 全选文本，打字直接覆盖当前地图名"""
        self._mobtpl_typing = False
        try:
            allv = list(getattr(self, "_mobtpl_all_maps", []) or [])
            if allv:
                self.cb_mobtpl_map.configure(values=allv)
            self.cb_mobtpl_map.select_range(0, "end")
            self.cb_mobtpl_map.icursor("end")
        except Exception:  # noqa: BLE001
            pass

    def _mobtpl_focusout(self, _e=None):
        """失焦：输入态结束；若当前文本不是完整地图名则恢复为当前地图"""
        self._mobtpl_typing = False
        try:
            allv = list(getattr(self, "_mobtpl_all_maps", []) or [])
            if allv:
                self.cb_mobtpl_map.configure(values=allv)
            txt = str(self.v_mobtpl_map.get() or "").strip()
            if txt not in allv:
                cur = self._mobtpl_cur_map()
                if cur:
                    self.v_mobtpl_map.set(cur)
        except Exception:  # noqa: BLE001
            pass

    def _mobtpl_enter_map(self, _e=None):
        """回车 = 用当前输入/第一项选中 (不用鼠标点下拉)"""
        vals = list(self.cb_mobtpl_map.cget("values") or [])
        cur = str(self.v_mobtpl_map.get() or "").strip()
        if cur in vals:
            pick = cur
        elif vals:
            pick = str(vals[0])
        else:
            pick = cur
        if not pick:
            return "break"
        self._mobtpl_typing = False
        self.v_mobtpl_map.set(pick)
        self.cb_mobtpl_map.configure(
            values=list(getattr(self, "_mobtpl_all_maps", []) or vals))
        self._mobtpl_pick_map()
        return "break"

    def _mobtpl_pick_map(self, _e=None):
        """选了地图 -> 写 mob.map + 按攻略库重建本图清单"""
        self._mobtpl_typing = False
        nm = str(self.v_mobtpl_map.get() or "").strip()
        if not nm:
            return
        _rt = self.cfg.setdefault("route", {})
        _old_rt = str(_rt.get("file") or "")
        if str(_rt.get("source") or "").lower() == "newmap":
            # 新路线模式：挂机地图由 world.map_id 决定；在这里选图必须连路线一起切，
            # 否则怪模板切了、挂机路线还是旧图（实测选 遗迹发掘地Ⅲ 仍跑旧模板/旧路）。
            try:
                from vision.mapmobs import map_id_for_name
                _mid = map_id_for_name(nm)
                from newmap.route import NewRoute
                _rf = (os.path.join(NewRoute.dir_path(),
                                    NewRoute.profile_filename(_mid, "default") + ".json")
                       if _mid else "")
            except Exception:                      # noqa: BLE001
                _mid, _rf = "", ""
            if not _mid or not os.path.isfile(_rf):
                self._append(f"[mob] {nm} 没有可用的官方代号/新路线文件"
                             f"{(' (' + _mid + ')') if _mid else ''} -> 未切换挂机地图\n",
                             "err")
                cur = self._mobtpl_cur_map()
                if cur:
                    self.v_mobtpl_map.set(cur)
                self.cb_mobtpl_map.configure(
                    values=list(getattr(self, "_mobtpl_all_maps", []) or []))
                return
            self.cfg.setdefault("world", {})["map_id"] = _mid
            _rt["newmap_file"] = _mid
            _rt["newmap_profile"] = "default"
            _rt["source"] = "newmap"
            _rt["file"] = nm
            self.cfg.setdefault("mob", {})["map"] = nm
            try:
                if hasattr(self, "_nm_write_cfg"):
                    self._nm_write_cfg(_mid, _mid, "newmap", profile="default")
            except Exception as _e:                # noqa: BLE001
                self._append(f"[mob] 写 farm.yaml 失败(本次运行仍生效): {_e!r}\n", "err")
            try:
                if hasattr(self, "v_rt_name"):
                    self.v_rt_name.set(nm)
                elif hasattr(self, "v_map"):
                    self.v_map.set(nm)
            except Exception:                      # noqa: BLE001
                pass
        else:
            # 旧路线模式：沿用原行为（路线文件名 = 地图名）
            self.cfg.setdefault("mob", {})["map"] = nm
            _rt["file"] = nm
            try:
                if hasattr(self, "v_rt_name"):
                    self.v_rt_name.set(nm)
            except Exception:                      # noqa: BLE001
                pass
        if _old_rt and _old_rt != nm:
            self._append(f"[mob] 当前图 {_old_rt} -> {nm} (路线与怪清单一起切; "
                         f"本次运行生效, 下次启动沿用)\n", "head")
        else:
            self._append(f"[mob] 选中地图: {nm} -> 按攻略库重建清单\n", "head")
        self._mob2_rebuild()
        self._mobtpl_sync()

    def _page_mob_tpl(self, parent) -> None:
        wrap = tk.Frame(parent, bg=T.BG_APP)
        wrap.pack(fill="both", expand=True, padx=14, pady=12)

        # ---------------- ① 地图 + 动作 ----------------
        top = Card(wrap, "① 当前地图（按攻略库自动填怪）", pad=12)
        top.pack(fill="x")
        r0 = tk.Frame(top.body, bg=T.BG_CARD)
        r0.pack(fill="x")
        tk.Label(r0, text="地图", bg=T.BG_CARD, fg=T.TEXT,
                 font=T.F_BODY).pack(side="left", padx=(0, 6))
        try:
            from tkinter import ttk
            self.v_mobtpl_map = tk.StringVar(value=self._mobtpl_cur_map())
            self._mobtpl_all_maps = self._mobtpl_maps()
            self._mobtpl_typing = False
            self.cb_mobtpl_map = ttk.Combobox(
                r0, textvariable=self.v_mobtpl_map, width=26, state="normal",
                values=self._mobtpl_all_maps)
            self.cb_mobtpl_map.pack(side="left")
            self.cb_mobtpl_map.bind("<<ComboboxSelected>>", self._mobtpl_pick_map)
            self.cb_mobtpl_map.bind("<KeyPress>", self._mobtpl_keypress)
            self.cb_mobtpl_map.bind("<KeyRelease>", self._mobtpl_filter_maps)
            self.cb_mobtpl_map.bind("<Return>", self._mobtpl_enter_map)
            self.cb_mobtpl_map.bind("<FocusIn>", self._mobtpl_focusin)
            self.cb_mobtpl_map.bind("<FocusOut>", self._mobtpl_focusout)
        except Exception:  # noqa: BLE001
            pass
        self.lbl_mobtpl_map = tk.Label(r0, text="", bg=T.BG_CARD,
                                       fg=T.ACCENT, font=T.F_SM,
                                       justify="left", wraplength=300)
        self.lbl_mobtpl_map.pack(side="left", padx=12)
        PillButton(r0, "按此图重建清单", command=self._mobtpl_pick_map,
                   kind="ghost", width=132, height=28).pack(side="left", padx=(8, 0))
        PillButton(r0, "📋 按攻略库建怪清单", command=self._mob2_seed_from_guide,
                   kind="accent", width=170, height=28).pack(side="left", padx=(8, 0))
        br = tk.Frame(top.body, bg=T.BG_CARD)
        br.pack(fill="x", pady=(8, 0))
        PillButton(br, "▶  试认当前画面", command=self._mob2_test,
                   kind="ghost", width=140, height=28).pack(side="left")
        PillButton(br, "打开模板目录", command=self._mob2_open_dir,
                   kind="ghost", width=120, height=28).pack(side="left")
        tk.Label(br, text="勾选 = 参与识别；取消 = 不识别。右栏可手动加攻略库漏掉的怪。",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
                 justify="left", wraplength=560).pack(side="left", padx=10)

        # ---------------- ② 左: 本图怪清单 | 右: 手动加怪 ----------------
        row2 = tk.Frame(wrap, bg=T.BG_APP)
        row2.pack(fill="both", expand=True, pady=(10, 0))

        lst = Card(row2, "② 本图怪清单（勾选要识别的怪）", pad=12, autosize=False)
        lst.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.lbl_mobtpl_guide = tk.Label(
            lst.body, text="", bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP,
            justify="left", wraplength=420, anchor="w")
        self.lbl_mobtpl_guide.pack(fill="x", pady=(0, 6))
        self.mob2_map_frame = tk.Frame(lst.body, bg=T.BG_CARD)
        self.mob2_map_frame.pack(fill="both", expand=True)
        self._mob2_state_init(lst.body)

        add = Card(row2, "③ 手动加怪（兜底）", pad=12, autosize=False)
        add.pack(side="left", fill="both", expand=True)
        rq = tk.Frame(add.body, bg=T.BG_CARD)
        rq.pack(fill="x")
        tk.Label(rq, text="搜索", bg=T.BG_CARD, fg=T.TEXT,
                 font=T.F_BODY).pack(side="left", padx=(0, 6))
        ent = tk.Entry(rq, textvariable=self.v_mob2_q, width=16,
                       bg=T.BG_INPUT, fg=T.TEXT, relief="flat",
                       insertbackground=T.ACCENT, highlightthickness=1,
                       highlightbackground=T.BORDER, highlightcolor=T.ACCENT,
                       font=T.F_NUM)
        ent.pack(side="left", ipady=3)
        ent.bind("<Return>", lambda _e: self._mob2_refresh())
        PillButton(rq, "搜索", command=self._mob2_refresh, kind="ghost",
                   width=64, height=26).pack(side="left", padx=6)
        PillButton(rq, "清空", command=lambda: (self.v_mob2_q.set(""),
                                                self._mob2_refresh()),
                   kind="ghost", width=64, height=26).pack(side="left")
        PillButton(rq, "＋ 建目录", command=self._mob2_new_dir,
                   kind="accent", width=90, height=26).pack(side="left", padx=(6, 0))
        # ⚠ 这一块就是上一轮漏掉的: 帧库列表 + 「＋加入本图」
        # 40 行会超出可视区 -> 放进滚动容器, 否则下面十几行点不到
        _sf = ScrollFrame(add.body, bg=T.BG_CARD)
        _sf.pack(fill="both", expand=True, pady=(6, 0))
        self.mob2_lib_frame = _sf.body
        tk.Label(add.body, textvariable=self.v_mob2_info, bg=T.BG_CARD,
                 fg=T.TEXT_MUTED, font=T.F_CAP, justify="left",
                 wraplength=380).pack(anchor="w", pady=(6, 0))

        # ---------------- ③ 图片级勾选 | 识别参数 ----------------
        row3 = tk.Frame(wrap, bg=T.BG_APP)
        row3.pack(fill="x", pady=(10, 0))
        pv = Card(row3, "④ 图片级勾选（取消=不识别；✕=删除这张）", pad=12,
                  autosize=False)
        # ⚠ autosize=False 时**必须给 height**, 否则卡片被压成 0 高 ->
        #   缩略图建出来了也看不见 (用户实测: 点 👁 下方一片空白)
        # Card 关掉了几何传播(pack_propagate False) -> 宽高都必须显式给,
        # 否则 pack 只能按请求尺寸排, 宽度会是 1px (实测 1x330, 缩略图看不见)
        pv.configure(width=780, height=330)
        pv.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.lbl_mob2_pv = tk.Label(pv.body, textvariable=self.v_mob2_pv,
                                    bg=T.BG_CARD, fg=T.TEXT_MUTED,
                                    font=T.F_CAP, anchor="w", justify="left")
        self.lbl_mob2_pv.pack(fill="x", pady=(0, 6))
        self.mob2_pv_frame = tk.Frame(pv.body, bg=T.BG_CARD)
        self.mob2_pv_frame.pack(fill="both", expand=True)

        par = Card(row3, "⑤ 识别参数", pad=12, autosize=False)
        par.configure(width=340, height=330)   # 同上: 宽高都要给
        par.pack(side="left", anchor="n")
        FieldRow(par.body, "匹配相似度", self.v_det_conf, "0~1",
                 width=10).pack(anchor="w", pady=2)
        FieldRow(par.body, "颜色校验", self.v_color, "0=关",
                 width=10).pack(anchor="w", pady=2)
        FieldRow(par.body, "边缘复核", self.v_edge_min, "0~1",
                 width=10).pack(anchor="w", pady=2)
        FieldRow(par.body, "连续确认帧", self.v_confirm_frames, "帧",
                 width=10).pack(anchor="w", pady=2)
        CheckSquare(par.body, "镜像识别（左右翻转也认）", self.v_flip).pack(
            anchor="w", pady=(4, 2))
        PillButton(par.body, "📐  按当前画面自动定阈值",
                   command=self._mob2_autothr, kind="accent",
                   width=210, height=30).pack(anchor="w", pady=(10, 0))
        tk.Label(par.body, text="每只怪各一个阈值：素材帧和客户端渲染不总是一比一",
                 bg=T.BG_CARD, fg=T.TEXT_MUTED, font=T.F_CAP, justify="left",
                 wraplength=215).pack(anchor="w", pady=(4, 0))
        PillButton(par.body, "📌  把当前阈值写入本图",
                   command=self._save_map_thresholds, kind="ghost",
                   width=196, height=28).pack(anchor="w", pady=(8, 0))

        # 模板列表要扫目录 + 读缩略图 (实测 370ms) -> 让窗口先出来再填
        try:
            self.root.after(180, self._mob2_refresh)
            self.root.after(260, self._mobtpl_autofill)
        except Exception:  # noqa: BLE001
            self._mob2_refresh()
            self._mobtpl_autofill()
        self._mobtpl_sync()

    def _mobtpl_autofill(self):
        """② 打开页面/选了地图后: 清单为空就按攻略库自动填一次"""
        try:
            from vision import moblib
            lib = self._mob2_lib()
            if not lib:
                return
            if moblib.get_selection(lib):
                return                       # 已有清单, 尊重用户勾选
            cur = self._mobtpl_cur_map()
            if not cur:
                return
            self._mob2_rebuild()
            self._append(f"[mob] 本图清单为空 -> 已按攻略库自动填入 {cur}\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[mob] 自动填清单失败: {e!r}\n", "err")

    def _mobtpl_sync(self):
        """刷新"当前地图 / 库路径"字样 (由状态轮询调用)"""
        try:
            cur = self._mobtpl_cur_map()
            lib = self._mob2_lib()
            if hasattr(self, "lbl_mobtpl_map"):
                self.lbl_mobtpl_map.configure(
                    text=f"当前: {cur or '(未选)'}   库: "
                         f"{os.path.basename(lib) if lib else '**找不到**'}")
            if hasattr(self, "cb_mobtpl_map") and cur:
                _shown = str(self.cb_mobtpl_map.get() or "").strip()
                _busy = bool(getattr(self, "_mobtpl_typing", False))
                if not _busy:
                    try:
                        _busy = self.root.focus_get() is self.cb_mobtpl_map
                    except Exception:  # noqa: BLE001
                        _busy = False
                if _shown != cur and not _busy:
                    # 跟随游戏实际地图: 换图后下拉/清单自动切过去
                    # (用户实测: 换了图, 页面还停在上一张)
                    self.v_mobtpl_map.set(cur)
                    self.cfg.setdefault("mob", {})["map"] = cur
                    self.cfg.setdefault("route", {})["file"] = cur
                    if not getattr(self, "_mobtpl_follow_logged", "") == cur:
                        self._mobtpl_follow_logged = cur
                        self._append(f"[mob] 地图已自动跟随游戏: {_shown or '-'}"
                                     f" -> {cur} (清单按该图重建)\n", "head")
                    try:
                        self._mob2_rebuild()
                    except Exception:  # noqa: BLE001
                        pass
            if hasattr(self, "lbl_mobtpl_guide") and lib and cur:
                try:
                    from vision.mapmobs import MapMobs
                    n_guide = len(MapMobs().select_for_map(lib, cur) or [])
                except Exception:  # noqa: BLE001
                    n_guide = -1
                if n_guide == 0:
                    self.lbl_mobtpl_guide.configure(
                        fg="#e80",
                        text=f"⚠ 攻略库没有「{cur}」的怪物数据 —— 用右栏搜索手动加怪"
                             f"（会记进 _map_extra.json，换回这张图还在）")
                elif n_guide > 0:
                    self.lbl_mobtpl_guide.configure(
                        fg=T.TEXT_MUTED,
                        text=f"攻略库登记 {n_guide} 种；勾选=识别，取消=不识别")
        except Exception:  # noqa: BLE001
            pass
