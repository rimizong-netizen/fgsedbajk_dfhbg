# -*- coding: utf-8 -*-
"""新·一页 UI：定位 / 世界坐标 / 拓扑 / 路线设计 / 规划 / 诊断，全部在这一页

布局（grid）：
  row0 工具条：地图 id · 从官方图载入 · 导入平台/绳索 · 工具(选择/走/跳/下跳/绳索) · 撤销/清空 · 保存/载入 · 闭环状态
  row1 左：画布（官方平台绿线 / 绳索青线 / 传送门品红 / 巡逻黄圈 / 规划橙线 / 黄点亮圆 / 当前平台白框）
      右：三块面板（① 定位与滤波 HUD ② 路线与规划 ③ 诊断日志），各自可滚动
交互：
  · 点平台 = 选中（工具"选择"）
  · 工具=走/跳/下跳：先点 A 平台，再点 B 平台 -> 生成一条 link（记录两端的 canvas x）
  · 工具=绳索：点一条绳索 -> 加入路线
  · 巡逻：工具=巡逻，依次点平台 -> 形成顺序；最后自动检测闭环
"""
from __future__ import annotations

import io
import json
import os
import time
import tkinter as tk
from tkinter import ttk

from ui import theme as T
from newmap.mapdata import MapData
from newmap.topology import Topology
from newmap.route import NewRoute
from newmap.plan import RoutePlanner, Kalman1D

TOOLS = ("选择", "平台", "走", "跳", "下跳", "传送", "瞬移", "绳索", "巡逻", "站桩", "禁↑")
TOOL_KIND = {"走": "walk", "跳": "jump", "下跳": "drop",
             "传送": "portal", "瞬移": "teleport"}


class NewMapPageMixin:
    # =============================================================== 页面
    def _tab_newmap(self, fr) -> None:
        fr.rowconfigure(1, weight=1)
        fr.columnconfigure(0, weight=1)

        # ---------- 工具条 ----------
        bar = tk.Frame(fr, bg=T.BG_APP)
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        bar1 = tk.Frame(bar, bg=T.BG_APP)
        bar1.pack(fill="x")
        bar2 = tk.Frame(bar, bg=T.BG_APP)
        bar2.pack(fill="x", pady=(4, 0))

        # ── 第 1 行：地图 / 方案 / 文件操作 ──
        self.v_nm_map = tk.StringVar(value=self._nm_default_map())
        tk.Label(bar1, text="地图", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        # 中文名/编号 检索下拉：输入即过滤，选中或回车 = 载入该图官方图
        self.v_nm_map_q = tk.StringVar(value="")
        self._nm_map_all = []                    # 全量候选（懒加载）
        self._nm_map_typing = False          # 用户正在输入（此时不许程序改写文本）
        self.cb_nm_map = ttk.Combobox(bar1, textvariable=self.v_nm_map_q,
                                      values=[], width=26, state="normal",
                                      takefocus=True)
        self.cb_nm_map.pack(side="left", padx=(2, 4))
        self.cb_nm_map.bind("<KeyRelease>", self._nm_map_filter)
        self.cb_nm_map.bind("<Key>", self._nm_map_keypress)
        self.cb_nm_map.bind("<<ComboboxSelected>>", self._nm_map_pick)
        self.cb_nm_map.bind("<Return>", self._nm_map_pick)
        self.cb_nm_map.bind("<FocusIn>", self._nm_map_focusin)
        self.cb_nm_map.bind("<FocusOut>", self._nm_map_focusout)
        # 代号被代码改写时（切方案/应用路线）同步显示文本
        try:
            self.v_nm_map.trace_add("write", lambda *_: self._nm_map_sync_label())
        except Exception:                            # noqa: BLE001 — 老 Tk 用 trace
            try:
                self.v_nm_map.trace("w", lambda *_: self._nm_map_sync_label())
            except Exception:                        # noqa: BLE001
                pass
        tk.Label(bar1, text="方案", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_profile = tk.StringVar(value="default")
        self.cb_nm_profile = ttk.Combobox(bar1, textvariable=self.v_nm_profile,
                                          values=["default"], width=12, state="readonly")
        self.cb_nm_profile.pack(side="left", padx=(2, 4))
        self.cb_nm_profile.bind("<<ComboboxSelected>>", self._nm_profile_switch)
        tk.Button(bar1, text="另存为…", command=self._nm_profile_saveas,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(0, 2))
        tk.Button(bar1, text="删除方案", command=self._nm_profile_delete,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(0, 8))
        tk.Button(bar1, text="载入官方图", command=self._nm_load_map,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left")
        tk.Button(bar1, text="导入全部平台/绳索", command=self._nm_import_all,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(bar1, text="保存路线", command=self._nm_save,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(8, 0))
        tk.Button(bar1, text="载入路线", command=self._nm_load_route,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(4, 0))
        tk.Button(bar1, text="应用为当前挂机路线", command=self._nm_apply_active,
                  bg=T.BG_CARD, fg="#7fe0a8", relief="flat").pack(side="left", padx=(8, 0))
        self.lbl_nm_loop = tk.Label(bar1, text="闭环: 未检测", bg=T.BG_APP, fg=T.TEXT_MUTED)
        self.lbl_nm_loop.pack(side="left", padx=10)

        # ── 第 3 行：选中连接微调（只在选中 link 时可用）──
        bar3 = tk.Frame(bar, bg=T.BG_APP)
        bar3.pack(fill="x", pady=(4, 0))
        self.lbl_nm_fix = tk.Label(bar3, text="选中连接: —", bg=T.BG_APP, fg=T.TEXT_MUTED)
        self.lbl_nm_fix.pack(side="left")
        tk.Label(bar3, text="  类型", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_lk_kind = tk.StringVar(value="walk")
        self.cb_nm_lk_kind = ttk.Combobox(bar3, textvariable=self.v_nm_lk_kind,
                                          values=["walk", "jump", "drop",
                                                  "portal", "teleport"], width=10,
                                          state="readonly")
        self.cb_nm_lk_kind.pack(side="left", padx=(2, 6))
        tk.Label(bar3, text="ax", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_ax = tk.StringVar(value="")
        self.e_nm_ax = tk.Entry(bar3, textvariable=self.v_nm_ax, width=7)
        self.e_nm_ax.pack(side="left", padx=(2, 2))
        self.btn_nm_ax_m = tk.Button(bar3, text="−", width=2,
                                     command=lambda: self._nm_nudge_link("ax", -1),
                                     bg=T.BG_CARD, fg=T.TEXT, relief="flat")
        self.btn_nm_ax_m.pack(side="left")
        self.btn_nm_ax_p = tk.Button(bar3, text="+", width=2,
                                     command=lambda: self._nm_nudge_link("ax", +1),
                                     bg=T.BG_CARD, fg=T.TEXT, relief="flat")
        self.btn_nm_ax_p.pack(side="left", padx=(0, 6))
        tk.Label(bar3, text="bx", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_bx = tk.StringVar(value="")
        self.e_nm_bx = tk.Entry(bar3, textvariable=self.v_nm_bx, width=7)
        self.e_nm_bx.pack(side="left", padx=(2, 2))
        self.btn_nm_bx_m = tk.Button(bar3, text="−", width=2,
                                     command=lambda: self._nm_nudge_link("bx", -1),
                                     bg=T.BG_CARD, fg=T.TEXT, relief="flat")
        self.btn_nm_bx_m.pack(side="left")
        self.btn_nm_bx_p = tk.Button(bar3, text="+", width=2,
                                     command=lambda: self._nm_nudge_link("bx", +1),
                                     bg=T.BG_CARD, fg=T.TEXT, relief="flat")
        self.btn_nm_bx_p.pack(side="left", padx=(0, 6))
        tk.Button(bar3, text="应用微调", command=self._nm_apply_link_fix,
                  bg=T.BG_CARD, fg="#7fe0a8", relief="flat").pack(side="left")
        tk.Label(bar3, text="  （选择模式下点中一条彩色连接即可微调；Delete 删除；右键菜单）",
                 bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left", padx=8)
        tk.Button(bar3, text="使用说明", command=self._nm_help,
                  bg=T.BG_CARD, fg="#7fe0a8", relief="flat").pack(side="right")

        # ── 第 2 行：绘制工具 / 撤销清空 ──
        tk.Label(bar2, text="工具", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_tool = tk.StringVar(value="选择")
        for t in TOOLS:
            tk.Radiobutton(bar2, text=t, value=t, variable=self.v_nm_tool,
                           bg=T.BG_APP, fg=T.TEXT, selectcolor=T.BG_CARD,
                           activebackground=T.BG_APP, activeforeground=T.TEXT,
                           highlightthickness=0,
                           command=self._nm_tool_changed).pack(side="left")
        tk.Button(bar2, text="撤销", command=self._nm_undo,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(10, 0))
        tk.Button(bar2, text="清空禁↑", command=self._nm_no_up_clear,
                  bg=T.BG_CARD, fg="#f87171", relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(bar2, text="清空点亮", command=self._nm_lit_clear,
                  bg=T.BG_CARD, fg="#fbbf24", relief="flat").pack(side="left", padx=(6, 0))
        tk.Button(bar2, text="清空", command=self._nm_clear,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(4, 0))
        ttk.Separator(bar2, orient="vertical").pack(side="left", fill="y", padx=6)
        self.v_nm_show_bg = tk.BooleanVar(value=True)
        tk.Checkbutton(bar2, text="显示底图", variable=self.v_nm_show_bg,
                       command=self._nm_draw, bg=T.BG_APP, fg=T.TEXT,
                       selectcolor=T.BG_CARD, activebackground=T.BG_APP,
                       activeforeground=T.TEXT, highlightthickness=0).pack(side="left")
        tk.Label(bar2, text=" 透明度", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_bg_alpha = tk.DoubleVar(value=0.45)
        self.sc_nm_bg = tk.Scale(bar2, from_=0.10, to=1.00, resolution=0.05,
                                 orient="horizontal", length=90, showvalue=False,
                                 variable=self.v_nm_bg_alpha,
                                 command=self._nm_bg_alpha_changed,
                                 bg=T.BG_APP, fg=T.TEXT, troughcolor=T.BG_CARD,
                                 highlightthickness=0, bd=0)
        self.sc_nm_bg.pack(side="left", padx=(2, 2))
        self.lbl_nm_bg_alpha = tk.Label(bar2, text="0.45", width=4, bg=T.BG_APP,
                                        fg="#7fe0a8")
        self.lbl_nm_bg_alpha.pack(side="left")
        tk.Button(bar2, text="重置视图", command=self._nm_view_reset,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(8, 0))
        tk.Label(bar2, text="  （滚轮缩放；中键或 Shift+左键拖拽平移）",
                 bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left", padx=(6, 0))

        # ---------- 主体 ----------
        body = tk.Frame(fr, bg=T.BG_APP)
        body.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2, minsize=430)

        self.nm_cv = tk.Canvas(body, highlightthickness=0, bg="#0b0e12", bd=0,
                               width=900, height=560)
        self.nm_cv.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.nm_cv.bind("<Button-1>", self._nm_press)
        self.nm_cv.bind("<Configure>", self._nm_on_configure)
        self.nm_cv.bind("<MouseWheel>", self._nm_wheel)
        self.nm_cv.bind("<Button-3>", self._nm_right_click)
        # 平移：中键 / Shift+左键（避开左键点击、端点拖拽与右键菜单）
        self.nm_cv.bind("<Button-2>", self._nm_pan_begin)
        self.nm_cv.bind("<B2-Motion>", self._nm_pan_motion)
        self.nm_cv.bind("<ButtonRelease-2>", self._nm_pan_end)
        self.nm_cv.bind("<Shift-Button-1>", self._nm_pan_begin)
        self.nm_cv.bind("<Shift-B1-Motion>", self._nm_pan_motion)
        self.nm_cv.bind("<Shift-ButtonRelease-1>", self._nm_pan_end)
        self.nm_cv.bind("<B1-Motion>", self._nm_drag_motion)
        self.nm_cv.bind("<ButtonRelease-1>", self._nm_drag_end)
        for _k in ("<Delete>", "<BackSpace>"):
            try:
                self.root.bind(_k, self._nm_key_delete)
            except Exception:                          # noqa: BLE001
                pass

        right = tk.Frame(body, bg=T.BG_APP)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=0)
        right.rowconfigure(3, weight=1, minsize=150)
        right.rowconfigure(5, weight=2, minsize=200)
        right.columnconfigure(0, weight=1)

        tk.Label(right, text="① 定位 / 世界坐标 / 滤波", bg=T.BG_APP,
                 fg=T.TEXT_MUTED, anchor="w").grid(row=0, column=0, sticky="ew")
        self.nm_hud = tk.Label(right, text="未启动挂机", bg=T.BG_CARD, fg="#7fe0a8",
                               justify="left", anchor="w", font=("Consolas", 9))
        self.nm_hud.grid(row=1, column=0, sticky="ew", pady=(0, 6))

        tk.Label(right, text="② 路线 / 规划", bg=T.BG_APP, fg=T.TEXT_MUTED,
                 anchor="w").grid(row=2, column=0, sticky="ew")
        self.nm_info = tk.Text(right, width=46, height=12, wrap="none",
                               font=("Consolas", 9), bg="#12161c", fg="#d8dee7",
                               relief="flat", highlightthickness=0)
        self.nm_info.grid(row=3, column=0, sticky="nsew")
        _sb1 = tk.Scrollbar(right, command=self.nm_info.yview, bg=T.BG_CARD,
                            troughcolor=T.BG_APP, relief="flat")
        _sb1.grid(row=3, column=1, sticky="ns")
        self.nm_info.configure(yscrollcommand=_sb1.set)

        lbar = tk.Frame(right, bg=T.BG_APP)
        lbar.grid(row=4, column=0, sticky="ew", pady=(6, 2))
        tk.Label(lbar, text="③ 诊断日志", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        for txt, fn in (("清空", self._nm_log_clear), ("保存", self._nm_log_save),
                        ("体检", self._nm_selftest), ("校准…", self._nm_calib)):
            tk.Button(lbar, text=txt, command=fn, bg=T.BG_CARD, fg=T.TEXT,
                      relief="flat").pack(side="right", padx=(4, 0))
        self.nm_log = tk.Text(right, width=46, height=16, wrap="none",
                              font=("Consolas", 8), bg="#0d1117", fg="#9fb3c8",
                              relief="flat", highlightthickness=0)
        self.nm_log.grid(row=5, column=0, sticky="nsew")
        _sb2 = tk.Scrollbar(right, command=self.nm_log.yview, bg=T.BG_CARD,
                            troughcolor=T.BG_APP, relief="flat")
        _sb2.grid(row=5, column=1, sticky="ns")
        self.nm_log.configure(yscrollcommand=_sb2.set)

        # ---------- 状态 ----------
        self._nm = {"frame": fr, "md": None, "topo": None, "route": None, "planner": None,
                    "kf": Kalman1D(), "sel": None, "pend": None, "undo": [],
                    "path": None, "scale": 2.0, "after": None, "log": [],
                    "last_visible": False, "saved_snap": None,
                    "drag": None, "menu": None,
                    "bg_key": None, "bg_tk": None,
                    "plan_segs": [], "broken": [], "plan_ok": False,
                    "pan_x": 0.0, "pan_y": 0.0, "pan_drag": None,
                    "kf_t": 0.0, "kf_pos": None, "kf_sess": None,
                    "tick_id": None, "last_live": None,
                    "findings": [], "flash_id": None,
                    "live_draws": 0, "static_draws": 0, "skips": 0}
        try:
            fr.bind("<Map>", self._nm_on_show)          # 切回本页 -> 立即刷新一次
        except Exception:                              # noqa: BLE001
            pass
        self._nm_log("新页面就绪：先点「载入官方图」，再用工具画路线")
        try:
            self._nm_load_map()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"载入地图失败: {e!r}")
        self._nm_tick()

    # =============================================================== 基础
    # =============================================================== 状态同步（P0-2）
    def _nm_cfg_path(self) -> str:
        import sys as _sys
        cands = []
        try:
            cands.append(os.path.join(os.getcwd(), "config", "farm.yaml"))
        except Exception:                              # noqa: BLE001
            pass
        exe = getattr(_sys, "executable", "") or ""
        if exe:
            cands.append(os.path.join(os.path.dirname(exe), "config", "farm.yaml"))
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cands.append(os.path.join(root, "config", "farm.yaml"))
        for c in cands:
            if os.path.exists(c):
                return c
        return cands[0]

    def _nm_active_desc(self) -> str:
        """当前生效来源（短文案，可直接进顶部 chip）"""
        try:
            import yaml as _y
            d = _y.safe_load(open(self._nm_cfg_path(), encoding="utf-8")) or {}
        except Exception:                              # noqa: BLE001
            d = {}
        world = d.get("world") or {}
        route = d.get("route") or {}
        src = str(route.get("source", "auto") or "auto").lower()
        mid = str(world.get("map_id") or "")
        nm = str(route.get("newmap_file") or mid or "")
        tail = mid if (not nm or nm == mid) else f"{mid}/{nm[:8]}"
        if src == "legacy":
            return "legacy"
        if src == "newmap":
            return f"newmap {tail}".strip()
        try:
            p = os.path.join(self._nm_routes_new_dir(), f"{nm or mid}.json")
            if os.path.exists(p):
                return f"auto→newmap {tail}".strip()
        except Exception:                              # noqa: BLE001
            pass
        return "auto→legacy"

    def _nm_routes_new_dir(self) -> str:
        try:
            from newmap.route import NewRoute as _NR
            return _NR.dir_path()
        except Exception:                          # noqa: BLE001
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            return os.path.join(root, "config", "routes_new")

    def _nm_write_cfg(self, map_id: str, route_name: str, source: str = "newmap",
                      path: str | None = None, profile: str | None = None) -> str:
        """原子回写 farm.yaml 的 world.map_id / route.newmap_file / route.source（保留注释）"""
        from ruamel.yaml import YAML
        from core.configio import dump_yaml_atomic
        p = path or self._nm_cfg_path()
        y = YAML()
        y.width = 4096
        y.preserve_quotes = True
        with open(p, encoding="utf-8") as f:
            data = y.load(f)
        if data is None:
            data = {}
        w = data.setdefault("world", {})
        w["map_id"] = str(map_id)
        r = data.setdefault("route", {})
        r["newmap_file"] = str(route_name)
        if profile is not None:
            r["newmap_profile"] = str(profile)
        r["source"] = str(source)
        r["enabled"] = True
        try:
            from vision.mapmobs import map_name_by_id
            _nm_name = map_name_by_id(map_id)
            if _nm_name:
                r["file"] = _nm_name
                data.setdefault("mob", {})["map"] = _nm_name
        except Exception:                          # noqa: BLE001
            pass
        dump_yaml_atomic(p, data, y)
        return p

    def _nm_apply_active(self) -> None:
        """点按钮：把当前页的地图/方案设为挂机生效目标（写盘）"""
        route = self._nm.get("route")
        mid = str(getattr(route, "map_id", "") or self.v_nm_map.get()).strip()
        prof = self.v_nm_profile.get() or "default"
        self._nm_sync_active(map_id=mid, name=self._nm_filename_of(prof),
                             persist=True, announce=True, profile=prof)

    def _nm_sync_active(self, map_id: str | None = None, name: str | None = None,
                        persist: bool = True, announce: bool = True,
                        profile: str | None = None) -> bool:
        """统一同步：内存 cfg / 输入框 / 顶部 chip / 控制中心徽标 /（可选）写盘"""
        mid = str(map_id or self.v_nm_map.get() or "").strip()
        nm = str(name or mid).strip()
        if not mid:
            self._nm_log("同步失败：map_id 为空")
            return False
        # 输入框同步
        try:
            if self.v_nm_map.get().strip() != mid:
                self.v_nm_map.set(mid)
        except Exception:                              # noqa: BLE001
            pass
        # 内存配置同步：新路线的地图名以 world.map_id 的官方名为准，
        # route.file / mob.map 是它的镜像（按图选怪、控制中心显示都读它们）。
        # 以前这里特意不碰 route.file -> 切到 101030103 后仍挂着旧图名
        # “勇士部落东部入口”，怪物模板加载成旧图清单（识别不到怪）。
        try:
            cfg = getattr(self, "cfg", None)
            if isinstance(cfg, dict):
                cfg.setdefault("world", {})["map_id"] = mid
                rt = cfg.setdefault("route", {})
                rt["newmap_file"] = nm
                rt["newmap_profile"] = str(profile or "default")
                rt["source"] = "newmap"
                rt["enabled"] = True
                try:
                    from vision.mapmobs import map_name_by_id
                    _off_nm = map_name_by_id(mid)
                except Exception:                  # noqa: BLE001
                    _off_nm = ""
                if _off_nm:
                    rt["file"] = _off_nm
                    cfg.setdefault("mob", {})["map"] = _off_nm
                    try:
                        if hasattr(self, "v_rt_name"):
                            self.v_rt_name.set(_off_nm)   # trace -> v_map
                        elif hasattr(self, "v_map"):
                            self.v_map.set(_off_nm)
                    except Exception:              # noqa: BLE001
                        pass
        except Exception:                              # noqa: BLE001
            pass
        try:
            if hasattr(self, "v_rt_en"):
                self.v_rt_en.set(True)
        except Exception:                              # noqa: BLE001
            pass
        # 写盘
        saved_path = ""
        if persist:
            try:
                saved_path = self._nm_write_cfg(mid, nm, "newmap", profile=profile)
            except Exception as e:                     # noqa: BLE001
                self._nm_log(f"写 farm.yaml 失败: {e!r}")
        # 顶部 chip + 控制中心徽标
        desc = (self._nm_active_desc() if persist else f'newmap {mid}（未落盘）')
        try:
            if hasattr(self, "shell"):
                self.shell.set_map(desc)
        except Exception:                              # noqa: BLE001
            pass
        try:
            fn = getattr(self, "_refresh_route_badge", None)
            if callable(fn):
                fn()
        except Exception:                              # noqa: BLE001
            pass
        # 反馈
        live = False
        try:
            live = bool(self._session_live())
        except Exception:                              # noqa: BLE001
            live = False
        if announce:
            msg = (f"已应用为当前挂机路线: {mid} / {nm}"
                   + (f"（已写入 {saved_path}）" if saved_path else ""))
            self._nm_log(msg)
            if live:
                self._nm_log("⚠ 挂机运行中：路线已保存，请按 F1 停止后重启挂机使新路线生效")
                try:
                    self.lbl_nm_loop.config(text="⚠ 运行中：需 F1 重启生效")
                except Exception:                      # noqa: BLE001
                    pass
        return True

    def _nm_preview_only(self, why: str) -> None:
        """只预览不改挂机配置（载入官方图/载入路线时用）"""
        try:
            desc = self._nm_active_desc()
        except Exception:                              # noqa: BLE001
            desc = "-"
        self._nm_log(f"{why}（预览：未改挂机配置，当前生效 = {desc}）")

    # ---------------- 地图检索下拉（中文名 / 编号） ----------------
    def _nm_map_catalog(self) -> list:
        """["勇士部落东入口 · 金银岛 · 101040000", ...]，按名字排序"""
        if self._nm_map_all:
            return self._nm_map_all
        items = []
        try:
            import json as _json
            import sys as _sys
            rel = os.path.join("vision", "templates", "map_mobs.json")
            cands = []
            # 源码目录（打包后 = _MEI，官方数据就在里面）
            cands.append(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))), rel))
            # 运行目录 / exe 目录 / exe 同级的 engine 目录
            try:
                cands.append(os.path.join(os.getcwd(), rel))
            except Exception:                        # noqa: BLE001
                pass
            _exe = getattr(_sys, "executable", "") or ""
            if _exe:
                _ed = os.path.dirname(_exe)
                cands.append(os.path.join(_ed, rel))
                cands.append(os.path.join(_ed, "engine", rel))
            p = next((x for x in cands if os.path.exists(x)), cands[0])
            d = _json.load(io.open(p, encoding="utf-8"))
            for mid, e in (d.get("maps") or {}).items():
                nm = str((e or {}).get("name") or "").strip() or f"未命名{mid}"
                area = str((e or {}).get("street") or (e or {}).get("world") or "").strip()
                items.append(f"{nm} · {area} · {mid}" if area else f"{nm} · {mid}")
        except Exception as e:                       # noqa: BLE001
            self._nm_log(f"地图库读取失败(可手填代号): {e!r}")
        if len(items) < 10:
            self._nm_log(f"地图库没找到或不全（候选 {len(items)} 条）: {p if 'p' in dir() else '?'}"
                         " —— 检索将退化为手填代号")
        if not items:
            items = [f"{self.v_nm_map.get() or '101040000'}"]
        self._nm_map_all = sorted(items, key=lambda x: x.split(" · ")[0])
        return self._nm_map_all

    def _nm_map_label(self, mid: str) -> str:
        """代号 -> "名称 · 区域 · 代号"（找不到就原样返回代号）"""
        mid = str(mid or "").strip()
        if not mid:
            return ""
        for it in self._nm_map_catalog():
            if it.endswith(" · " + mid) or it == mid:
                return it
        return mid

    def _nm_map_sync_label(self, force: bool = False) -> None:
        """代号变了就把下拉框文本同步成"名称 · 区域 · 代号"

        用户正在输入（_nm_map_typing）或输入框有焦点且内容与规范名不同 → **不改文本**，
        否则 _nm_draw 每次刷新都会把正在打的字冲掉（表现为"点进去打不了字"）。
        """
        try:
            if not force:
                if getattr(self, "_nm_map_typing", False):
                    return
                try:
                    if self.root.focus_get() is self.cb_nm_map:
                        return
                except Exception:                    # noqa: BLE001
                    pass
            cur = str(self.v_nm_map.get() or "").strip()
            want = self._nm_map_label(cur) if cur else ""
            if want and self.v_nm_map_q.get() != want:
                self.v_nm_map_q.set(want)
        except Exception:                            # noqa: BLE001
            pass

    def _nm_map_focusin(self, _e=None) -> None:
        """聚焦：挂全量候选（懒加载）+ 全选现有文本（方便直接覆盖输入）"""
        try:
            if len(self.cb_nm_map.cget("values") or ()) == 0:
                self.cb_nm_map.configure(values=self._nm_map_catalog())
            self._nm_map_typing = False          # 刚聚焦还没开始打字
            try:
                self.cb_nm_map.select_range(0, "end")
                self.cb_nm_map.icursor("end")
            except Exception:                    # noqa: BLE001
                pass
        except Exception:                            # noqa: BLE001
            pass

    def _nm_map_focusout(self, _e=None) -> None:
        """离开输入框：结束输入态，并把文本恢复成当前代号的规范名"""
        try:
            self._nm_map_typing = False
            self._nm_map_sync_label(force=True)
        except Exception:                            # noqa: BLE001
            pass

    def _nm_map_keypress(self, _e=None) -> None:
        """有任何按键 = 进入输入态（此后 _nm_draw 不会覆盖文本）"""
        try:
            self._nm_map_typing = True
        except Exception:                            # noqa: BLE001
            pass

    def _nm_map_filter(self, _e=None) -> None:
        """输入即过滤：中文名 / 区域 / 代号 片段都命中；空 = 全量"""
        try:
            q = str(self.v_nm_map_q.get() or "").strip().lower()
            allv = self._nm_map_catalog()
            if not q:
                self.cb_nm_map.configure(values=allv)
                return
            hit = [v for v in allv if q in str(v).lower()]
            self.cb_nm_map.configure(values=hit or allv)
            # 注意：这里**不能** event_generate("<Down>") —— 每次按键都弹下拉会把
            # 焦点/键盘焦点抢到列表上，导致后续按键打不进输入框（用户反馈"无法输入"）。
            # 想展开时由用户自己按 ↓ 或点右侧箭头。
        except Exception:                            # noqa: BLE001
            pass

    @staticmethod
    def _nm_map_parse_id(text: str) -> str:
        """从"名称 · 区域 · 101040000"或"101040000"里取地图代号"""
        t = str(text or "").strip()
        if not t:
            return ""
        if " · " in t:
            t = t.rsplit(" · ", 1)[-1].strip()
        digits = "".join(ch for ch in t if ch.isdigit())
        return digits

    def _nm_map_pick(self, _e=None) -> None:
        """选中/回车 -> 设代号 + 载入该图官方图"""
        try:
            pick = str(self.cb_nm_map.get() or self.v_nm_map_q.get() or "").strip()
            mid = self._nm_map_parse_id(pick)
            if not mid:
                # 只打了中文名（如「射手村」）→ 取过滤结果第一条（名称排序，最接近的在前）
                vals = list(self.cb_nm_map.cget("values") or ())
                if vals:
                    pick = str(vals[0])
                    mid = self._nm_map_parse_id(pick)
                    self._nm_log(f"按输入匹配到: {pick}")
            if not mid:
                self._nm_log(f"没识别出地图代号: {pick!r}（可只填数字代号）")
                return
            label = self._nm_map_label(mid)
            self._nm_map_typing = False          # 选中即结束输入态
            # 先探测官方图数据是否存在：缺数据时**不要**清掉当前画布
            try:
                MapData(mid)
            except Exception as e:                   # noqa: BLE001
                cur = ""
                try:
                    cur = str((self._nm.get("route") or object()).map_id or "")
                except Exception:                    # noqa: BLE001
                    cur = ""
                self._nm_log(f"{label}：本机缺该图官方数据（{type(e).__name__}），未切换。"
                             f"可用代号手填，或把 geom/{mid}.geom.json 补进 data/world")
                if cur:
                    self.v_nm_map.set(cur)
                    self.v_nm_map_q.set(self._nm_map_label(cur))
                return
            self.v_nm_map.set(mid)
            self.v_nm_map_q.set(label)
            if label != mid:
                self._nm_log(f"选择地图: {label}")
            self._nm_load_map()
        except Exception as e:                       # noqa: BLE001
            self._nm_log(f"选择地图失败: {e!r}")

    def _nm_default_map(self) -> str:
        try:
            loop = getattr(getattr(self, "session", None), "loop", None)
            mid = str(getattr(loop, "_world_map_id", "") or "")
            if mid:
                return mid
            import yaml as _y
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            cfg = _y.safe_load(open(os.path.join(root, "config", "farm.yaml"),
                                    encoding="utf-8")) or {}
            return str(((cfg.get("world") or {}).get("map_id") or "101040000"))
        except Exception:                              # noqa: BLE001
            return "101040000"

    def _nm_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"{ts} {msg}"
        self._nm["log"].append(line)
        del self._nm["log"][:-400]
        try:
            self.nm_log.insert("end", line + "\n")
            self.nm_log.see("end")
        except Exception:                              # noqa: BLE001
            pass

    def _nm_log_clear(self) -> None:
        self._nm["log"].clear()
        try:
            self.nm_log.delete("1.0", "end")
        except Exception:                              # noqa: BLE001
            pass

    def _nm_log_save(self) -> None:
        try:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            d = os.path.join(root, "logs")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, f"newmap_{time.strftime('%Y%m%d_%H%M%S')}.log")
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(self._nm["log"]))
            self.lbl_nm_loop.config(text=f"日志已保存 {os.path.basename(p)}")
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"保存日志失败: {e!r}")

    # =============================================================== 地图/路线
    # =============================================================== 方案（P0-3）
    def _nm_refresh_profiles(self, keep: str | None = None) -> None:
        """刷新当前 map_id 的方案下拉"""
        mid = self.v_nm_map.get().strip() or "101040000"
        try:
            from newmap.route import NewRoute as _NR
            profs = _NR.list_profiles(mid)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"列方案失败: {e!r}")
            profs = []
        if not profs:
            profs = ["default"]
        try:
            self.cb_nm_profile.configure(values=profs)
        except Exception:                              # noqa: BLE001
            pass
        cur = keep if keep in profs else (self.v_nm_profile.get() or "default")
        if cur not in profs:
            cur = "default"
        self.v_nm_profile.set(cur)
        self._nm_log(f"方案列表({mid}): {profs}  当前={cur}")

    def _nm_dirty(self) -> bool:
        route = self._nm.get("route")
        snap = self._nm.get("saved_snap")
        if route is None:
            return False
        cur = route.to_dict()
        if snap is None:
            return bool(cur.get("links") or cur.get("patrol") or cur.get("ropes")
                        or len(cur.get("platforms") or []) > 1)
        return cur != snap

    def _nm_profile_path(self, map_id: str, profile: str) -> str:
        from newmap.route import NewRoute as _NR
        d = _NR.dir_path()
        return os.path.join(d, f"{_NR.profile_filename(map_id, profile)}.json")

    def _nm_profile_pick(self, title: str, initial: str = "") -> str | None:
        from tkinter import simpledialog
        name = simpledialog.askstring(title, "方案名（中文/字母/数字/下划线）：",
                                      initialvalue=initial, parent=self.root)
        if name is None:
            return None
        name = str(name).strip()
        return name or None

    def _nm_profile_saveas(self) -> None:
        route = self._nm.get("route")
        if route is None:
            return
        name = self._nm_profile_pick("另存为方案", f"{self.v_nm_profile.get()}-副本"
                                     if self.v_nm_profile.get() != "default" else "新方案")
        if not name:
            return
        from newmap.route import NewRoute as _NR
        path = self._nm_profile_path(route.map_id, name)
        if os.path.exists(path):
            from tkinter import messagebox
            if not messagebox.askyesno("方案已存在", f"{os.path.basename(path)} 已存在，覆盖？",
                                       parent=self.root):
                return
        self._nm["route"].profile = name
        saved = self._nm["route"].save_profile(name)
        self._nm["saved_snap"] = self._nm["route"].to_dict()
        self._nm_log(f"另存为方案 {name}: {saved}")
        self._nm_refresh_profiles(keep=name)
        self._nm_sync_active(map_id=route.map_id, name=self._nm_filename_of(name),
                             persist=True, announce=True)

    def _nm_filename_of(self, profile: str) -> str:
        from newmap.route import NewRoute as _NR
        return _NR.profile_filename(self.v_nm_map.get().strip(), profile)

    def _nm_profile_delete(self) -> None:
        from tkinter import messagebox
        mid = self.v_nm_map.get().strip()
        prof = self.v_nm_profile.get() or "default"
        path = self._nm_profile_path(mid, prof)
        if not os.path.exists(path):
            self._nm_log(f"方案不存在: {os.path.basename(path)}")
            return
        if not messagebox.askyesno("删除方案",
                                   f"确定删除方案「{prof}」？\n{os.path.basename(path)}",
                                   parent=self.root):
            return
        try:
            from newmap.route import NewRoute as _NR
            ok = _NR.delete_profile(mid, prof)
            self._nm_log(f"删除方案 {prof}: {'成功' if ok else '文件不存在'}")
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"删除失败: {e!r}")
            return
        self._nm_refresh_profiles(keep="default")

    def _nm_profile_switch(self, _ev=None) -> None:
        """下拉切换：有未保存改动先确认，再载入该方案"""
        from tkinter import messagebox
        route = self._nm["route"]
        if route is None:
            return
        prof = self.v_nm_profile.get() or "default"
        if self._nm_dirty() and not messagebox.askyesno(
                "未保存的改动", "当前方案有未保存的改动，切换会丢弃，继续？", parent=self.root):
            try:
                self.cb_nm_profile.set(getattr(route, "profile", "default"))
            except Exception:                          # noqa: BLE001
                pass
            return
        mid = self.v_nm_map.get().strip()
        try:
            from newmap.route import NewRoute as _NR
            r = _NR.load_profile(self._nm["topo"], mid, prof)
            self._nm["route"] = r
            self._nm["planner"] = None
            self._nm["saved_snap"] = r.to_dict()
            self._nm_log(f"切换方案 → {prof}: 平台 {len(r.platforms)} 连接 {len(r.links)} "
                         f"绳索 {len(r.ropes)} 巡逻 {len(r.patrol)}")
            self._nm_draw()
        except FileNotFoundError:
            self._nm_log(f"方案 {prof} 文件不存在（可先保存）")
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"切换方案失败: {e!r}")

    def _nm_load_map(self) -> None:
        mid = self.v_nm_map.get().strip() or "101040000"
        try:
            md = MapData(mid)
            topo = Topology(md)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"载入官方图失败: {e!r}")
            return
        self._nm.update(md=md, topo=topo, route=NewRoute(topo, mid),
                        planner=None, sel=None, pend=None, path=None,
                        bg_key=None, bg_tk=None)
        self._nm_preview_only(f"载入官方图 {mid}")
        self._nm_log(f"官方图 {mid}: 平台 {len(topo.platforms)} / 绳索 {len(topo.ropes)} "
                     f"/ 传送门 {len(topo.portals)} canvas {md.canvas_w}x{md.canvas_h}")
        self._nm_fit()
        self._nm_refresh_profiles()
        # 有默认方案就自动载入（省得用户每次点）
        try:
            from newmap.route import NewRoute as _NR
            cur = self.v_nm_profile.get() or "default"
            if os.path.exists(self._nm_profile_path(mid, cur)):
                self._nm_profile_switch()
            else:
                self._nm["saved_snap"] = self._nm["route"].to_dict()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"自动载入方案失败(忽略): {e!r}")
        self._nm_draw()

    def _nm_import_all(self) -> None:
        topo, route = self._nm["topo"], self._nm["route"]
        if topo is None or route is None:
            return
        for p in topo.platforms:
            if p.length >= 3.0:
                route.add_platform(p.id)
        for r in topo.ropes:
            if r.up is not None and r.down is not None:
                route.add_rope(r.id)
        self._nm_log(f"已导入: 平台 {len(route.platforms)} 个, 绳索 {len(route.ropes)} 条"
                     f"（连接/巡逻请用手动工具画）")
        self._nm_draw()

    def _nm_save(self) -> None:
        route = self._nm["route"]
        if route is None:
            return
        try:
            prof = self.v_nm_profile.get() or "default"
            route.profile = prof
            p = route.save_profile(prof)
            self._nm["saved_snap"] = route.to_dict()
            self._nm_log(f"路线已保存(方案 {prof}): {p}")
            try:
                from newmap.route import NewRoute as _NR
                _d = _NR.dir_path()
                self._nm_log(f"路线目录: {_d}"
                             + ("  ⚠ 这是临时解包目录，重启会丢！" if "_MEI" in _d.upper()
                                else ""))
            except Exception:                      # noqa: BLE001
                pass
            self.lbl_nm_loop.config(text=f"已保存 {os.path.basename(p)}")
            self._nm_refresh_profiles(keep=prof)
            # ★ P0-2: 保存即生效（写 farm.yaml + 顶部 chip + 控制中心），运行中给重启提示
            self._nm_sync_active(map_id=route.map_id, name=self._nm_filename_of(prof),
                                 persist=True, announce=True, profile=prof)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"保存失败: {e!r}")

    def _nm_load_route(self) -> None:
        route, topo = self._nm["route"], self._nm["topo"]
        if topo is None:
            return
        try:
            prof = self.v_nm_profile.get() or "default"
            name = self._nm_filename_of(prof)
            r = NewRoute.load(topo, name)
            r.profile = prof
            self._nm["route"] = r
            self._nm["planner"] = None
            self._nm["saved_snap"] = r.to_dict()
            self._nm_preview_only(f"载入路线 {name}（方案 {prof}）")
            self._nm_log(f"路线已载入: 平台 {len(r.platforms)} 连接 {len(r.links)} "
                         f"绳索 {len(r.ropes)} 巡逻 {len(r.patrol)}")
            self._nm_draw()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"载入路线失败(还没保存过?): {e!r}")

    def _nm_clear(self) -> None:
        route, topo = self._nm["route"], self._nm["topo"]
        if route is None:
            return
        self._nm["undo"].append(route.to_dict())
        self._nm["route"] = NewRoute(topo, route.map_id)
        self._nm["planner"] = None
        self._nm_log("已清空路线")
        self._nm_draw()

    def _nm_undo(self) -> None:
        if not self._nm["undo"]:
            return
        topo = self._nm["topo"]
        d = self._nm["undo"].pop()
        self._nm["route"] = NewRoute.from_dict(topo, d)
        self._nm["planner"] = None
        self._nm_log("已撤销")
        self._nm_draw()

    def _nm_tool_changed(self) -> None:
        self._nm["pend"] = None
        self._nm_log(f"工具: {self.v_nm_tool.get()}")

    def _nm_fit(self) -> None:
        md = self._nm["md"]
        if md is None:
            return
        w = max(200, self.nm_cv.winfo_width() - 16)
        h = max(160, self.nm_cv.winfo_height() - 16)
        self._nm["scale"] = max(0.5, min(12.0, min(w / md.canvas_w, h / md.canvas_h)))
        self._nm["pan_x"] = 0.0
        self._nm["pan_y"] = 0.0

    def _nm_on_configure(self, ev=None) -> None:
        """画布尺寸变化 -> 重新按窗口适配缩放并重绘（首次显示也走这里）"""
        w = self.nm_cv.winfo_width()
        h = self.nm_cv.winfo_height()
        if w < 60 or h < 60:
            return
        md = self._nm.get("md")
        if md is not None:
            s0 = max(0.5, min(12.0, min((w - 16) / md.canvas_w,
                                        (h - 16) / md.canvas_h)))
            if abs(s0 - float(self._nm.get("scale") or 0)) > 0.02:
                self._nm["scale"] = s0
        self._nm_draw()

    def _nm_wheel(self, ev) -> None:
        """以鼠标位置为锚点缩放：缩放后让鼠标下的那个点仍停在鼠标下"""
        md = self._nm.get("md")
        if md is None:
            return
        cx, cy = self._nm_xy(ev)                    # 缩放前鼠标下的 canvas 坐标
        old = float(self._nm.get("scale") or 2.0)
        new = max(0.5, min(16.0, old * (1.1 if ev.delta > 0 else 0.9)))
        if abs(new - old) < 1e-6:
            return
        self._nm["scale"] = new
        W = float(self.nm_cv.winfo_width())
        H = float(self.nm_cv.winfo_height())
        self._nm["pan_x"] = float(ev.x) - cx * new - (W - md.canvas_w * new) / 2.0
        self._nm["pan_y"] = float(ev.y) - cy * new - (H - md.canvas_h * new) / 2.0
        self._nm_draw()

    # =============================================================== 交互
    def _nm_xy(self, ev):
        """屏幕 -> canvas 坐标"""
        md = self._nm["md"]
        if md is None:
            return 0.0, 0.0
        ox, oy, s = self._nm_origin()
        return (ev.x - ox) / s, (ev.y - oy) / s

    def _nm_press(self, ev) -> None:
        """选择模式下先试端点拖拽；Shift+左键交给平移，不做点击"""
        try:
            if int(getattr(ev, "state", 0)) & 0x0001:      # Shift
                return
        except Exception:                              # noqa: BLE001
            pass
        try:
            if self.v_nm_tool.get() == "选择":
                cx, cy = self._nm_xy(ev)
                if self._nm_drag_begin(cx, cy):
                    return
        except Exception:                              # noqa: BLE001
            pass
        self._nm_click(ev)

    def _nm_click(self, ev) -> None:
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        if md is None or topo is None or route is None:
            return
        cx, cy = self._nm_xy(ev)
        tool = self.v_nm_tool.get()

        if tool == "绳索":
            r = topo.rope_at(cx, 3.0)
            if r is None:
                self._nm_log("这里没有绳索（点青色竖线附近）")
                return
            self._nm["undo"].append(route.to_dict())
            route.add_rope(r.id)
            self._nm_log(f"加入绳索 R{r.id} (p{r.up}↔p{r.down})")
            self._nm_draw()
            return

        plat = topo.nearest_platform(cx, cy, y_tol=8.0)
        if plat is None:
            self._nm_log(f"没点到平台 (canvas {cx:.0f},{cy:.0f})")
            return
        if tool == "选择":
            sel = self._nm_pick(cx, cy)
            if sel is None:
                sel = ("plat", int(plat.id))
            if sel != self._nm.get("sel"):
                self._nm_set_sel(sel)
            k, sid = sel
            if k == "link":
                lk = next((x for x in route.links if int(x["id"]) == int(sid)), None)
                self._nm_log(f"选中连接 #{sid}: kind={lk['kind']} "
                             f"p{lk['a']}@{lk['ax']} → p{lk['b']}@{lk['bx']}")
            elif k == "rope":
                r = next((x for x in topo.ropes if x.id == int(sid)), None)
                self._nm_log(f"选中绳索 R{sid} x={r.cx:.1f} y=[{r.cy_top:.0f},{r.cy_bot:.0f}] "
                             f"p{r.up}↔p{r.down}")
            else:
                self._nm_log(f"选中平台 p{sid}  x=[{plat.cx0:.0f},{plat.cx1:.0f}] y={plat.cy:.1f}")
            self._nm_draw()
            return
        if tool == "禁↑":
            self._nm["undo"].append(route.to_dict())
            hit = None
            for i, z in enumerate(route.no_up_zones):
                if (abs(cx - float(z.get("x", 0))) <= float(z.get("rx", 5))
                        and abs(cy - float(z.get("y", 0))) <= float(z.get("ry", 4))):
                    hit = i
                    break
            if hit is not None:
                route.del_no_up_zone(hit)
                self._nm_draw()
                self._nm_log(f"移除禁↑区 #{hit}（现在 {len(route.no_up_zones)} 个）")
            else:
                z = route.add_no_up_zone(cx, cy)
                self._nm_draw()
                self._nm_log(f"新增禁↑区：({z['x']},{z['y']}) 半径 "
                             f"{z['rx']}x{z['ry']} canvas px —— 该范围内不会按 ↑")
            return

        if tool == "平台":
            self._nm["undo"].append(route.to_dict())
            try:
                on = route.lit_add(int(plat.id)) if str(plat.id) not in \
                    (route.lit_platforms or []) else route.lit_remove(int(plat.id))
                on = bool(str(plat.id) in (route.lit_platforms or []))
                if on:
                    self._nm_after_edit(
                        f"点亮平台 p{plat.id}（序号 {len(route.lit_platforms)}；"
                        f"自动串联 {'单平台' if len(route.lit_platforms) == 1 else '闭环'}）")
                else:
                    self._nm_after_edit(
                        f"熄灭平台 p{plat.id}（其连接/巡逻点一并移除；当前 {len(route.platforms)} 个）")
            except Exception as e:                  # noqa: BLE001
                self._nm["undo"].pop()
                self._nm_log(f"点亮/熄灭平台失败: {e!r}")
            return

        if tool == "站桩":
            near = None
            for st in list(route.stations or []):
                if int(st.get("platform", -1)) == int(plat.id) and \
                        abs(float(st.get("x", 0.0)) - cx) <= 5.0:
                    near = st
                    break
            self._nm_push_undo()
            if near is not None:
                route.del_station(int(near["id"]))
                self._nm_after_edit(f"移除站桩点 S{near['id']} (p{plat.id}@{near['x']})")
                return
            try:
                st = route.add_station(int(plat.id), cx)
                self._nm_after_edit(f"新增站桩点 S{st['id']} p{st['platform']}@{st['x']} "
                                    f"y={st['y']}")
            except Exception as e:                  # noqa: BLE001
                self._nm["undo"].pop()
                self._nm_log(f"加站桩点失败: {e!r}")
            return

        if tool in ("传送", "瞬移"):
            kind = "portal" if tool == "传送" else "teleport"
            if kind == "portal":
                best = None
                for pt in topo.portals:
                    d = ((cx - pt.cx) ** 2 + (cy - pt.cy) ** 2) ** 0.5
                    if d <= 6.0 and (best is None or d < best[0]):
                        best = (d, pt)
                if best is not None:
                    pt = best[1]
                    pp = topo.nearest_platform(pt.cx, pt.cy, y_tol=10.0)
                    if pp is not None:
                        plat, cx = pp, pt.cx
                        self._nm_log(f"吸附到官方传送门 #{pt.id} @({pt.cx:.0f},{pt.cy:.0f}) "
                                     f"→ 平台 p{pp.id}")
            pend = self._nm["pend"]
            if pend is None:
                self._nm["pend"] = (plat.id, cx)
                self._nm_log(f"{tool} 起点 p{plat.id} @x={cx:.0f}，再点目标平台")
                self._nm_draw()
                return
            a, ax = pend
            b = plat.id
            self._nm["pend"] = None
            self._nm_push_undo()
            try:
                lk = route.add_link(kind, a, ax, b, cx)
                self._nm_after_edit(f"连接 #{lk['id']} {kind}: p{a}@{lk['ax']} → p{b}@{lk['bx']}")
            except Exception as e:                  # noqa: BLE001
                self._nm["undo"].pop()
                self._nm_log(f"画{tool}失败: {e!r}")
            return

        if tool == "巡逻":
            self._nm["undo"].append(route.to_dict())
            order = list(route.patrol)
            if plat.id in order:
                order.remove(plat.id)
            else:
                order.append(plat.id)
            route.set_patrol_manual(order)          # 手排过 -> patrol_auto=False
            ok, nodes = route.closed_loop()
            self.lbl_nm_loop.config(text=f"闭环: {'是' if ok else '否'} ({len(nodes)} 点)")
            self._nm_log(f"巡逻点: {route.patrol}  闭环={'是' if ok else '否'}")
            self._nm_draw()
            return
        kind = TOOL_KIND.get(tool)
        if kind is None:
            return
        pend = self._nm["pend"]
        if pend is None:
            self._nm["pend"] = (plat.id, cx)
            self._nm_log(f"起点 p{plat.id} @x={cx:.0f}，再点目标平台")
            self._nm_draw()
            return
        a, ax = pend
        b = plat.id
        self._nm["pend"] = None
        self._nm["undo"].append(route.to_dict())
        try:
            lk = route.add_link(kind, a, ax, b, cx)
            self._nm_log(f"连接 #{lk['id']} {kind}: p{a}@{lk['ax']} → p{b}@{lk['bx']}")
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"画连接失败: {e!r}")
        self._nm["planner"] = None
        self._nm_draw()

    # =============================================================== 选中 / 删除 / 微调（P1-4）
    @staticmethod
    def _nm_dist_seg(px, py, x1, y1, x2, y2) -> float:
        dx, dy = x2 - x1, y2 - y1
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return ((px - (x1 + t * dx)) ** 2 + (py - (y1 + t * dy)) ** 2) ** 0.5

    def _nm_pick(self, cx: float, cy: float):
        """按 连接 -> 绳索 -> 平台 的优先级拾取；返回 ('link',id)/('rope',id)/('plat',id)/None"""
        topo, route = self._nm["topo"], self._nm["route"]
        if topo is None or route is None:
            return None
        # 0) 手绘站桩点（菱形标记，半径 5px）
        for st in (route.stations or []):
            p = topo.plat(st.get("platform"))
            if p is None:
                continue
            if abs(cx - float(st.get("x", 0.0))) <= 3.5 and abs(cy - float(p.cy)) <= 3.5:
                return ("st", int(st.get("id", -1)))
        # 1) 连接：点到线段距离
        best = None
        for lk in route.links:
            pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
            if pa is None or pb is None:
                continue
            d = self._nm_dist_seg(cx, cy, float(lk["ax"]), pa.cy, float(lk["bx"]), pb.cy)
            if d <= 4.0 and (best is None or d < best[0]):
                best = (d, ("link", int(lk["id"])))
        if best:
            return best[1]
        # 2) 已加入路线的绳索
        rid_in = {int(r["rid"]) for r in route.ropes}
        for r in topo.ropes:
            if r.id not in rid_in:
                continue
            if abs(cx - r.cx) <= 3.0 and (r.cy_top - 4) <= cy <= (r.cy_bot + 4):
                return ("rope", int(r.id))
        # 3) 平台
        p = topo.nearest_platform(cx, cy, y_tol=8.0)
        return ("plat", int(p.id)) if p is not None else None

    def _nm_set_sel(self, sel) -> None:
        self._nm["sel"] = sel
        self._nm_fix_row_sync()
        self._nm_draw()

    def _nm_fix_row_sync(self) -> None:
        """把微调行与当前选中同步（只对 link 可用）"""
        sel = self._nm.get("sel")
        route = self._nm.get("route")
        lk = None
        if isinstance(sel, tuple) and sel[0] == "link" and route is not None:
            lk = next((x for x in route.links if int(x["id"]) == int(sel[1])), None)
        on = lk is not None
        try:
            self.lbl_nm_fix.config(
                text=(f"选中连接 #{lk['id']}  p{lk['a']}→p{lk['b']}" if on else "选中连接: —"))
        except Exception:                              # noqa: BLE001
            pass
        if on:
            try:
                self.v_nm_lk_kind.set(str(lk["kind"]))
                self.v_nm_ax.set(f"{float(lk['ax']):.1f}")
                self.v_nm_bx.set(f"{float(lk['bx']):.1f}")
            except Exception:                          # noqa: BLE001
                pass
        for w in (getattr(self, "e_nm_ax", None), getattr(self, "e_nm_bx", None),
                  getattr(self, "cb_nm_lk_kind", None),
                  getattr(self, "btn_nm_ax_m", None), getattr(self, "btn_nm_ax_p", None),
                  getattr(self, "btn_nm_bx_m", None), getattr(self, "btn_nm_bx_p", None)):
            try:
                if w is not None:
                    w.configure(state=("normal" if on else "disabled"))
            except Exception:                          # noqa: BLE001
                pass

    def _nm_push_undo(self) -> None:
        route = self._nm.get("route")
        if route is None:
            return
        self._nm["undo"].append(route.to_dict())
        del self._nm["undo"][:-60]

    def _nm_after_edit(self, msg: str = "") -> None:
        self._nm["planner"] = None
        self._nm["path"] = None
        self._nm["plan_segs"] = []
        self._nm["broken"] = []
        try:
            self._nm_recompute_plan()               # 立刻重算，画布不留一帧旧路径
        except Exception:                           # noqa: BLE001
            pass
        route = self._nm.get("route")
        if route is not None:
            try:
                ok, nodes = route.closed_loop()
                self.lbl_nm_loop.config(text=f"闭环: {'是' if ok else '否'} ({len(nodes)} 点)")
            except Exception:                          # noqa: BLE001
                pass
        if msg:
            self._nm_log(msg)
        self._nm_draw()

    def _nm_delete_selected(self) -> bool:
        sel = self._nm.get("sel")
        route = self._nm.get("route")
        if not isinstance(sel, tuple) or route is None:
            return False
        self._nm_push_undo()
        kind, sid = sel
        try:
            if kind == "link":
                ok = route.del_link(int(sid))
                self._nm_after_edit(f"删除连接 #{sid}: {'成功' if ok else '不存在'}")
            elif kind == "rope":
                ok = route.del_rope(int(sid))
                self._nm_after_edit(f"移除绳索 R{sid}: {'成功' if ok else '不在路线里'}")
            elif kind == "st":
                ok = route.del_station(int(sid))
                self._nm_after_edit(f"删除站桩点 S{sid}: {'成功' if ok else '不存在'}")
            elif kind == "plat":
                ok = route.del_platform(int(sid), cascade=True)
                self._nm_after_edit(f"移除平台 p{sid}(含关联边/巡逻): {'成功' if ok else '不在路线里'}")
            else:
                self._nm["undo"].pop()
                return False
        except Exception as e:                          # noqa: BLE001
            self._nm["undo"].pop()
            self._nm_log(f"删除失败: {e!r}")
            return False
        self._nm["sel"] = None
        self._nm_fix_row_sync()
        self._nm_draw()
        return True

    def _nm_key_delete(self, _ev=None) -> None:
        """Delete/BackSpace：焦点在输入框里就放行，否则删当前选中"""
        try:
            w = self.root.focus_get()
            cls = w.__class__.__name__.lower() if w is not None else ""
            if any(k in cls for k in ("entry", "text", "spinbox", "combobox")):
                return
        except Exception:                              # noqa: BLE001
            pass
        self._nm_delete_selected()

    def _nm_right_click(self, ev) -> None:
        try:
            cx, cy = self._nm_xy(ev)
            sel = self._nm_pick(cx, cy)
            if sel is not None:
                self._nm_set_sel(sel)
            import tkinter as _tk
            m = _tk.Menu(self.root, tearoff=0)
            self._nm["menu"] = m
            if sel is None:
                m.add_command(label="（这里没有可操作元素）", state="disabled")
            elif sel[0] == "link":
                m.add_command(label=f"删除此连接 #{sel[1]}",
                              command=self._nm_delete_selected)
                m.add_command(label="把 ax/bx 吸附到平台边沿",
                              command=lambda: self._nm_link_snap_edges(sel[1]))
            elif sel[0] == "st":
                m.add_command(label=f"删除站桩点 S{sel[1]}", command=self._nm_delete_selected)
            elif sel[0] == "rope":
                m.add_command(label=f"移除此绳索 R{sel[1]}（p 绑定保留在官方图）",
                              command=self._nm_delete_selected)
            else:
                m.add_command(label=f"从路线移除平台 p{sel[1]}（含关联边/巡逻）",
                              command=self._nm_delete_selected)
            m.tk_popup(ev.x_root, ev.y_root)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"右键菜单失败: {e!r}")

    def _nm_link_snap_edges(self, lid: int) -> None:
        route, topo = self._nm.get("route"), self._nm.get("topo")
        lk = next((x for x in (route.links if route else []) if int(x["id"]) == int(lid)), None)
        if lk is None:
            return
        pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
        if pa is None or pb is None:
            return
        self._nm_push_undo()
        ax = pa.cx1 if (pb.cx0 + pb.cx1) >= (pa.cx0 + pa.cx1) else pa.cx0
        bx = pb.cx0 if pb.cx0 >= pa.cx0 else pb.cx1
        route.update_link(lid, ax=ax + (0.5 if ax == pa.cx1 else -0.5), bx=bx)
        self._nm_after_edit(f"连接 #{lid} 端点已吸附到平台边沿 ax={ax:.1f} bx={bx:.1f}")

    def _nm_apply_link_fix(self) -> None:
        sel = self._nm.get("sel")
        route = self._nm.get("route")
        if not (isinstance(sel, tuple) and sel[0] == "link") or route is None:
            self._nm_log("先在选择模式下点中一条连接")
            return
        lid = int(sel[1])
        try:
            ax = float(self.v_nm_ax.get())
        except ValueError:
            ax = None
        try:
            bx = float(self.v_nm_bx.get())
        except ValueError:
            bx = None
        self._nm_push_undo()
        try:
            lk = route.update_link(lid, ax=ax, bx=bx, kind=self.v_nm_lk_kind.get())
            self._nm_after_edit(f"连接 #{lid} 已更新: kind={lk['kind']} ax={lk['ax']} bx={lk['bx']}")
            self._nm_fix_row_sync()
        except Exception as e:                          # noqa: BLE001
            self._nm["undo"].pop()
            self._nm_log(f"微调失败: {e!r}")

    def _nm_nudge_link(self, which: str, delta: float) -> None:
        sel = self._nm.get("sel")
        route = self._nm.get("route")
        if not (isinstance(sel, tuple) and sel[0] == "link") or route is None:
            return
        lk = next((x for x in route.links if int(x["id"]) == int(sel[1])), None)
        if lk is None:
            return
        cur = float(lk[which])
        self._nm_push_undo()
        try:
            route.update_link(int(sel[1]), **{which: cur + delta})
            self._nm_fix_row_sync()
            self._nm_after_edit()
        except Exception as e:                          # noqa: BLE001
            self._nm["undo"].pop()
            self._nm_log(f"微调失败: {e!r}")

    # ---- 端点拖拽（选择模式下点住 ax/bx 端点沿平台水平拖动）----
    def _nm_drag_begin(self, cx, cy):
        sel = self._nm.get("sel")
        route, topo = self._nm.get("route"), self._nm.get("topo")
        if not (isinstance(sel, tuple) and sel[0] == "link") or route is None:
            return False
        lk = next((x for x in route.links if int(x["id"]) == int(sel[1])), None)
        if lk is None:
            return False
        pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
        if pa is None or pb is None:
            return False
        for which, px, py in (("ax", float(lk["ax"]), pa.cy), ("bx", float(lk["bx"]), pb.cy)):
            if abs(cx - px) <= 4.0 and abs(cy - py) <= 5.0:
                self._nm_push_undo()
                self._nm["drag"] = (int(sel[1]), which)
                return True
        return False

    def _nm_drag_motion(self, ev) -> None:
        if not self._nm.get("drag"):
            return
        cx, cy = self._nm_xy(ev)
        lid, which = self._nm["drag"]
        try:
            self._nm["route"].update_link(lid, **{which: cx})
        except Exception:                              # noqa: BLE001
            pass
        self._nm_draw()

    def _nm_drag_end(self, _ev=None) -> None:
        if not self._nm.get("drag"):
            return
        lid, which = self._nm["drag"]
        self._nm["drag"] = None
        lk = next((x for x in self._nm["route"].links if int(x["id"]) == int(lid)), None)
        self._nm_after_edit(f"连接 #{lid} {which} 拖拽到 {lk[which] if lk else '?'}")

    # =============================================================== 禁↑避让区（隐藏传送门）
    def _nm_no_up_clear(self) -> None:
        route = self._nm.get("route")
        if route is None:
            return
        self._nm["undo"].append(route.to_dict())
        route.clear_no_up_zones()
        self._nm_draw()
        self._nm_log("已清空禁↑区")

    # =============================================================== 点亮平台（快捷配图）
    def _nm_lit_clear(self) -> None:
        route = self._nm.get("route")
        if route is None:
            return
        self._nm["undo"].append(route.to_dict())
        route.lit_clear()
        self._nm["planner"] = None
        self._nm_after_edit("已清空点亮（平台/巡逻/连接/绳索/站桩一并清空）")

    # =============================================================== 可见性（P2-10）
    def _nm_visible(self) -> bool:
        """本页是否真的在前台：PageStack 当前页 == 本页帧，且画布已映射"""
        try:
            fr = self._nm.get("frame")
            nb = getattr(self, "nb", None)
            if nb is not None and fr is not None:
                items = getattr(nb, "_items", None)
                if isinstance(items, (list, tuple)):
                    for k, it in enumerate(items):
                        w = it[1] if isinstance(it, (list, tuple)) and len(it) > 1 else it
                        if w is fr:
                            sel = nb.select()
                            if isinstance(sel, int) and sel != k:
                                return False
                            break
            return bool(self.nm_cv.winfo_ismapped())
        except Exception:                              # noqa: BLE001
            try:
                return bool(self.nm_cv.winfo_ismapped())
            except Exception:                          # noqa: BLE001
                return False

    def _nm_on_show(self, _ev=None) -> None:
        """切回「地图与路线」：立刻全量重绘 + 刷面板（不等 400ms 定时器）"""
        try:
            self._nm_fit()
            self._nm_draw()
            self._nm_refresh_panels()
            self._nm["last_live"] = None               # 强制下一次 tick 更新动态层
        except Exception as e:                          # noqa: BLE001
            try:
                self._nm_log(f"切回刷新失败: {e!r}")
            except Exception:                          # noqa: BLE001
                pass

    # =============================================================== 动态层（P2-10）
    def _nm_draw_live(self) -> None:
        """只重画角色黄点 + 实时标注（tag nm_live），不动静态层"""
        cv = self.nm_cv
        md = self._nm.get("md")
        if md is None:
            return
        cv.delete("nm_live")
        pos = self._nm_live_pos()
        if pos is None:
            return
        ox, oy, s = self._nm_origin()
        x = ox + float(pos[0]) * s
        y = oy + float(pos[1]) * s
        cv.create_oval(x - 5, y - 5, x + 5, y + 5, fill="#fde047", outline="#111",
                       tags=("nm_live",))
        self._nm["live_draws"] = int(self._nm.get("live_draws", 0)) + 1

    # =============================================================== 视图（P2-8）
    def _nm_origin(self, w: int | None = None, h: int | None = None):
        """统一的视图原点：返回 (ox, oy, scale)；画布/拾取/底图全部共用"""
        md = self._nm.get("md")
        s = float(self._nm.get("scale") or 2.0)
        W = float(w if w is not None else self.nm_cv.winfo_width())
        H = float(h if h is not None else self.nm_cv.winfo_height())
        cw = float(getattr(md, "canvas_w", 0) or 0)
        ch = float(getattr(md, "canvas_h", 0) or 0)
        ox = (W - cw * s) / 2.0 + float(self._nm.get("pan_x", 0.0) or 0.0)
        oy = (H - ch * s) / 2.0 + float(self._nm.get("pan_y", 0.0) or 0.0)
        return ox, oy, s

    def _nm_view_reset(self) -> None:
        self._nm["pan_x"] = 0.0
        self._nm["pan_y"] = 0.0
        self._nm_fit()
        self._nm_draw()
        self._nm_log("视图已重置（居中适配全图）")

    def _nm_pan_begin(self, ev) -> None:
        try:
            self._nm["pan_drag"] = (ev.x, ev.y,
                                    float(self._nm.get("pan_x", 0.0) or 0.0),
                                    float(self._nm.get("pan_y", 0.0) or 0.0))
            self.nm_cv.configure(cursor="fleur")
        except Exception:                              # noqa: BLE001
            self._nm["pan_drag"] = None

    def _nm_pan_motion(self, ev) -> None:
        d = self._nm.get("pan_drag")
        if not d:
            return
        x0, y0, px0, py0 = d
        self._nm["pan_x"] = px0 + (ev.x - x0)
        self._nm["pan_y"] = py0 + (ev.y - y0)
        self._nm_draw()

    def _nm_pan_end(self, _ev=None) -> None:
        self._nm["pan_drag"] = None
        try:
            self.nm_cv.configure(cursor="")
        except Exception:                              # noqa: BLE001
            pass

    # =============================================================== 整圈规划（P1-7）
    def _nm_recompute_plan(self) -> dict:
        """重算整圈闭环规划（含末点回首点），结果缓存到 _nm 里"""
        route, topo = self._nm.get("route"), self._nm.get("topo")
        res = {"segments": [], "full_path": [], "broken": [], "ok": False}
        if route is not None and len(route.patrol or []) >= 2:
            try:
                pl = RoutePlanner(route)
                res = pl.plan_patrol(route.patrol, closed=True)
                self._nm["planner"] = pl
            except Exception as e:                  # noqa: BLE001
                self._nm_log(f"整圈规划失败: {e!r}")
                self._nm["planner"] = None
        else:
            self._nm["planner"] = None
        self._nm["path"] = res.get("full_path") or []
        self._nm["plan_segs"] = res.get("segments") or []
        self._nm["broken"] = res.get("broken") or []
        self._nm["plan_ok"] = bool(res.get("ok"))
        try:
            if len(route.patrol or []) >= 2:
                txt = ("闭环: 是" if res.get("ok") else
                       f"闭环: 否（{len(self._nm['broken'])} 处断点）")
                self.lbl_nm_loop.config(text=txt)
        except Exception:                           # noqa: BLE001
            pass
        return res

    # =============================================================== 底图（P1-6）
    def _nm_bg_alpha_changed(self, _v=None) -> None:
        try:
            self.lbl_nm_bg_alpha.config(text=f"{float(self.v_nm_bg_alpha.get()):.2f}")
        except Exception:                              # noqa: BLE001
            pass
        self._nm_draw()

    BG_RGB = (11, 14, 18)          # 与画布底色 #0b0e12 一致

    def _nm_bg_image(self, md, s: float, alpha: float):
        """按 (map_id, 图对象, 缩放, 透明度) 缓存底图；返回 PhotoImage 或 None"""
        if md is None or getattr(md, "canvas", None) is None:
            return None
        try:
            tw = max(1, int(round(md.canvas_w * s)))
            th = max(1, int(round(md.canvas_h * s)))
            key = (md.map_id, id(md.canvas), round(float(s), 3), round(float(alpha), 2))
            if self._nm.get("bg_key") == key and self._nm.get("bg_tk") is not None:
                return self._nm["bg_tk"]
            import numpy as np
            import cv2
            from PIL import Image, ImageTk

            rgb = cv2.cvtColor(md.canvas, cv2.COLOR_BGR2RGB)
            interp = cv2.INTER_AREA if (tw < rgb.shape[1] or th < rgb.shape[0]) else cv2.INTER_NEAREST
            img = cv2.resize(rgb, (tw, th), interpolation=interp)
            a = float(alpha)
            if a < 1.0:
                bg = np.array(self.BG_RGB, dtype=np.float32)
                out = img.astype(np.float32) * a + bg * (1.0 - a)
                img = np.clip(out, 0, 255).astype(np.uint8)
            tk_img = ImageTk.PhotoImage(Image.fromarray(img))
            self._nm["bg_key"] = key
            self._nm["bg_tk"] = tk_img          # 强引用，防 GC 白屏
            return tk_img
        except Exception as e:                   # noqa: BLE001
            self._nm["bg_key"] = None
            self._nm["bg_tk"] = None
            try:
                self._nm_log(f"底图渲染失败(忽略): {e!r}")
            except Exception:                    # noqa: BLE001
                pass
            return None

    # =============================================================== 绘制
    def _nm_draw(self) -> None:
        try:
            self._nm_map_sync_label()           # 代号 -> 下拉显示文本（幂等）
        except Exception:                        # noqa: BLE001
            pass
        cv = self.nm_cv
        cv.delete("all")
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        # 规划缓存失效（编辑/换方案/换图都会把 planner 置 None）-> 先重算再画
        if self._nm.get("planner") is None and route is not None:
            try:
                self._nm_recompute_plan()
            except Exception:                       # noqa: BLE001
                pass
        if md is None or topo is None:
            cv.create_text(200, 80, fill="#888", text="未载入官方图")
            return
        ox, oy, s = self._nm_origin()
        W, H = cv.winfo_width(), cv.winfo_height()

        def P(x, y):
            return (ox + x * s, oy + y * s)

        # 底图（最底层）：显示开关 + 透明度 + 缩放缓存
        try:
            show_bg = bool(getattr(self, "v_nm_show_bg", None) and self.v_nm_show_bg.get())
        except Exception:                          # noqa: BLE001
            show_bg = False
        if show_bg:
            try:
                alpha = float(getattr(self, "v_nm_bg_alpha", None).get())
            except Exception:                      # noqa: BLE001
                alpha = 0.45
            tk_img = self._nm_bg_image(md, s, alpha)
            if tk_img is not None:
                cv.create_image(int(round(ox)), int(round(oy)), anchor="nw",
                                image=tk_img, tags=("bg",))
        cv.create_rectangle(ox, oy, ox + md.canvas_w * s, oy + md.canvas_h * s,
                            outline="#243040", tags=("border",))
        in_route = set(route.platforms)
        # 平台
        lit_ids = [int(x) for x in (getattr(route, "lit_platforms", []) or [])]
        for p in topo.platforms:
            col = "#5ef0a0" if p.id in in_route else "#1f6b46"
            for x1, y1, x2, y2 in p.lines:
                cv.create_line(*P(x1, y1), *P(x2, y2), fill=col, width=2)
            mx, my = P((p.cx0 + p.cx1) / 2, p.cy)
            cv.create_text(mx, my - 8, text=str(p.id), fill="#7fe0a8",
                           font=("Consolas", 8))
            if p.id in lit_ids:
                # 点亮：金黄描边 + 半透明填充 + 序号角标
                cv.create_rectangle(*P(p.cx0, p.cy - 1), *P(p.cx1, p.cy + 1),
                                    outline="#fbbf24", width=3)
                cv.create_rectangle(*P(p.cx0, p.cy - 4.5), *P(p.cx1, p.cy + 1),
                                    outline="", fill="#fbbf24",
                                    stipple="gray25", tags=("nm_lit_fill",))
                idx = lit_ids.index(p.id) + 1
                bx, by = P(p.cx1 + 2.5, p.cy - 4)
                cv.create_oval(bx - 6, by - 6, bx + 6, by + 6, fill="#fbbf24",
                               outline="#0b0e12")
                cv.create_text(bx, by, text=str(idx), fill="#111",
                               font=("Consolas", 8, "bold"))
        # 绳索
        for r in topo.ropes:
            col = "#22d3ee" if any(x["rid"] == r.id for x in route.ropes) else "#155e6b"
            cv.create_line(*P(r.cx, r.cy_top), *P(r.cx, r.cy_bot), fill=col, width=2)
            cv.create_text(*P(r.cx + 2, (r.cy_top + r.cy_bot) / 2), anchor="w",
                           text=f"R{r.id}", fill=col, font=("Consolas", 7))
        # 传送门
        for pt in topo.portals:
            x, y = P(pt.cx, pt.cy)
            cv.create_polygon(x, y - 4, x + 4, y, x, y + 4, x - 4, y,
                              fill="#f472b6", outline="")
        # 连接
        for lk in route.links:
            pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
            if pa is None or pb is None:
                continue
            kind = lk["kind"]
            col = {"walk": "#8ab4f8", "jump": "#facc15", "drop": "#fb923c",
                   "portal": "#f472b6", "teleport": "#a855f7"}.get(kind, "#ccc")
            dash = (3, 2) if kind in ("portal", "teleport") else None
            cv.create_line(*P(lk["ax"], pa.cy), *P(lk["bx"], pb.cy), fill=col,
                           width=2, dash=dash,
                           arrow=None if kind == "walk" else "last")
        # 禁↑避让区（隐藏传送门）：半透明红框 + 🚫↑
        for z in (getattr(route, "no_up_zones", []) or []):
            x0, y0 = P(float(z.get("x", 0)) - float(z.get("rx", 5)),
                       float(z.get("y", 0)) - float(z.get("ry", 4)))
            x1, y1 = P(float(z.get("x", 0)) + float(z.get("rx", 5)),
                       float(z.get("y", 0)) + float(z.get("ry", 4)))
            cv.create_rectangle(x0, y0, x1, y1, outline="#ef4444", width=2,
                                fill="#ef4444", stipple="gray25",
                                tags=("nm_no_up",))
            cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="🚫↑", fill="#fecaca",
                           font=("Segoe UI Emoji", 9), tags=("nm_no_up",))

        # 点亮平台串联预览（灰色虚线，按点击顺序 -> 回起点）
        if len(lit_ids) >= 2:
            pts = []
            for pid in lit_ids:
                p = topo.plat(pid)
                if p is not None:
                    pts.append(P((p.cx0 + p.cx1) / 2, p.cy))
            for i in range(len(pts) - 1):
                cv.create_line(*pts[i], *pts[i + 1], fill="#9ca3af",
                               width=2, dash=(4, 4), tags=("nm_lit_preview",))
            if len(pts) > 2:
                cv.create_line(*pts[-1], *pts[0], fill="#9ca3af",
                               width=2, dash=(2, 5), tags=("nm_lit_preview",))

        # 站桩点（青绿菱形 + S 编号）
        for st in (route.stations or []):
            p = topo.plat(st.get("platform"))
            if p is None:
                continue
            x, y = P(float(st.get("x", 0.0)), float(p.cy))
            cv.create_polygon(x, y - 5, x + 5, y, x, y + 5, x - 5, y,
                              fill="#2dd4bf", outline="#0b0e12")
            cv.create_text(x, y - 12, text=f"S{st.get('id')}", fill="#2dd4bf",
                           font=("Consolas", 8, "bold"))

        # 巡逻
        if route.patrol:
            pts = []
            for pid in route.patrol:
                p = topo.plat(pid)
                if p:
                    pts.append(P((p.cx0 + p.cx1) / 2, p.cy))
            for k in range(len(pts) - 1):
                cv.create_line(*pts[k], *pts[k + 1], fill="#f59e0b", dash=(4, 3))
            if len(pts) > 2:
                cv.create_line(*pts[-1], *pts[0], fill="#f59e0b", dash=(2, 3))
            for k, (x, y) in enumerate(pts, 1):
                cv.create_oval(x - 7, y - 7, x + 7, y + 7, outline="#f59e0b")
                cv.create_text(x, y, text=str(k), fill="#f59e0b",
                               font=("Consolas", 8, "bold"))
        # 整圈规划路径（橙）：逐段箭头；往返重叠时做 1.5px 垂直法向偏移
        path = self._nm.get("path") or []
        seen = {}
        for a, b, kind, x in path:
            pa, pb = topo.plat(a), topo.plat(b)
            if pa is None or pb is None:
                continue
            ax = (x.get("ax") if isinstance(x, dict) and "ax" in x
                  else (pa.cx0 + pa.cx1) / 2)
            bx = (x.get("bx") if isinstance(x, dict) and "bx" in x
                  else (pb.cx0 + pb.cx1) / 2)
            key = (round(float(ax), 1), round(pa.cy, 1), round(float(bx), 1), round(pb.cy, 1))
            n = seen.get(key, 0)
            seen[key] = n + 1
            off = 1.5 * (n % 2) * (1 if n else 0)          # 0 / +1.5 / -1.5 ...
            p1x, p1y = P(ax, pa.cy + off)
            p2x, p2y = P(bx, pb.cy + off)
            cv.create_line(p1x, p1y, p2x, p2y, fill="#f97316", width=2, arrow="last")

        # 自动串联失败（不可达）-> 平台整条标红
        for a, b in (getattr(route, "unreachable", []) or []):
            for pid in (a, b):
                p = topo.plat(pid)
                if p is not None:
                    cv.create_line(*P(p.cx0, p.cy), *P(p.cx1, p.cy),
                                   fill="#ef4444", width=4, tags=("nm_unreach",))

        # 断点（红色虚线箭头 + 中点标注）
        for a, b in (self._nm.get("broken") or []):
            pa, pb = topo.plat(a), topo.plat(b)
            if pa is None or pb is None:
                continue
            x1, y1 = P((pa.cx0 + pa.cx1) / 2, pa.cy)
            x2, y2 = P((pb.cx0 + pb.cx1) / 2, pb.cy)
            cv.create_line(x1, y1, x2, y2, fill="#ef4444", width=2,
                           dash=(5, 3), arrow="last")
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            cv.create_text(mx, my - 9, text=f"断 p{a}→p{b}", fill="#ef4444",
                           font=("Consolas", 8, "bold"))
        # 选中高亮（plat / link / rope 三种）
        sel = self._nm.get("sel")
        if isinstance(sel, tuple) and sel[0] == "plat":
            p = topo.plat(sel[1])
            if p:
                cv.create_rectangle(*P(p.cx0, p.cy), *P(p.cx1, p.cy),
                                    outline="#fff", width=2)
        elif isinstance(sel, tuple) and sel[0] == "link":
            lk = next((x for x in route.links if int(x["id"]) == int(sel[1])), None)
            if lk:
                pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
                if pa and pb:
                    ax, ay = P(float(lk["ax"]), pa.cy)
                    bx, by = P(float(lk["bx"]), pb.cy)
                    cv.create_line(ax, ay, bx, by, fill="#ffffff", width=3)
                    for (x, y), tag in (((ax, ay), "A"), ((bx, by), "B")):
                        cv.create_oval(x - 5, y - 5, x + 5, y + 5,
                                       outline="#ffffff", width=2)
                        cv.create_text(x, y - 12, text=tag, fill="#ffffff",
                                       font=("Consolas", 8, "bold"))
        elif isinstance(sel, tuple) and sel[0] == "st":
            st = next((x for x in (route.stations or []) if int(x["id"]) == int(sel[1])), None)
            if st:
                p = topo.plat(st.get("platform"))
                if p:
                    x, y = P(float(st["x"]), float(p.cy))
                    cv.create_polygon(x, y - 7, x + 7, y, x, y + 7, x - 7, y,
                                      outline="#ffffff", width=2)
        elif isinstance(sel, tuple) and sel[0] == "rope":
            r = next((x for x in topo.ropes if x.id == int(sel[1])), None)
            if r:
                cv.create_line(*P(r.cx, r.cy_top), *P(r.cx, r.cy_bot),
                               fill="#ffffff", width=3)
        if self._nm["pend"] is not None:
            a, ax = self._nm["pend"]
            p = topo.plat(a)
            if p:
                cv.create_oval(*P(ax - 3, p.cy - 3), *P(ax + 3, p.cy + 3),
                               outline="#fde047", width=2)
        # 角色（运行期）放在动态层，全量重绘后也保证在最顶层
        self._nm["static_draws"] = int(self._nm.get("static_draws", 0)) + 1
        self._nm_draw_live()
        self._nm_refresh_panels()

    def _nm_live_pos(self):
        """运行期角色画布坐标：st["wc"] -> 单源 _dot_route -> 世界坐标反算 -> None"""
        loop = getattr(getattr(self, "session", None), "loop", None)
        if loop is None:
            return None
        st = getattr(loop, "st", {}) or {}
        wc = st.get("wc")
        if wc:
            try:
                return (float(wc[0]), float(wc[1]))
            except Exception:                          # noqa: BLE001
                pass
        dr = getattr(loop, "_dot_route", None)
        if dr and len(dr) >= 2 and dr[0] is not None and dr[1] is not None:
            try:
                # 单源/新路线模式下 _dot_route 本身就是 canvas 坐标
                if float(dr[1]) <= float(getattr(self._nm.get("md"), "canvas_h", 999) or 999):
                    return (float(dr[0]), float(dr[1]))
            except Exception:                          # noqa: BLE001
                pass
        wx, wy = st.get("wx"), st.get("wy")
        md = self._nm.get("md")
        if wx is not None and wy is not None and md is not None:
            c = md.to_canvas(float(wx), float(wy))
            if c is not None:
                return (float(c[0]), float(c[1]))
        return None

    def _nm_kf_snapshot(self, pos):
        """返回 (来源, x, vx, holds, fixes, anchors, 说明)"""
        loop = getattr(getattr(self, "session", None), "loop", None)
        kf = getattr(loop, "_kf", None) if loop is not None else None
        if kf is not None:
            try:
                return ("运行期", float(kf.x) if kf.x is not None else None,
                        float(getattr(kf, "vx", 0.0) or 0.0),
                        int(getattr(kf, "holds", 0) or 0),
                        int(getattr(kf, "updated", 0) or 0),
                        int(getattr(kf, "anchors", 0) or 0),
                        "InputAwareHorizontalKalman(主循环 30Hz)")
            except Exception:                          # noqa: BLE001
                pass
        # 兜底：UI 侧 Kalman1D
        sess = id(loop) if loop is not None else None
        if sess != self._nm.get("kf_sess"):
            self._nm["kf"] = Kalman1D()
            self._nm["kf_sess"] = sess
            self._nm["kf_pos"] = None
        kf2 = self._nm["kf"]
        dirn = None
        try:
            pr = getattr(loop, "prim", None) if loop is not None else None
            if pr is not None and hasattr(pr, "held_dir"):
                dirn = pr.held_dir()
            if not dirn:
                nav = getattr(loop, "nav", None) if loop is not None else None
                dirn = getattr(nav, "last_dir", None) if nav is not None else None
        except Exception:                              # noqa: BLE001
            dirn = None
        if pos is not None:
            import time as _t
            now = _t.monotonic()
            if pos != self._nm.get("kf_pos") or (now - float(self._nm.get("kf_t") or 0)) > 0.12:
                try:
                    kf2.update(pos[0], now, dirn)
                except Exception:                      # noqa: BLE001
                    pass
                self._nm["kf_pos"] = pos
                self._nm["kf_t"] = now
        return ("UI兜底",
                kf2.x, kf2.vx, kf2.holds, kf2.fixes, kf2.anchors,
                "页面自建 Kalman1D（未拿到 loop._kf）")

    def _nm_refresh_panels(self) -> None:
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        if md is None:
            return
        loop = getattr(getattr(self, "session", None), "loop", None)
        wc = (getattr(loop, "st", {}) or {}).get("wc") if loop is not None else None
        wsnap = (getattr(loop, "st", {}) or {}).get("wsnap") if loop is not None else None
        kf = self._nm["kf"]
        hud = [f"地图 {md.map_id}   canvas {md.canvas_w}x{md.canvas_h}",
               f"平台 {len(topo.platforms)} 绳索 {len(topo.ropes)} 门 {len(topo.portals)}",
               f"路线: 平台 {len(route.platforms)} 连接 {len(route.links)} "
               f"绳索 {len(route.ropes)} 巡逻 {len(route.patrol)} "
               f"站桩 {len(getattr(route, 'stations', []) or [])}"]
        live = self._nm_live_pos()
        if wc:
            w = md.to_world(wc[0], wc[1])
            hud.append(f"黄点 canvas=({wc[0]:.0f},{wc[1]:.0f})  world="
                       f"({w[0]:.0f},{w[1]:.0f})" if w else f"黄点 canvas=({wc[0]:.0f},{wc[1]:.0f})")
        elif live is not None:
            hud.append(f"黄点 canvas=({live[0]:.0f},{live[1]:.0f})")
        if wsnap:
            hud.append(f"台沿吸附 ({wsnap[0]:.0f},{wsnap[1]:.0f})")
        if loop is None:
            hud.append("未启动挂机")
        elif live is None:
            hud.append("黄点未就绪（检查小地图裁剪/黄点识别，或 world.enabled / 单源模式）")
        try:
            src, kx, kvx, kh, kf_, ka, note = self._nm_kf_snapshot(live)
            xs = "None" if kx is None else f"{kx:.1f}"
            hud.append(f"Kalman[{src}] x={xs} vx={kvx:+.2f} 保持{kh} 校正{kf_} 重锚{ka}")
            hud.append(f"       {note}")
        except Exception:                              # noqa: BLE001
            hud.append(f"Kalman x={kf.x if kf.x is None else round(kf.x,1)} vx={kf.vx:+.2f} "
                       f"保持{kf.holds} 校正{kf.fixes} 重锚{kf.anchors}")
        try:
            self.nm_hud.config(text="\n".join(hud))
        except Exception:                              # noqa: BLE001
            pass

        info = []
        ok, nodes = route.closed_loop()
        _lit = len(getattr(route, "lit_platforms", []) or [])
        _auto = bool(getattr(route, "patrol_auto", True))
        info.append(f"闭环: {'是' if ok else '否'}   巡逻点 {route.patrol}"
                    f"{'（自动：点亮即入）' if _auto else '（手动）'}")
        if _lit <= 1 and _lit >= 0:
            info.append("单平台挂机：只点亮 1 个平台即可，不需要连边/闭环")
        sel = self._nm.get("sel")
        if isinstance(sel, tuple):
            k, sid = sel
            if k == "link":
                lk = next((x for x in route.links if int(x["id"]) == int(sid)), None)
                info.append(f"选中: 连接 #{sid} {lk['kind'] if lk else '?'} "
                            f"p{lk['a']}@{lk['ax']}→p{lk['b']}@{lk['bx']}" if lk
                            else f"选中: 连接 #{sid}(已不存在)")
            elif k == "st":
                st = next((x for x in (route.stations or []) if int(x["id"]) == int(sid)), None)
                info.append(f"选中: 站桩 S{sid} p{st['platform']}@{st['x']}" if st
                            else f"选中: 站桩 S{sid}(已不存在)")
            elif k == "rope":
                info.append(f"选中: 绳索 R{sid}")
            else:
                info.append(f"选中: 平台 p{sid}")
        if route.patrol:
            if self._nm.get("planner") is None or not self._nm.get("plan_segs"):
                try:
                    self._nm_recompute_plan()
                except Exception:                   # noqa: BLE001
                    pass
            pl = self._nm.get("planner")
            segs = self._nm.get("plan_segs") or []
            broken = self._nm.get("broken") or []
            if pl is not None and segs:
                info.append("整圈规划: " + pl.describe_patrol(
                    {"segments": segs, "broken": broken, "ok": self._nm.get("plan_ok")}))
            info.append("")
            if broken:
                for a, b in broken[:6]:
                    info.append(f"  ❌ p{a}→p{b}: 无路（缺连接/绳索/门）")
            for i, sg in enumerate(segs, 1):
                a, b, sp_ = sg["a"], sg["b"], sg.get("path")
                desc = pl.describe(sp_) if (pl is not None and sp_ is not None) else "无路"
                info.append(f"  [{i}] p{a}→p{b}: {desc}")
            for lk in route.links[:16]:
                info.append(f"  #{lk['id']} {lk['kind']:8s} p{lk['a']}@{lk['ax']} → "
                            f"p{lk['b']}@{lk['bx']}")
            for st in (route.stations or [])[:8]:
                info.append(f"  S{st['id']} p{st['platform']}@{st['x']} y={st['y']}")
        for r in route.ropes[:8]:
            info.append(f"  R{r['rid']}  p{r['up']}↔p{r['down']}")
        fs = self._nm.get("findings") or []
        if fs:
            info.append("")
            n_err = sum(1 for f in fs if f["level"] == "err")
            n_warn = sum(1 for f in fs if f["level"] == "warn")
            n_ok = sum(1 for f in fs if f["level"] == "ok")
            info.append(f"体检: 错误{n_err} 警告{n_warn} 通过{n_ok}（点击行可定位）")
            for f in fs:
                mark = {"err": "\u274c", "warn": "\u26a0", "ok": "\u2705"}.get(
                    f["level"], "·")
                info.append(f"{mark} {f['text']}")
        try:
            self.nm_info.delete("1.0", "end")
            find_start = None
            for j, ln in enumerate(info):
                self.nm_info.insert("end", ln + "\n", (f"ln{j}",))
                if find_start is None and ln.startswith("体检:"):
                    find_start = j + 1
            if fs and find_start is not None:
                for k, f in enumerate(fs):
                    tag = f"ln{find_start + k}"
                    color = {"err": "#ef4444", "warn": "#f59e0b",
                             "ok": "#7fe0a8"}.get(f["level"], "#d8dee7")
                    self.nm_info.tag_configure(tag, foreground=color)
                    if f.get("sel"):
                        self.nm_info.tag_bind(
                            tag, "<Button-1>",
                            lambda _e, _s=f["sel"]: self._nm_focus_sel(_s))
                        self.nm_info.tag_configure(tag, underline=True)
        except Exception:                              # noqa: BLE001
            pass

    # =============================================================== 定时
    def _nm_live_sig(self):
        """动态状态快照：位置 + Kalman 关键值 + 运行状态（用于"无变化不刷"）"""
        pos = self._nm_live_pos()
        if pos is not None:
            pos = (round(float(pos[0]), 2), round(float(pos[1]), 2))
        sig_kf = None
        try:
            src, kx, kvx, kh, kf_, ka, _n = self._nm_kf_snapshot(pos)
            sig_kf = (src, None if kx is None else round(float(kx), 2),
                      round(float(kvx), 2), kh, kf_, ka)
        except Exception:                              # noqa: BLE001
            pass
        loop = getattr(getattr(self, "session", None), "loop", None)
        return (pos, sig_kf, loop is not None, self._nm_visible())

    def _nm_tick(self) -> None:
        # 从别的页切回来时，把输入框对齐到"当前生效地图"（仅当当前输入不是用户刚改的草稿）
        try:
            vis = self._nm_visible()
            if vis and not self._nm.get("last_visible"):
                self._nm["last_visible"] = True
                try:
                    import yaml as _y
                    d = _y.safe_load(open(self._nm_cfg_path(), encoding="utf-8")) or {}
                    act = str(((d.get("world") or {}).get("map_id") or "")).strip()
                    cur = self.v_nm_map.get().strip()
                    if act and cur != act:
                        self.v_nm_map.set(act)
                        self._nm_log(f"切回本页：输入框对齐当前生效地图 {act}")
                except Exception:                  # noqa: BLE001
                    pass
            elif not vis:
                self._nm["last_visible"] = False
        except Exception:                          # noqa: BLE001
            pass
        # ★ 不在本页 -> 什么都不画，拉长到 1200ms 再看
        if not vis:
            self._nm["skips"] = int(self._nm.get("skips", 0)) + 1
            self._nm_schedule(1200)
            return
        # ★ 状态没变 -> 跳过动态层与面板（零空刷）
        try:
            sig = self._nm_live_sig()
        except Exception:                              # noqa: BLE001
            sig = None
        if sig is not None and sig == self._nm.get("last_live"):
            self._nm["skips"] = int(self._nm.get("skips", 0)) + 1
            self._nm_schedule(300)
            return
        self._nm["last_live"] = sig
        try:
            self._nm_draw_live()
            self._nm_refresh_panels()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"动态层刷新失败: {e!r}")
        self._nm_schedule(200)

    def _nm_schedule(self, ms: int) -> None:
        """单实例定时器：先取消旧的再排新的，避免重复挂起堆叠"""
        try:
            old = self._nm.get("tick_id")
            if old is not None:
                try:
                    self.root.after_cancel(old)
                except Exception:                      # noqa: BLE001
                    pass
            self._nm["tick_id"] = self.root.after(int(ms), self._nm_tick)
            self._nm["after"] = self._nm["tick_id"]
        except Exception:                              # noqa: BLE001
            pass

    # =============================================================== 使用说明
    NM_HELP = """【地图与路线 · 从零到跑起来】

一、第一次用（3 步）
  1) 点「载入官方图」——画布会画出官方小地图底图 + 绿色平台线 + 青色绳索(绳梯)
     日志应出现：官方图 101040000: 平台 36 / 绳索 28 / 传送门 14 canvas 250x99
  2) 点「导入全部平台/绳索」——把该图所有平台与绳索一次性加进路线（不必手画）
  3) 现在开始"连边"，见下面第二节

二、怎么连成一条能跑的路（每种工具都要点两次）
  工具「平台」：点一下平台                  = 点亮（等价旧版手绘平台；再点=熄灭）
                                           点亮=金色描边+序号角标+灰色虚线串联预览
                                           工具行「清空点亮」=一键清空（平台/巡逻/边/站桩）
                                            点亮会自动并入巡逻；只点亮 1 个 = 单平台挂机
  工具「走」  ：点击平台A → 再点平台B      = 同层走过去
  工具「跳」  ：A → B                       = 向上跳
  工具「下跳」：A → B                       = 从高处跳下去
  工具「传送」：A → B                       = 传送门（靠近官方门会自动吸附）
  工具「瞬移」：A → B                       = 瞬移边
  工具「绳索」：点青色竖线                  = 把这条绳/梯加入路线（只用于"往上爬"）
  工具「巡逻」：按顺序点平台                = 设定巡逻顺序（黄色圆圈编号）
  工具「站桩」：点平台                      = 放一个站桩点（青绿菱形；同处再点一次删除）
  工具「禁↑」：点地图上的位置                = 标记"禁按↑"避让区（隐藏传送门/易误触处）
                                            红框内不会按 ↑（爬梯/传送门前会被拦下），
                                            再点同一处=移除；「清空禁↑」一键清空
  工具「选择」：点连接/绳索/站桩/平台       = 选中（选中连接后第3行可改 ax/bx/类型）

  ★ 关键：**要走多平台就必须是闭环**，且每段都要有"去 + 回"
     （只点亮 1 个平台时不用闭环，直接单平台挂机）
      · 因为运行期绳索只能上、下跳只能下，回程要单独画
      · 顶栏「闭环:」变 是；右侧「整圈规划: 可达（共 N 段）」才算通

三、画完怎么让它生效
  1) 点「保存路线」（会写 config/routes_new/<地图id>.json，并自动设成当前挂机路线）
  2) 点「应用为当前挂机路线」（如果上一步已经自动应用可跳过）
  3) 按 **F1** 重启挂机
  4) 日志出现这几行就说明生效了：
       [route] 路线加载(新/newmap): 101040000  平台X 绳梯Y 站桩Z 连接A …
       [nav] 新路线导航就绪: … (手绘连接 A 条 / 绳索 Y 条 / 站桩 Z 个)

四、看着不对怎么查
  · 「体检」：一次列出 断路/孤立平台/不可达巡逻点/站桩越界/绳索缺绑定/配置不一致
             点某一行 → 画布自动居中并闪红圈，直接定位要修的地方
  · 画布看颜色：绿线=平台  青线=绳索  蓝线=走  黄线=跳  橙线=下跳
                品红虚线=传送门  紫虚线=瞬移  橙箭头=整圈规划  红虚线=断路
                青绿菱形=站桩  黄圈数字=巡逻顺序  黄点=角色实时位置
  · 「校准…」：调 world.foot_offset / gate_tol（坐标竖直偏移），改完立即生效；
             挂机运行中改完要 F5 保存 + F1 重启
  · 视图：滚轮=以鼠标为中心缩放；中键或 Shift+左键拖拽=平移；「重置视图」=回到居中原尺寸

五、常见坑
  · 顶栏一直「闭环: 否」→ 巡逻点少于 2 个 / 缺回程边 / 两巡逻点之间没直接连边
  · 保存了但挂机没变 → 没按 F1 重启（配置只在启动时读）
  · 点平台没反应 → 没点中绿线（容差 8px）；工具是「巡逻」时会切换选中
  · 绳索点了却没生效 → 该绳索 up/down 未绑定（体检会提示"缺少上下平台绑定"）
"""
    def _nm_help(self) -> None:
        """页内使用说明（弹窗），可一键写进诊断日志"""
        try:
            import tkinter as tk
            top = tk.Toplevel(self.root)
            top.title("地图与路线 · 使用说明")
            top.geometry("760x640")
            top.configure(bg=T.BG_APP)
            txt = tk.Text(top, wrap="word", bg="#0d1117", fg="#d8dee7",
                          font=("Microsoft YaHei UI", 9), relief="flat",
                          highlightthickness=0, padx=10, pady=8)
            sb = tk.Scrollbar(top, command=txt.yview, bg=T.BG_CARD,
                              troughcolor=T.BG_APP, relief="flat")
            txt.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            txt.pack(side="left", fill="both", expand=True)
            txt.insert("1.0", self.NM_HELP)
            txt.configure(state="disabled")
            bar = tk.Frame(top, bg=T.BG_APP)
            bar.pack(side="bottom", fill="x")
            tk.Button(bar, text="写进诊断日志", relief="flat", bg=T.BG_CARD, fg=T.TEXT,
                      command=lambda: (self._nm_log("使用说明已写入诊断日志（见上）"
                                                    if False else "使用说明：见弹窗内容"),
                                       self._nm_log(self.NM_HELP.splitlines()[0]))
                      ).pack(side="right", padx=6, pady=6)
            tk.Button(bar, text="关闭", relief="flat", bg=T.BG_CARD, fg=T.TEXT,
                      command=top.destroy).pack(side="right", pady=6)
            self._nm["help_win"] = top
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"打开使用说明失败: {e!r}")

    # =============================================================== 体检（P2-11）
    def _nm_audit(self) -> list:
        """完整体检：拓扑连通 / 孤立平台 / 特殊节点 / 配置一致性

        返回 [{"level":"err|warn|ok","text":...,"sel":("plat|link|st|rope", id)|None}]
        """
        out = []
        md, topo, route = self._nm.get("md"), self._nm.get("topo"), self._nm.get("route")
        if md is None or topo is None or route is None:
            return [{"level": "err", "text": "未载入官方图：先点「载入官方图」", "sel": None}]

        # 0) 点亮平台（快捷配图）
        _lit = [int(x) for x in (getattr(route, "lit_platforms", []) or [])]
        if not _lit:
            out.append({"level": "warn",
                        "text": "还没点亮任何平台：工具选「平台」点一下要挂的平台（1 个即可挂机）",
                        "sel": None})
        elif len(_lit) == 1:
            sp = route.single_span()
            out.append({"level": "ok",
                        "text": f"单平台挂机：p{_lit[0]} 左右端点 "
                                f"{sp[0] if sp else '?'}..{sp[1] if sp else '?'}"
                                f"（平台内往返，不需要连边）", "sel": ("plat", _lit[0])})
        else:
            out.append({"level": "ok" if not getattr(route, "unreachable", [])
                        else "err",
                        "text": (f"点亮 {len(_lit)} 个平台，自动串联"
                                 + ("成功" if not getattr(route, "unreachable", [])
                                    else f"有 {len(route.unreachable)} 处不可达")),
                        "sel": None})
        for a, b in (getattr(route, "unreachable", []) or []):
            out.append({"level": "err",
                        "text": f"不可达：p{a} → p{b}（拓扑里串不通，请补平台/绳索或改点亮顺序）",
                        "sel": ("plat", int(a))})

        # 1) 拓扑连通：整圈规划
        res = self._nm_recompute_plan()
        segs = res.get("segments") or []
        broken = res.get("broken") or []
        if len(route.patrol or []) < 2:
            if len(getattr(route, "lit_platforms", []) or []) == 1:
                out.append({"level": "ok",
                            "text": "单平台挂机（只点亮 1 个平台，无需闭环）", "sel": None})
            else:
                out.append({"level": "warn",
                            "text": "巡逻点不足 2 个：用工具「平台」点亮平台即可"
                                    "（点亮会自动并入巡逻）", "sel": None})
        elif broken:
            for a, b in broken:
                out.append({"level": "err",
                            "text": f"断路：p{a}→p{b} 无路（缺连接/绳索/传送门）",
                            "sel": ("plat", int(a))})
        else:
            out.append({"level": "ok",
                        "text": f"拓扑连通：整圈 {len(segs)} 段全部可达", "sel": None})

        # 2) 孤立平台（路线里既无连接也无绳索）
        adj = {}
        for lk in route.links:
            adj.setdefault(int(lk["a"]), set()).add(int(lk["b"]))
            adj.setdefault(int(lk["b"]), set()).add(int(lk["a"]))
        for r in route.ropes:
            if r.get("up") is not None and r.get("down") is not None:
                adj.setdefault(int(r["up"]), set()).add(int(r["down"]))
                adj.setdefault(int(r["down"]), set()).add(int(r["up"]))
        lonely = [int(p) for p in route.platforms if not adj.get(int(p))]
        if lonely:
            for pid in lonely[:8]:
                out.append({"level": "warn", "text": f"孤立平台：p{pid} 没有任何连接/绳索",
                            "sel": ("plat", pid)})
        else:
            out.append({"level": "ok", "text": "无孤立平台", "sel": None})

        # 3) 不可达巡逻点（与第一个巡逻点不连通）
        if route.patrol:
            start = int(route.patrol[0])
            seen, stack = {start}, [start]
            want = {int(x) for x in route.patrol}
            while stack:
                cur = stack.pop()
                for nb in adj.get(cur, ()):
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            miss = [p for p in want if p not in seen]
            if miss:
                for pid in miss[:6]:
                    out.append({"level": "err",
                                "text": f"不可达巡逻点：p{pid} 与 p{start} 不连通",
                                "sel": ("plat", pid)})
            else:
                out.append({"level": "ok", "text": f"巡逻点全部连通（{len(want)} 个）",
                            "sel": None})

        # 4) 站桩点合法性
        bad_st = 0
        for st in (route.stations or []):
            pid = int(st.get("platform", -1))
            p = topo.plat(pid)
            if p is None:
                bad_st += 1
                out.append({"level": "err",
                            "text": f"站桩 S{st.get('id')} 引用了不存在的平台 p{pid}",
                            "sel": ("st", int(st.get("id", -1)))})
                continue
            x = float(st.get("x", 0.0))
            if x < float(p.cx0) - 1 or x > float(p.cx1) + 1:
                bad_st += 1
                out.append({"level": "warn",
                            "text": f"站桩 S{st.get('id')} 的 x={x:.1f} 超出平台 "
                                    f"p{pid}[{p.cx0:.0f},{p.cx1:.0f}]",
                            "sel": ("st", int(st.get("id", -1)))})
        if not bad_st:
            out.append({"level": "ok",
                        "text": f"站桩点合法（{len(route.stations or [])} 个）", "sel": None})

        # 5) 传送门/瞬移/跳落 边合法性
        bad_edge = 0
        for lk in route.links:
            kind = lk["kind"]
            pa, pb = topo.plat(lk["a"]), topo.plat(lk["b"])
            if pa is None or pb is None:
                bad_edge += 1
                out.append({"level": "err",
                            "text": f"连接 #{lk['id']} {kind} 引用了不存在的平台 "
                                    f"p{lk['a']}→p{lk['b']}",
                            "sel": ("link", int(lk["id"]))})
                continue
            if kind in ("portal", "teleport", "jump", "drop"):
                for pid, p, x in (("a", pa, float(lk["ax"])), ("b", pb, float(lk["bx"]))):
                    if x < float(p.cx0) - 2 or x > float(p.cx1) + 2:
                        bad_edge += 1
                        out.append({"level": "warn",
                                    "text": f"连接 #{lk['id']} {kind} 的端点 "
                                            f"{pid} x={x:.1f} 略超出平台范围",
                                    "sel": ("link", int(lk["id"]))})
        for r in route.ropes:
            if r.get("up") is None or r.get("down") is None:
                bad_edge += 1
                out.append({"level": "warn",
                            "text": f"绳索 R{r['rid']} 缺少上下平台绑定（会被运行期跳过）",
                            "sel": ("rope", int(r["rid"]))})
        if not bad_edge:
            out.append({"level": "ok", "text": "特殊节点/边（门/瞬移/站桩/绳索）合法",
                        "sel": None})

        # 6) 配置一致性
        mid = str(md.map_id)
        prof = self.v_nm_profile.get() or "default"
        try:
            from newmap.route import NewRoute as _NR
            path = os.path.join(_NR.dir_path(), f"{_NR.profile_filename(mid, prof)}.json")
            exists = os.path.exists(path)
        except Exception:                              # noqa: BLE001
            path, exists = "", False
        if not exists:
            out.append({"level": "err",
                        "text": f"当前方案未保存：{os.path.basename(path) or prof}"
                                f"（点「保存路线」后再启动挂机）", "sel": None})
        elif self._nm_dirty():
            out.append({"level": "warn",
                        "text": "当前方案有未保存改动：先「保存路线」才会写进挂机配置",
                        "sel": None})
        else:
            out.append({"level": "ok", "text": f"方案已保存：{os.path.basename(path)}",
                        "sel": None})
        try:
            import yaml as _y
            d = _y.safe_load(open(self._nm_cfg_path(), encoding="utf-8")) or {}
            w = d.get("world") or {}
            rt = d.get("route") or {}
            same_map = str(w.get("map_id") or "") == mid
            src = str(rt.get("source") or "auto").lower()
            cfg_prof = str(rt.get("newmap_profile") or "default")
            if not same_map:
                out.append({"level": "warn",
                            "text": f"farm.yaml 的 world.map_id={w.get('map_id')!r} 与当前 "
                                    f"{mid} 不同（点「应用为当前挂机路线」同步）", "sel": None})
            elif cfg_prof != prof:
                out.append({"level": "warn",
                            "text": f"farm.yaml 生效方案={cfg_prof} 与当前 {prof} 不同",
                            "sel": None})
            elif src == "legacy":
                out.append({"level": "warn",
                            "text": "farm.yaml route.source=legacy：挂机仍在用旧路线",
                            "sel": None})
            else:
                out.append({"level": "ok",
                            "text": f"配置一致：world.map_id={mid} / 方案 {prof} / source={src}",
                            "sel": None})
        except Exception as e:                          # noqa: BLE001
            out.append({"level": "warn", "text": f"读 farm.yaml 失败: {e!r}", "sel": None})
        try:
            if bool(self._session_live()):
                out.append({"level": "warn",
                            "text": "挂机运行中：体检/校准的改动需 F5 保存 + F1 重启后生效",
                            "sel": None})
        except Exception:                              # noqa: BLE001
            pass
        return out

    def _nm_focus_sel(self, sel) -> None:
        """把视图居中到某元素并闪烁高亮"""
        md, topo, route = self._nm.get("md"), self._nm.get("topo"), self._nm.get("route")
        if md is None or topo is None or sel is None:
            return
        kind, sid = sel
        cx = cy = None
        if kind == "plat":
            p = topo.plat(sid)
            if p:
                cx, cy = (p.cx0 + p.cx1) / 2.0, p.cy
        elif kind == "link":
            lk = next((x for x in route.links if int(x["id"]) == int(sid)), None)
            pa, pb = (topo.plat(lk["a"]), topo.plat(lk["b"])) if lk else (None, None)
            if pa and pb:
                cx, cy = (float(lk["ax"]) + float(lk["bx"])) / 2.0, (pa.cy + pb.cy) / 2.0
        elif kind == "st":
            st = next((x for x in (route.stations or []) if int(x["id"]) == int(sid)), None)
            p = topo.plat(st.get("platform")) if st else None
            if st and p:
                cx, cy = float(st["x"]), p.cy
        elif kind == "rope":
            r = next((x for x in topo.ropes if int(x.id) == int(sid)), None)
            if r:
                cx, cy = r.cx, (r.cy_top + r.cy_bot) / 2.0
        if cx is None or cy is None:
            return
        try:
            s = float(self._nm.get("scale") or 2.0)
            W = float(self.nm_cv.winfo_width())
            H = float(self.nm_cv.winfo_height())
            self._nm["pan_x"] = W / 2.0 - cx * s - (W - md.canvas_w * s) / 2.0
            self._nm["pan_y"] = H / 2.0 - cy * s - (H - md.canvas_h * s) / 2.0
        except Exception:                              # noqa: BLE001
            pass
        self._nm_set_sel((kind, int(sid)))
        self._nm_draw()
        # 闪烁一次：画个红圈，600ms 后删掉
        try:
            ox, oy, sc = self._nm_origin()
            x, y = ox + cx * sc, oy + cy * sc
            self.nm_cv.delete("nm_flash")
            self.nm_cv.create_oval(x - 12, y - 12, x + 12, y + 12, outline="#ef4444",
                                   width=3, tags=("nm_flash",))
            old = self._nm.get("flash_id")
            if old is not None:
                try:
                    self.root.after_cancel(old)
                except Exception:                      # noqa: BLE001
                    pass
            self._nm["flash_id"] = self.root.after(
                600, lambda: self.nm_cv.delete("nm_flash"))
        except Exception:                              # noqa: BLE001
            pass
        self._nm_log(f"已定位到 {kind} #{sid}")

    def _nm_audit_show(self) -> list:
        """体检并把结果写进右侧 ② 面板（可点击定位）+ 日志"""
        fs = self._nm_audit()
        self._nm["findings"] = fs
        n_err = sum(1 for f in fs if f["level"] == "err")
        n_warn = sum(1 for f in fs if f["level"] == "warn")
        n_ok = sum(1 for f in fs if f["level"] == "ok")
        try:
            self.lbl_nm_loop.config(text=f"体检: 错误{n_err} 警告{n_warn}")
            self._nm_refresh_panels()          # 体检结果常驻面板（颜色 + 点击定位）
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"体检结果渲染失败: {e!r}")
        for f in fs:
            self._nm_log(f"[体检][{f['level']}] {f['text']}")
        return fs

    # =============================================================== 校准（P2-11）
    def _nm_calib(self) -> None:
        """坐标/小地图校准：改 world 段（foot_offset / gate / calibrate / kalman…）并写回"""
        from tkinter import messagebox, simpledialog
        md = self._nm.get("md")
        if md is None:
            messagebox.showwarning("校准", "先载入官方图", parent=self.root)
            return
        try:
            import yaml as _y
            d = _y.safe_load(open(self._nm_cfg_path(), encoding="utf-8")) or {}
            w = d.get("world") or {}
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"读配置失败: {e!r}")
            return
        cur = float(w.get("foot_offset", 45.0) or 45.0)
        ans = simpledialog.askstring(
            "坐标/小地图校准",
            "台沿表面 → 角色中心的竖直偏移 foot_offset（px，默认 45）\n"
            f"当前 {cur:g}；直接回车保持不变：",
            initialvalue=f"{cur:g}", parent=self.root)
        if ans is None:
            return
        try:
            off = float(str(ans).strip() or cur)
        except ValueError:
            self._nm_log("校准取消：输入不是数字")
            return
        keys = {"foot_offset": off}
        try:
            gt = simpledialog.askstring(
                "坐标/小地图校准",
                f"门禁容差 gate_tol（px，当前 {w.get('gate_tol', 60)}）；回车保持不变：",
                initialvalue=str(w.get("gate_tol", 60)), parent=self.root)
            if gt not in (None, ""):
                keys["gate_tol"] = float(gt)
        except Exception:                              # noqa: BLE001
            pass
        try:
            self._nm_write_world_cfg(keys)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"写回校准失败: {e!r}")
            return
        self._nm_log(f"校准已写回 farm.yaml: {keys}")
        # 立刻刷新静态层与动态层（不用重启界面）
        try:
            live = getattr(getattr(self, "session", None), "loop", None)
            if live is not None:
                live._world_cal_done = False           # 让运行期下次重新校准
                live._world_foot = keys.get("foot_offset", getattr(live, "_world_foot", 45.0))
                if "gate_tol" in keys:
                    live._world_gate_tol = keys["gate_tol"]
            self._nm_draw()
            self._nm_draw_live()
            self._nm_refresh_panels()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"刷新失败: {e!r}")
        try:
            if bool(self._session_live()):
                self._nm_log("⚠ 挂机运行中：校准已保存，请 F5 保存参数 + F1 重启使主循环生效")
        except Exception:                              # noqa: BLE001
            pass

    def _nm_write_world_cfg(self, keys: dict) -> str:
        """把 world 段的若干键原子写回 farm.yaml（保留注释）"""
        from ruamel.yaml import YAML
        from core.configio import dump_yaml_atomic
        p = self._nm_cfg_path()
        y = YAML()
        y.width = 4096
        y.preserve_quotes = True
        with open(p, encoding="utf-8") as f:
            data = y.load(f)
        if data is None:
            data = {}
        w = data.setdefault("world", {})
        for k, v in keys.items():
            w[k] = v
        dump_yaml_atomic(p, data, y)
        return p

    def _nm_selftest(self) -> None:
        """「体检」按钮：跑完整分级体检（保留旧日志明细）"""
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        if md is None:
            return
        self._nm_audit_show()
        return
        ok, nodes = route.closed_loop()
        res = self._nm_recompute_plan()
        self._nm_draw()
        broken = res.get("broken") or []
        segs = res.get("segments") or []
        self._nm_log(f"自检: 结构闭环={ok} 巡逻={route.patrol} "
                     f"整圈段数={len(segs)} 可达={len(segs) - len(broken)} "
                     f"断点={len(broken)}")
        for a, b in broken:
            self._nm_log(f"  断点: p{a}→p{b} 无路（补连接/绳索/传送门）")
        for i, sg in enumerate(segs, 1):
            sp_ = sg.get("path")
            d = (RoutePlanner(route).describe(sp_) if sp_ is not None else "无路")
            self._nm_log(f"  [{i}] p{sg['a']}→p{sg['b']}: {d}")
