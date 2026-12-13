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

import os
import time
import tkinter as tk

from ui import theme as T
from newmap.mapdata import MapData
from newmap.topology import Topology
from newmap.route import NewRoute
from newmap.plan import RoutePlanner, Kalman1D

TOOLS = ("选择", "走", "跳", "下跳", "绳索", "巡逻")
TOOL_KIND = {"走": "walk", "跳": "jump", "下跳": "drop"}


class NewMapPageMixin:
    # =============================================================== 页面
    def _tab_newmap(self, fr) -> None:
        fr.rowconfigure(1, weight=1)
        fr.columnconfigure(0, weight=1)

        # ---------- 工具条 ----------
        bar = tk.Frame(fr, bg=T.BG_APP)
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        self.v_nm_map = tk.StringVar(value=self._nm_default_map())
        tk.Label(bar, text="地图", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        tk.Entry(bar, textvariable=self.v_nm_map, width=12).pack(side="left", padx=(2, 8))
        tk.Button(bar, text="载入官方图", command=self._nm_load_map,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left")
        tk.Button(bar, text="导入全部平台/绳索", command=self._nm_import_all,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(6, 0))

        tk.Label(bar, text="  工具", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_nm_tool = tk.StringVar(value="选择")
        for t in TOOLS:
            tk.Radiobutton(bar, text=t, value=t, variable=self.v_nm_tool,
                           bg=T.BG_APP, fg=T.TEXT, selectcolor=T.BG_CARD,
                           activebackground=T.BG_APP, activeforeground=T.TEXT,
                           highlightthickness=0,
                           command=self._nm_tool_changed).pack(side="left")

        tk.Button(bar, text="撤销", command=self._nm_undo,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(8, 0))
        tk.Button(bar, text="清空", command=self._nm_clear,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(4, 0))
        tk.Button(bar, text="保存路线", command=self._nm_save,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(8, 0))
        tk.Button(bar, text="载入路线", command=self._nm_load_route,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat").pack(side="left", padx=(4, 0))
        tk.Button(bar, text="应用为当前挂机路线", command=self._nm_apply_active,
                  bg=T.BG_CARD, fg="#7fe0a8", relief="flat").pack(side="left", padx=(8, 0))
        self.lbl_nm_loop = tk.Label(bar, text="闭环: 未检测", bg=T.BG_APP, fg=T.TEXT_MUTED)
        self.lbl_nm_loop.pack(side="left", padx=10)

        # ---------- 主体 ----------
        body = tk.Frame(fr, bg=T.BG_APP)
        body.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2, minsize=430)

        self.nm_cv = tk.Canvas(body, highlightthickness=0, bg="#0b0e12", bd=0,
                               width=900, height=560)
        self.nm_cv.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.nm_cv.bind("<Button-1>", self._nm_click)
        self.nm_cv.bind("<Configure>", self._nm_on_configure)
        self.nm_cv.bind("<MouseWheel>", self._nm_wheel)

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
                        ("自检", self._nm_selftest)):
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
        self._nm = {"md": None, "topo": None, "route": None, "planner": None,
                    "kf": Kalman1D(), "sel": None, "pend": None, "undo": [],
                    "path": None, "scale": 2.0, "after": None, "log": [],
                    "last_visible": False}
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
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(root, "config", "routes_new")

    def _nm_write_cfg(self, map_id: str, route_name: str, source: str = "newmap",
                      path: str | None = None) -> str:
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
        r["source"] = str(source)
        r["enabled"] = True
        dump_yaml_atomic(p, data, y)
        return p

    def _nm_apply_active(self) -> None:
        """点按钮：把当前页的地图/方案设为挂机生效目标（写盘）"""
        route = self._nm.get("route")
        name = str(getattr(route, "map_id", "") or self.v_nm_map.get()).strip()
        self._nm_sync_active(map_id=name, name=name, persist=True, announce=True)

    def _nm_sync_active(self, map_id: str | None = None, name: str | None = None,
                        persist: bool = True, announce: bool = True) -> bool:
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
        # 内存配置同步（不碰 route.file，避免 v_rt_name -> v_map 联动）
        try:
            cfg = getattr(self, "cfg", None)
            if isinstance(cfg, dict):
                cfg.setdefault("world", {})["map_id"] = mid
                rt = cfg.setdefault("route", {})
                rt["newmap_file"] = nm
                rt["source"] = "newmap"
                rt["enabled"] = True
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
                saved_path = self._nm_write_cfg(mid, nm, "newmap")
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
    def _nm_load_map(self) -> None:
        mid = self.v_nm_map.get().strip() or "101040000"
        try:
            md = MapData(mid)
            topo = Topology(md)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"载入官方图失败: {e!r}")
            return
        self._nm.update(md=md, topo=topo, route=NewRoute(topo, mid),
                        planner=None, sel=None, pend=None, path=None)
        self._nm_preview_only(f"载入官方图 {mid}")
        self._nm_log(f"官方图 {mid}: 平台 {len(topo.platforms)} / 绳索 {len(topo.ropes)} "
                     f"/ 传送门 {len(topo.portals)} canvas {md.canvas_w}x{md.canvas_h}")
        self._nm_fit()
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
            p = route.save()
            self._nm_log(f"路线已保存: {p}")
            self.lbl_nm_loop.config(text=f"已保存 {os.path.basename(p)}")
            # ★ P0-2: 保存即生效（写 farm.yaml + 顶部 chip + 控制中心），运行中给重启提示
            _nm_name = os.path.splitext(os.path.basename(p))[0]
            self._nm_sync_active(map_id=route.map_id, name=_nm_name,
                                 persist=True, announce=True)
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"保存失败: {e!r}")

    def _nm_load_route(self) -> None:
        route, topo = self._nm["route"], self._nm["topo"]
        if topo is None:
            return
        try:
            name = self.v_nm_map.get().strip()
            r = NewRoute.load(topo, name)
            self._nm["route"] = r
            self._nm["planner"] = None
            self._nm_preview_only(f"载入路线 {name}")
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
        self._nm["scale"] = max(0.5, min(16.0, self._nm["scale"] * (1.1 if ev.delta > 0 else 0.9)))
        self._nm_draw()

    # =============================================================== 交互
    def _nm_xy(self, ev):
        """屏幕 -> canvas 坐标"""
        md = self._nm["md"]
        if md is None:
            return 0.0, 0.0
        s = self._nm["scale"]
        w = self.nm_cv.winfo_width()
        h = self.nm_cv.winfo_height()
        ox = (w - md.canvas_w * s) / 2
        oy = (h - md.canvas_h * s) / 2
        return (ev.x - ox) / s, (ev.y - oy) / s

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
            self._nm["sel"] = plat.id
            self._nm_log(f"选中平台 p{plat.id}  x=[{plat.cx0:.0f},{plat.cx1:.0f}] "
                         f"y={plat.cy:.1f}")
            self._nm_draw()
            return
        if tool == "巡逻":
            self._nm["undo"].append(route.to_dict())
            if plat.id in route.patrol:
                route.patrol.remove(plat.id)
            else:
                route.patrol.append(plat.id)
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

    # =============================================================== 绘制
    def _nm_draw(self) -> None:
        cv = self.nm_cv
        cv.delete("all")
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        if md is None or topo is None:
            cv.create_text(200, 80, fill="#888", text="未载入官方图")
            return
        s = self._nm["scale"]
        W, H = cv.winfo_width(), cv.winfo_height()
        ox = (W - md.canvas_w * s) / 2
        oy = (H - md.canvas_h * s) / 2

        def P(x, y):
            return (ox + x * s, oy + y * s)

        cv.create_rectangle(ox, oy, ox + md.canvas_w * s, oy + md.canvas_h * s,
                            outline="#243040")
        in_route = set(route.platforms)
        # 平台
        for p in topo.platforms:
            col = "#3ddc84" if p.id in in_route else "#1f6b46"
            for x1, y1, x2, y2 in p.lines:
                cv.create_line(*P(x1, y1), *P(x2, y2), fill=col, width=2)
            mx, my = P((p.cx0 + p.cx1) / 2, p.cy)
            cv.create_text(mx, my - 8, text=str(p.id), fill="#7fe0a8",
                           font=("Consolas", 8))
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
            col = {"walk": "#8ab4f8", "jump": "#facc15", "drop": "#fb923c"}.get(kind, "#ccc")
            cv.create_line(*P(lk["ax"], pa.cy), *P(lk["bx"], pb.cy), fill=col, width=2)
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
        # 规划路径
        path = self._nm["path"]
        if path:
            for a, b, kind, x in path:
                pa, pb = topo.plat(a), topo.plat(b)
                if pa and pb:
                    ax = (x.get("ax") if isinstance(x, dict) and "ax" in x else
                          (pa.cx0 + pa.cx1) / 2)
                    bx = (x.get("bx") if isinstance(x, dict) and "bx" in x else
                          (pb.cx0 + pb.cx1) / 2)
                    cv.create_line(*P(ax, pa.cy), *P(bx, pb.cy),
                                   fill="#f97316", width=2, arrow="last")
        # 选中/待画
        if self._nm["sel"] is not None:
            p = topo.plat(self._nm["sel"])
            if p:
                cv.create_rectangle(*P(p.cx0, p.cy), *P(p.cx1, p.cy),
                                    outline="#fff", width=2)
        if self._nm["pend"] is not None:
            a, ax = self._nm["pend"]
            p = topo.plat(a)
            if p:
                cv.create_oval(*P(ax - 3, p.cy - 3), *P(ax + 3, p.cy + 3),
                               outline="#fde047", width=2)
        # 角色（运行期）
        pos = self._nm_live_pos()
        if pos is not None:
            x, y = P(pos[0], pos[1])
            cv.create_oval(x - 5, y - 5, x + 5, y + 5, fill="#fde047", outline="#111")

        self._nm_refresh_panels()

    def _nm_live_pos(self):
        loop = getattr(getattr(self, "session", None), "loop", None)
        if loop is None:
            return None
        wc = (getattr(loop, "st", {}) or {}).get("wc")
        return (float(wc[0]), float(wc[1])) if wc else None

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
               f"绳索 {len(route.ropes)} 巡逻 {len(route.patrol)}"]
        if wc:
            w = md.to_world(wc[0], wc[1])
            hud.append(f"黄点 canvas=({wc[0]:.0f},{wc[1]:.0f})  world="
                       f"({w[0]:.0f},{w[1]:.0f})" if w else f"黄点 canvas=({wc[0]:.0f},{wc[1]:.0f})")
        if wsnap:
            hud.append(f"台沿吸附 ({wsnap[0]:.0f},{wsnap[1]:.0f})")
        hud.append(f"Kalman x={kf.x if kf.x is None else round(kf.x,1)} vx={kf.vx:+.2f} "
                   f"保持{kf.holds} 校正{kf.fixes} 重锚{kf.anchors}")
        try:
            self.nm_hud.config(text="\n".join(hud))
        except Exception:                              # noqa: BLE001
            pass

        info = []
        ok, nodes = route.closed_loop()
        info.append(f"闭环: {'是' if ok else '否'}   巡逻点 {route.patrol}")
        if self._nm["sel"] is not None:
            info.append(f"选中: p{self._nm['sel']}")
        if route.patrol:
            pl = RoutePlanner(route)
            if len(route.patrol) >= 2:
                path = pl.path(route.patrol[0], route.patrol[-1])
                self._nm["path"] = path
                info.append("规划: " + pl.describe(path))
            info.append("")
            for lk in route.links[:14]:
                info.append(f"  #{lk['id']} {lk['kind']:5s} p{lk['a']}@{lk['ax']} → "
                            f"p{lk['b']}@{lk['bx']}")
        for r in route.ropes[:8]:
            info.append(f"  R{r['rid']}  p{r['up']}↔p{r['down']}")
        try:
            self.nm_info.delete("1.0", "end")
            self.nm_info.insert("1.0", "\n".join(info))
        except Exception:                              # noqa: BLE001
            pass

    # =============================================================== 定时
    def _nm_tick(self) -> None:
        # 从别的页切回来时，把输入框对齐到"当前生效地图"（仅当当前输入不是用户刚改的草稿）
        try:
            vis = bool(self.nm_cv.winfo_ismapped())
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
        try:
            self._nm_draw()
        except Exception as e:                          # noqa: BLE001
            self._nm_log(f"绘制失败: {e!r}")
        try:
            self._nm["after"] = self.root.after(400, self._nm_tick)
        except Exception:                              # noqa: BLE001
            pass

    def _nm_selftest(self) -> None:
        md, topo, route = self._nm["md"], self._nm["topo"], self._nm["route"]
        if md is None:
            return
        ok, nodes = route.closed_loop()
        pl = RoutePlanner(route)
        reach = []
        for i in range(len(route.patrol) - 1):
            p = pl.path(route.patrol[i], route.patrol[i + 1])
            reach.append(f"p{route.patrol[i]}→p{route.patrol[i+1]}: "
                         f"{'OK' if p else '无路'}")
        self._nm_log(f"自检: 闭环={ok} 巡逻={route.patrol} " + "; ".join(reach[:6]))