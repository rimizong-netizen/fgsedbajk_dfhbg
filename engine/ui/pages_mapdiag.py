# -*- coding: utf-8 -*-
"""地图诊断（新）—— 显示**官方图**：平台 / 绳索 / 传送门 / 巡逻闭环 / 当前路径 / 黄点

替代旧的"小地图+手绘路线"诊断页（旧页已删除）。数据一律来自 `data/world/graph/<map>.graph.json`
与 `<map>.edges.json`（官方解包产物），运行期只读，不改任何判定。

画布约定：
  · 坐标空间 = 官方小地图 canvas（250×99 像素；1 canvas px ≈ 16 世界 px）
  · 等比缩放到控件内并居中
  · 颜色：平台=绿(line) 斜坡段=细绿 绳索=青 传送门=品红菱 巡逻编号=黄 闭环连线=暗黄
          当前路径=橙 黄点=亮黄实心圆 当前平台=白框 目标点=白十字
"""
from __future__ import annotations

import io
import json
import os
import tkinter as tk

from ui import theme as T

_REFRESH_MS = 300


class _SkipState(Exception):
    """内部用：状态条还没挂机时提前跳出。"""


class MapDiagPageMixin:
    # ---------------------------------------------------------------- 页面
    def _tab_mapview_cards(self, fr) -> None:
        fr.rowconfigure(0, weight=1)
        fr.columnconfigure(0, weight=1)

        wrap = tk.Frame(fr, bg=T.BG_APP)
        wrap.grid(row=0, column=0, sticky="nsew", padx=12, pady=10)

        # ---- 工具条 ----
        bar = tk.Frame(wrap, bg=T.BG_APP)
        bar.pack(fill="x")
        if not hasattr(self, "v_mv_live"):
            self.v_mv_live = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="跟随挂机(实时)", variable=self.v_mv_live,
                       bg=T.BG_APP, fg=T.TEXT, selectcolor=T.BG_CARD,
                       activebackground=T.BG_APP, activeforeground=T.TEXT,
                       highlightthickness=0).pack(side="left")
        if not hasattr(self, "v_mv_labels"):
            self.v_mv_labels = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="标注 id", variable=self.v_mv_labels,
                       bg=T.BG_APP, fg=T.TEXT, selectcolor=T.BG_CARD,
                       activebackground=T.BG_APP, activeforeground=T.TEXT,
                       highlightthickness=0).pack(side="left", padx=(12, 0))
        tk.Button(bar, text="重载图/巡逻", command=self._md2_reload,
                  bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  activebackground=T.BG_CARD).pack(side="left", padx=(12, 0))

        # ---- 规划/巡逻来源（写回 farm.yaml，重启挂机生效）----
        tk.Label(bar, text="  规划:", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_md2_path = tk.StringVar(value=self._md2_cfg_get("nav", "path_source", "graph"))
        _opt1 = tk.OptionMenu(bar, self.v_md2_path, "graph", "route",
                              command=lambda _v: self._md2_cfg_set(
                                  "nav", "path_source", self.v_md2_path.get()))
        _opt1.configure(bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                        highlightthickness=0, width=8)
        _opt1.pack(side="left")
        tk.Label(bar, text="巡逻:", bg=T.BG_APP, fg=T.TEXT_MUTED).pack(side="left")
        self.v_md2_patrol = tk.StringVar(value=self._md2_cfg_get(
            "nav", "patrol_source", "graph"))
        _opt2 = tk.OptionMenu(bar, self.v_md2_patrol, "graph", "route",
                              command=lambda _v: self._md2_cfg_set(
                                  "nav", "patrol_source", self.v_md2_patrol.get()))
        _opt2.configure(bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                        highlightthickness=0, width=8)
        _opt2.pack(side="left")
        self.lbl_mv = tk.Label(bar, text="—", bg=T.BG_APP, fg=T.TEXT_MUTED)
        self.lbl_mv.pack(side="left", padx=12)

        # ---- 画布 + 右栏（grid：画布可伸缩，右栏信息/日志各自滚动）----
        body = tk.Frame(wrap, bg=T.BG_APP)
        body.pack(fill="both", expand=True, pady=(8, 0))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2, minsize=430)

        self.mv_cv = tk.Canvas(body, highlightthickness=0, bg="#0b0e12", bd=0,
                               width=900, height=520)
        self.mv_cv.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.mv_cv.bind("<Configure>", lambda _e: self._md2_draw())

        right = tk.Frame(body, bg=T.BG_APP)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(2, weight=1, minsize=140)
        right.rowconfigure(4, weight=2, minsize=240)
        right.columnconfigure(0, weight=1)

        tk.Label(right, text="图 / 巡逻 / 路径", bg=T.BG_APP, fg=T.TEXT_MUTED,
                 anchor="w").grid(row=1, column=0, sticky="ew")

        # ---- 运行状态（单源/坐标/门禁/Kalman/规划）----
        self.lbl_md2_state = tk.Label(right, text="运行状态：未启动挂机",
                                      bg=T.BG_CARD, fg="#7fe0a8", justify="left",
                                      anchor="w", font=("Consolas", 9))
        self.lbl_md2_state.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        self.mv_txt = tk.Text(right, width=44, height=12, wrap="none",
                              font=("Consolas", 9), bg="#12161c", fg="#d8dee7",
                              relief="flat", highlightthickness=0)
        self.mv_txt.grid(row=2, column=0, sticky="nsew")
        sb1 = tk.Scrollbar(right, command=self.mv_txt.yview,
                           bg=T.BG_CARD, troughcolor=T.BG_APP, relief="flat")
        sb1.grid(row=2, column=1, sticky="ns")
        self.mv_txt.configure(yscrollcommand=sb1.set)

        logbar = tk.Frame(right, bg=T.BG_APP)
        logbar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 2))
        tk.Label(logbar, text="诊断日志（导航/规划/卡死/换路）", bg=T.BG_APP,
                 fg=T.TEXT_MUTED).pack(side="left")
        tk.Button(logbar, text="清空", bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  command=self._md2_log_clear).pack(side="right", padx=(6, 0))
        tk.Button(logbar, text="保存", bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  command=self._md2_log_save).pack(side="right")
        tk.Button(logbar, text="自检 Kalman", bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  command=self._md2_selftest_kf).pack(side="right", padx=(6, 0))
        tk.Button(logbar, text="自检 边", bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  command=self._md2_selftest_edge).pack(side="right", padx=(6, 0))
        tk.Button(logbar, text="重算巡逻", bg=T.BG_CARD, fg=T.TEXT, relief="flat",
                  command=self._md2_recalc_patrol).pack(side="right", padx=(6, 0))

        self.mv_log = tk.Text(right, width=44, height=18, wrap="none",
                              font=("Consolas", 8), bg="#0d1117", fg="#9fb3c8",
                              relief="flat", highlightthickness=0)
        self.mv_log.grid(row=4, column=0, sticky="nsew")
        sb2 = tk.Scrollbar(right, command=self.mv_log.yview,
                           bg=T.BG_CARD, troughcolor=T.BG_APP, relief="flat")
        sb2.grid(row=4, column=1, sticky="ns")
        self.mv_log.configure(yscrollcommand=sb2.set)
        right.rowconfigure(3, weight=0)

        self._md2 = {"graph": None, "edges": None, "map_id": None,
                     "patrol": None, "after": None, "err": 0, "key": None}
        try:
            self._md2_tick(force=True)
        except Exception as e:                          # noqa: BLE001
            print(f"[mapdiag] 启动失败: {e!r}")

    # ---------------------------------------------------------------- 数据
    def _md2_loop(self):
        sess = getattr(self, "session", None)
        return getattr(sess, "loop", None) if sess is not None else None

    def _md2_data_dir(self) -> str:
        try:
            from world.mapdata import resolve_data_dir
            return resolve_data_dir("data/world")
        except Exception:                               # noqa: BLE001
            return os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "data", "world")

    def _md2_map_id(self) -> str:
        loop = self._md2_loop()
        for attr in ("_world_map_id", "_map_id"):
            v = getattr(loop, attr, None) if loop is not None else None
            if v:
                return str(v)
        return "101040000"

    def _md2_push_log(self, text: str) -> None:
        try:
            from world.diaglog import push
            push(text)
        except Exception:                              # noqa: BLE001
            print(text)

    def _md2_selftest_kf(self) -> None:
        try:
            from world.kalman import _selftest
            import io as _io
            import contextlib as _ctx
            buf = _io.StringIO()
            with _ctx.redirect_stdout(buf):
                _selftest()
            self._md2_push_log("[mapdiag] Kalman 自检:\n" + buf.getvalue().rstrip())
        except Exception as e:                          # noqa: BLE001
            self._md2_push_log(f"[mapdiag] Kalman 自检失败: {e!r}")

    def _md2_selftest_edge(self) -> None:
        try:
            import json as _json
            import io as _io
            import contextlib as _ctx
            from world.edgecheck import check
            d = self._md2_data_dir()
            mid = self._md2_map_id()
            res = check(mid, d)
            lines = [f"[mapdiag] 边自检 {mid}:"]
            tot_ok = tot_bad = 0
            for k, (ok, bad, ex) in res.items():
                tot_ok += ok
                tot_bad += bad
                lines.append(f"   {k:10s} pass={ok:<4} fail={bad:<4}"
                             + ("" if not ex else "  例:" + ex[0]))
            lines.append(f"   合计 pass={tot_ok} fail={tot_bad}")
            self._md2_push_log("\n".join(lines))
        except Exception as e:                          # noqa: BLE001
            self._md2_push_log(f"[mapdiag] 边自检失败: {e!r}")

    def _md2_recalc_patrol(self) -> None:
        try:
            graph, edges = self._md2_load()
            loop = self._md2_loop()
            rm = getattr(loop, "route_map", None) if loop is not None else None
            if graph is None or edges is None or rm is None:
                self._md2_push_log("[mapdiag] 重算巡逻: 缺图/缺路线")
                return
            from world.patrol_route import build_route_patrol
            rr = build_route_patrol(graph, edges, rm)
            self._md2_push_log(f"[mapdiag] 路线级巡逻 closed={rr.get('closed')} "
                               f"代价={rr.get('total')} 顺序={rr.get('pids')}")
        except Exception as e:                          # noqa: BLE001
            self._md2_push_log(f"[mapdiag] 重算巡逻失败: {e!r}")

    def _md2_log_clear(self) -> None:
        try:
            from world.diaglog import clear
            clear()
        except Exception:                              # noqa: BLE001
            pass
        try:
            self.mv_log.delete("1.0", "end")
        except Exception:                              # noqa: BLE001
            pass

    def _md2_log_save(self) -> None:
        try:
            from world.diaglog import save
            import time as _t
            d = os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "logs")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, f"mapdiag_{_t.strftime('%Y%m%d_%H%M%S')}.log")
            ok = save(p)
            self.lbl_mv.config(text=("日志已保存 " + p) if ok else "日志保存失败")
        except Exception as e:                          # noqa: BLE001
            self.lbl_mv.config(text=f"日志保存异常 {e!r}")

    def _md2_cfg_path(self) -> str:
        return os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "config", "farm.yaml")

    def _md2_cfg_get(self, sect: str, key: str, default: str) -> str:
        try:
            import yaml as _y
            d = _y.safe_load(open(self._md2_cfg_path(), encoding="utf-8")) or {}
            return str(((d.get(sect) or {}).get(key)) or default)
        except Exception:                              # noqa: BLE001
            return default

    def _md2_cfg_set(self, sect: str, key: str, value: str) -> None:
        """写回 farm.yaml（保留注释的简单实现：按行替换）"""
        try:
            path = self._md2_cfg_path()
            lines = io.open(path, encoding="utf-8").read().splitlines()
            in_sect = False
            hit = False
            for k, ln in enumerate(lines):
                st = ln.strip()
                if not st or st.startswith("#"):
                    continue
                if not ln.startswith(" ") and st.endswith(":"):
                    in_sect = (st[:-1] == sect)
                    continue
                if in_sect and st.startswith(key + ":"):
                    indent = ln[:len(ln) - len(ln.lstrip())]
                    lines[k] = f"{indent}{key}: {value}"
                    hit = True
                    break
            if not hit:
                lines.append("")
                lines.append(f"{sect}:")
                lines.append(f"  {key}: {value}")
            io.open(path, "w", encoding="utf-8", newline="\n").write(
                "\n".join(lines) + "\n")
            try:
                self._md2_push_log(f"[mapdiag] 配置已写回: {sect}.{key} = {value} "
                                   f"(重启挂机后生效)")
            except Exception:                          # noqa: BLE001
                pass
            self.lbl_mv.config(text=f"{sect}.{key} = {value}（重启挂机生效）")
        except Exception as e:                          # noqa: BLE001
            print(f"[mapdiag] 写配置失败: {e!r}")

    def _md2_log_refresh(self) -> None:
        try:
            from world.diaglog import tail, install_tee
            install_tee()
            txt = tail(300)
        except Exception:                              # noqa: BLE001
            return
        try:
            w = self.mv_log
            at_bottom = w.yview()[1] >= 0.999
            cur = w.get("1.0", "end").strip()
            if cur != txt:
                w.delete("1.0", "end")
                w.insert("1.0", txt)
                if at_bottom:
                    w.see("end")
        except Exception:                              # noqa: BLE001
            pass

    def _md2_reload(self) -> None:
        self._md2["graph"] = None
        self._md2["edges"] = None
        self._md2["patrol"] = None
        self._md2_tick(force=True)

    def _md2_load(self):
        st = self._md2
        mid = self._md2_map_id()
        if st["graph"] is not None and st["map_id"] == mid:
            return st["graph"], st["edges"]
        d = self._md2_data_dir()
        gpath = os.path.join(d, "graph", f"{mid}.graph.json")
        epath = os.path.join(d, "graph", f"{mid}.edges.json")
        graph = edges = None
        try:
            if os.path.exists(gpath):
                with open(gpath, encoding="utf-8") as f:
                    graph = json.load(f)
            if os.path.exists(epath):
                with open(epath, encoding="utf-8") as f:
                    edges = json.load(f)
        except Exception as e:                          # noqa: BLE001
            print(f"[mapdiag] 读图失败: {e!r}")
        if graph is not None:
            try:
                from world.navcore import prepare_canvas
                prepare_canvas(graph, 250.0, 99.0)
            except Exception:                          # noqa: BLE001
                pass
        st.update(graph=graph, edges=edges, map_id=mid, patrol=None)
        return graph, edges

    def _md2_patrol(self, graph, edges):
        st = self._md2
        if st.get("patrol") is not None:
            return st["patrol"]
        if graph is None or edges is None:
            return None
        try:
            from world.patrol import build_patrol
            pr = build_patrol(graph, edges, count=8)
            st["patrol"] = pr
            return pr
        except Exception as e:                          # noqa: BLE001
            print(f"[mapdiag] 巡逻生成失败: {e!r}")
            return None

    # ---------------------------------------------------------------- 定时
    def _mv_cancel(self) -> None:
        """兼容旧名：关闭窗口时 app 会调它取消本页定时器。"""
        self._md2_cancel()

    def _md2_cancel(self) -> None:
        st = getattr(self, "_md2", None)
        if not isinstance(st, dict):
            return
        a = st.get("after")
        if a:
            try:
                self.root.after_cancel(a)
            except Exception:                          # noqa: BLE001
                pass
            self._md2["after"] = None

    def _md2_tick(self, force=False) -> None:
        self._md2_cancel()
        try:
            live = True
            v = getattr(self, "v_mv_live", None)
            if v is not None:
                live = bool(v.get())
            if force or (live and self._md2_visible()):
                self._md2_draw()
        except Exception as e:                          # noqa: BLE001
            self._md2["err"] += 1
            if self._md2["err"] <= 5:
                print(f"[mapdiag] 绘制失败: {e!r}")
        try:
            self._md2["after"] = self.root.after(_REFRESH_MS, self._md2_tick)
        except Exception:                              # noqa: BLE001
            pass

    def _md2_visible(self) -> bool:
        try:
            return bool(self.mv_cv.winfo_viewable())
        except Exception:                              # noqa: BLE001
            return True

    # ---------------------------------------------------------------- 绘制
    def _md2_draw(self) -> None:
        cv = self.mv_cv
        cv.delete("all")
        graph, edges = self._md2_load()
        W = max(200, cv.winfo_width())
        H = max(120, cv.winfo_height())
        if graph is None:
            cv.create_text(W // 2, H // 2, fill="#8aa", font=("Consolas", 11),
                           text=f"未找到官方图（{self._md2_map_id()}）\n"
                                f"期望目录：{self._md2_data_dir()}\\graph")
            return

        # 等比缩放 + 居中（canvas 空间 250×99）
        sx = (W - 24) / 250.0
        sy = (H - 24) / 99.0
        s = min(sx, sy)
        ox = (W - 250.0 * s) / 2.0
        oy = (H - 99.0 * s) / 2.0

        def P(x, y):
            return (ox + float(x) * s, oy + float(y) * s)

        # 背景边框
        a = P(0, 0), P(250, 99)
        cv.create_rectangle(a[0][0], a[0][1], a[1][0], a[1][1],
                            outline="#243040", width=1)

        labs = bool(self.v_mv_labels.get()) if hasattr(self, "v_mv_labels") else True

        # ---- 平台（craw_lines = canvas 坐标下的真实线段；斜坡/台阶都能看出）----
        plats = graph.get("platforms") or []
        for p in plats:
            lines = p.get("craw_lines") or []
            if lines:
                for ln in lines:
                    cv.create_line(*P(ln[0], ln[1]), *P(ln[2], ln[3]),
                                   fill="#3ddc84", width=2)
            else:
                x1, y1 = P(p["cx_min"], p["cy"])
                x2, y2 = P(p["cx_max"], p["cy"])
                cv.create_line(x1, y1, x2, y2, fill="#3ddc84", width=2)
            if labs:
                mx, my = P((p["cx_min"] + p["cx_max"]) / 2.0, p["cy"])
                cv.create_text(mx, my - 7, text=str(p["id"]), fill="#7fe0a8",
                               font=("Consolas", 8))

        # ---- 梯绳（cx/cy1/cy2 = canvas 坐标，prepare_canvas 会补齐）----
        for ld in graph.get("ladders") or []:
            if ld.get("cx") is None:
                continue
            try:
                c1 = P(ld["cx"], ld["cy1"])
                c2 = P(ld["cx"], ld["cy2"])
            except Exception:                          # noqa: BLE001
                continue
            cv.create_line(c1[0], c1[1], c2[0], c2[1], fill="#22d3ee", width=2)
            if labs:
                cv.create_text(c1[0] + 6, (c1[1] + c2[1]) / 2, anchor="w",
                               text=f"R{ld['id']}", fill="#22d3ee",
                               font=("Consolas", 8))

        # ---- 传送门 ----
        for pt in graph.get("portals") or []:
            if pt.get("cx") is None:
                continue
            try:
                x, y = P(pt["cx"], pt["cy"])
            except Exception:                          # noqa: BLE001
                continue
            r = 4
            cv.create_polygon(x, y - r, x + r, y, x, y + r, x - r, y,
                              fill="#f472b6", outline="")

        # ---- 巡逻闭环 ----
        pr = self._md2_patrol(graph, edges)
        if pr and pr.get("pids"):
            centers = []
            by_id = {int(p["id"]): p for p in plats}
            for pid in pr["pids"]:
                p = by_id.get(int(pid))
                if not p:
                    continue
                centers.append(P((p["cx_min"] + p["cx_max"]) / 2.0, p["cy"]))
            for k in range(len(centers) - 1):
                cv.create_line(*centers[k], *centers[k + 1], fill="#6b5a1e",
                               width=2, dash=(4, 3))
            if len(centers) > 2:
                cv.create_line(*centers[-1], *centers[0], fill="#6b5a1e",
                               width=2, dash=(2, 4))
            for k, (x, y) in enumerate(centers, start=1):
                cv.create_oval(x - 7, y - 7, x + 7, y + 7, outline="#facc15")
                cv.create_text(x, y, text=str(k), fill="#facc15",
                               font=("Consolas", 8, "bold"))

        # ---- 运行期状态 ----
        loop = self._md2_loop()
        dot = getattr(loop, "_dot_route", None) if loop is not None else None
        plat = getattr(loop, "_dot_plat", None) if loop is not None else None
        nav = getattr(loop, "nav", None) if loop is not None else None
        asc = getattr(loop, "_dot_asc", None) if loop is not None else None
        st = getattr(loop, "st", {}) if loop is not None else {}

        # 当前路径（把 nav.steps 串成折线）
        path_pts = []
        steps = getattr(nav, "steps", None) or []
        cur_plat = getattr(plat, "id", None)
        if dot is not None:
            path_pts.append(P(dot[0], dot[1]))
        walk_x = float(dot[0]) if dot is not None else 0.0
        for s_ in steps:
            op = s_.get("op")
            tx = s_.get("to_x")
            if tx is None:
                continue
            px_plat = s_.get("platform")
            y = None
            for p in plats:
                if int(p["id"]) == int(px_plat or -1):
                    y = p["cy"]
                    break
            if y is None and cur_plat is not None:
                for p in plats:
                    if int(p["id"]) == int(cur_plat):
                        y = p["cy"]
                        break
            if y is None:
                continue
            path_pts.append(P(float(walk_x), float(y)))
            path_pts.append(P(float(tx), float(y)))
            walk_x = float(tx)
            if op in ("jump", "drop", "link", "ladder"):
                to = s_.get("to")
                ty = None
                for p in plats:
                    if int(p["id"]) == int(to or -1):
                        ty = p["cy"]
                        break
                if ty is not None:
                    path_pts.append(P(float(tx), float(ty)))
        for k in range(0, len(path_pts) - 1, 2):
            cv.create_line(*path_pts[k], *path_pts[k + 1], fill="#f97316", width=2)
        if len(path_pts) >= 2:
            cv.create_line(*path_pts[-2], *path_pts[-1], fill="#f97316", width=2)

        # 黄点
        if dot is not None:
            x, y = P(dot[0], dot[1])
            cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#fde047",
                           outline="#111")
        # 当前平台高亮
        if cur_plat is not None:
            for p in plats:
                if int(p["id"]) == int(cur_plat):
                    x1, y1 = P(p["cx_min"], p["cy"])
                    x2, y2 = P(p["cx_max"], p["cy"])
                    cv.create_rectangle(x1 - 2, y1 - 6, x2 + 2, y1 + 6,
                                        outline="#ffffff", width=1)
                    cv.create_text((x1 + x2) / 2, y1 + 12, text="当前", fill="#fff",
                                   font=("Consolas", 8))

        # 当前步目标（白十字）
        if steps and getattr(nav, "si", 0) < len(steps):
            s_ = steps[nav.si]
            tx = s_.get("to_x")
            if tx is not None and cur_plat is not None:
                for p in plats:
                    if int(p["id"]) == int(cur_plat):
                        x, y = P(float(tx), p["cy"])
                        cv.create_line(x - 6, y, x + 6, y, fill="#fff", width=2)
                        cv.create_line(x, y - 6, x, y + 6, fill="#fff", width=2)
                        break

        # ---- 右侧信息 ----
        lines = []
        lines.append(f"地图 {self._md2_map_id()}   canvas 250x99")
        lines.append(f"平台 {len(plats)}   绳索 {len(graph.get('ladders') or [])}"
                     f"   传送门 {len(graph.get('portals') or [])}")
        if edges:
            c = edges.get("counts") or {}
            lines.append(f"动作边 {c.get('total')}：下跳 {c.get('down_jump')} "
                         f"跳跃 {c.get('jump')} 爬梯 {c.get('climb')} "
                         f"下落 {c.get('walk_drop')}")
        try:
            rm = getattr(loop, "route_map", None) if loop is not None else None
            if rm is not None and edges is not None:
                from world.patrol_route import build_route_patrol
                rr = build_route_patrol(graph, edges, rm)
                lines.append(f"巡逻(路线级) closed={rr.get('closed')} "
                             f"代价={rr.get('total')} 顺序={rr.get('pids')}")
        except Exception as _e:                        # noqa: BLE001
            lines.append(f"巡逻(路线级) 计算失败 {_e!r}")
        if pr:
            lines.append(f"巡逻闭环 {pr.get('closed')}  代价 {pr.get('total')}")
            lines.append("  目标序列 " + ",".join(str(x) for x in pr.get("pids") or []))
            for (fr_p, to_p, cost, n) in (pr.get("legs") or [])[:12]:
                lines.append(f"    p{fr_p}->p{to_p}  {cost:.2f}  {n}步")
        lines.append("")
        if nav is not None:
            lines.append(f"nav 状态 {getattr(nav, 'state', '?')}/{getattr(nav, 'phase', '-')}"
                         f"   步 {getattr(nav, 'si', 0)}/{len(steps)}")
        lines.append(f"黄点 {dot}   平台 {cur_plat}")
        if asc is not None:
            lines.append(f"底图对齐 asc={asc:.2f}")
        if st:
            lines.append(f"世界坐标 wx={st.get('wx')} wy={st.get('wy')}")
            lines.append(f"台沿吸附 {st.get('wsnap')}")
        if steps:
            lines.append("")
            lines.append("当前计划：")
            for k, s_ in enumerate(steps[:12], start=1):
                op = s_.get("op")
                pl = s_.get("platform")
                tx = s_.get("to_x")
                to = s_.get("to")
                extra = f" ->p{to}" if to is not None else ""
                lines.append(f"  {k:>2}. {op:<6} p{pl}{extra}  x={tx}")
        self.mv_txt.delete("1.0", "end")
        self.mv_txt.insert("1.0", "\n".join(lines))

        # ---- 运行状态（单源/坐标/门禁/Kalman/规划/巡逻）----
        try:
            _loop = loop
            _kf = getattr(_loop, "_kf", None) if _loop is not None else None
            _single = bool(getattr(_loop, "_single_src", False)) if _loop else False
            _pl = getattr(_loop, "_graph_planner", None) if _loop is not None else None
            _pl_src = "官方图 A*" if _pl is not None else "旧路线规划"
            _gate = "台沿命中" if (_loop is not None and getattr(_loop, "_world_gate_ok", None)) else "-"
            _kf_txt = "-"
            if _kf is not None:
                _kf_txt = (f"x={_kf.x if _kf.x is not None else '?'} "
                           f"vx={_kf.vx:+.2f} 保持{_kf.holds}/校正{_kf.updated}/重锚{_kf.anchors}")
            if _loop is None:
                self.lbl_md2_state.config(
                    text="运行状态：未启动挂机（启动后这里显示 单源/坐标/门禁/Kalman/规划）")
                raise _SkipState()
            _txt = (f"运行状态：{'单源模式' if _single else '旧模式(底图对齐)'}   "
                    f"坐标={'官方canvas' if _single else 'asc对齐'}   "
                    f"平台归属={'官方台沿' if _single else 'snap_point'}\n"
                    f"  规划={_pl_src}   门禁={_gate}   asc={asc}\n"
                    f"  Kalman {_kf_txt}")
            self.lbl_md2_state.config(text=_txt)
        except _SkipState:
            pass
        except Exception:                              # noqa: BLE001
            pass

        try:
            self._md2_log_refresh()
        except Exception:                              # noqa: BLE001
            pass

        self.lbl_mv.config(
            text=f"{self._md2_map_id()}  平台{len(plats)}  "
                 f"守卫: 巡逻={bool(pr)}  路径={len(steps)}步")