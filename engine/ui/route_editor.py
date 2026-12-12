# -*- coding: utf-8 -*-
"""UI Mixin: route (从 ui/app.py 拆出)"""
from ui.common import (APP_TITLE, RT_EDGE_TOOLS, RT_HINTS, RT_KIND_CN, RouteError, RouteMap, _seg_dist, base64, cv2, filedialog, find_route, imread_u, imwrite_u, json, messagebox, np, os, re, route_text, simpledialog, tk)



class RouteEditorMixin:
    def _rt_ensure(self):
        if self.rt_map is None:
            name = str(self.v_rt_name.get()).strip() or "untitled"
            self.rt_map = RouteMap(name, snap=self._rt_int(self.v_rt_snap.get(), 10),
                                   walk_tol=self._rt_int(self.v_rt_tol.get(), 14))
            self.v_rt_name.set(name)     # 回显 (库选图显示与内存一致)
        return self.rt_map

    @staticmethod
    def _rt_int(s, default):
        try:
            return max(0, int(float(str(s))))
        except (TypeError, ValueError):
            return default

    def _rt_apply_opts(self):
        if self.rt_map is None:
            return
        self.rt_map.snap = max(2, min(50, self._rt_int(self.v_rt_snap.get(), 10)))
        self.rt_map.walk_tol = max(0, min(100, self._rt_int(self.v_rt_tol.get(), 14)))
        self.v_rt_stat.set(f"吸附={self.rt_map.snap}px  连接容差={self.rt_map.walk_tol}px")

    def _rt_content_size(self):
        # 路线坐标空间（官方图导入后 = 250x99）优先；底图尺寸只在"和坐标空间一致"时采用
        cs = None
        try:
            cs = getattr(self.rt_map, "coord_size", None) if self.rt_map is not None else None
        except Exception:                              # noqa: BLE001
            cs = None
        if self.rt_base is not None:
            h, w = self.rt_base.shape[:2]
            if not cs:
                return w, h
            if abs(int(w) - int(cs[0])) <= 2 and abs(int(h) - int(cs[1])) <= 2:
                return w, h
            # 底图与坐标空间不一致（如导入了官方图）-> 以坐标空间为准
            return int(cs[0]), int(cs[1])
        if cs:
            return int(cs[0]), int(cs[1])
        return 640, 400                      # 空白网格模式

    def _rt_c2l(self, ev):
        """canvas 坐标 -> 底图逻辑坐标 (裁到内容范围内)"""
        x = self.rt_cv.canvasx(ev.x) / self.rt_scale
        y = self.rt_cv.canvasy(ev.y) / self.rt_scale
        if self.rt_map is not None:
            return self.rt_map.to_route(x, y)   # 底图像素 -> 路线坐标
        w, h = self._rt_content_size()
        return min(max(x, 0.0), float(w)), min(max(y, 0.0), float(h))

    def _rt_zoom_fit(self):
        w, h = self._rt_content_size()
        cw = self.rt_cv.winfo_width() - 12
        ch = self.rt_cv.winfo_height() - 12
        if cw < 60 or ch < 60:            # 页签未渲染 (Notebook 非当前页不可见)
            return                        # -> 首次切到本页时由 _rt_tab_changed 补适配
        self.rt_scale = max(0.2, min(16.0, min(cw / w, ch / h)))
        self._rt_fitted = True
        self._rt_redraw()

    def _rt_tab_changed(self, _ev):
        """切到路线页时按真实画布尺寸做缩放适配 (初始 after 可能落在未渲染窗口期)"""
        if not hasattr(self, "rt_cv") or self._rt_fitted:
            return
        try:
            if "路线" not in self.nb.tab(self.nb.select(), "text"):
                return
        except tk.TclError:
            return
        self.rt_cv.update_idletasks()       # 等本页布局落定再量尺寸
        self._rt_zoom_fit()
        if not self._rt_fitted:             # 兜底重试 (fitted 即返回, 不会死循环)
            self.root.after(100, self._rt_tab_changed, None)

    def _rt_zoom(self, factor):
        self.rt_scale = max(0.2, min(16.0, self.rt_scale * factor))
        self._rt_redraw()

    # ---------- 路线编辑器: 撤销/计数 ----------
    def _rt_push(self):
        """变更前快照 (上限 50 步)"""
        if self.rt_map is None:
            return
        self._rt_undo.append(self.rt_map.to_dict())
        del self._rt_undo[:-50]

    def _rt_undo_fn(self):
        if not self._rt_undo:
            self.v_rt_stat.set("没有可撤销的操作")
            return
        self.rt_map = RouteMap.from_dict(self._rt_undo.pop())
        self._rt_sel = self._rt_pend = self._rt_path = None
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set("已撤销上一步")

    def _rt_counts(self):
        if self.rt_map is None:
            self.v_rt_counts.set("平台0  绳梯0  站桩0  连接0  起跳0  下跳0  传送门0  瞬移0")
            return
        self.v_rt_counts.set("  ".join(
            f"{k}{v}" for k, v in self.rt_map.counts().items()))

    # ---------- 路线编辑器: 渲染 ----------
    def _rt_photo(self):
        """缩放后的画布底图 (带缓存); 无底图时生成网格占位"""
        w, h = self._rt_content_size()
        sw = max(1, int(round(w * self.rt_scale)))
        sh = max(1, int(round(h * self.rt_scale)))
        key = (id(self.rt_base), sw, sh)
        if self._rt_photo_key == key and self.rt_photo is not None:
            return self.rt_photo
        if self.rt_base is not None:
            img = cv2.resize(self.rt_base, (sw, sh), interpolation=cv2.INTER_NEAREST)
        else:
            img = np.full((sh, sw, 3), 20, np.uint8)
            step = max(8, int(20 * self.rt_scale))
            big = max(step, int(100 * self.rt_scale))
            for x in range(step, sw, step):
                img[:, x] = (30, 30, 30)
            for y in range(step, sh, step):
                img[y, :] = (30, 30, 30)
            for x in range(big, sw, big):
                img[:, x] = (48, 48, 48)
            for y in range(big, sh, big):
                img[y, :] = (48, 48, 48)
        ok, buf = cv2.imencode(".ppm", img)
        self.rt_photo = tk.PhotoImage(master=self.rt_cv, data=buf.tobytes(), format="PPM")
        self._rt_photo_key = key
        return self.rt_photo

    def _rt_shadow(self, rm):
        """路线坐标 -> 底图像素 的影子图元 (仅用于绘制, id/kind 保留)"""
        import copy
        from route.model import Platform, Ladder, Link, Station
        tb = rm.to_base
        sh = copy.copy(rm)
        sh.platforms = []
        for p in rm.platforms:
            x0, y0 = tb(p.x0, p.y)
            x1, _ = tb(p.x1, p.y)
            sh.platforms.append(Platform(p.id, x0, x1, y0))
        sh.ladders = []
        for ld in rm.ladders:
            lx, y0 = tb(ld.x, ld.y0)
            _, y1 = tb(ld.x, ld.y1)
            sh.ladders.append(Ladder(ld.id, lx, y0, y1, ld.up, ld.down))
        sh.links = []
        for lk in rm.links:
            pa, pb = rm.platform(lk.from_p), rm.platform(lk.to_p)
            if pa is None or pb is None:
                continue
            fx, _ = tb(lk.from_x, pa.y)
            tx, _ = tb(lk.to_x, pb.y)
            sh.links.append(Link(lk.id, lk.kind, lk.from_p, fx,
                                 lk.to_p, tx))
        sh.stations = []
        for st in rm.stations:
            stx, sty = tb(st.x, st.y)
            sh.stations.append(Station(st.id, st.platform, stx, sty))
        return sh

    def _rt_redraw(self):
        cv = self.rt_cv
        cv.delete("all")
        w, h = self._rt_content_size()
        s = self.rt_scale
        cv.configure(scrollregion=(0, 0, int(w * s), int(h * s)))
        cv.create_image(0, 0, anchor="nw", image=self._rt_photo())
        _rp = self._rt_route_photo()
        if _rp is not None:
            self._rt_route_photo_ref = _rp
            cv.create_image(0, 0, anchor="nw", image=_rp)
        rm = (self._rt_shadow(self.rt_map)
              if self.rt_map is not None else None)
        if rm is not None:
            hot_p = (self._rt_path or {}).get("platforms", set())
            hot_e = (self._rt_path or {}).get("edges", set())
            for p in rm.platforms:
                sel = self._rt_sel == ("platform", p.id)
                col = "#ffd400" if sel else ("#ff8c00" if p.id in hot_p else "#2fe05a")
                y = p.y * s
                cv.create_line(p.x0 * s, y, p.x1 * s, y, fill=col,
                               width=4 if sel else 3)
                cv.create_text((p.x0 + p.x1) / 2 * s, y - 9, text=f"p{p.id}",
                               fill="#cfcfcf", font=("Consolas", 8))
                if sel:
                    for hx in (p.x0, p.x1):
                        cv.create_rectangle(hx * s - 3, y - 3, hx * s + 3, y + 3,
                                            fill="#ffd400")
            for ld in rm.ladders:
                sel = self._rt_sel == ("ladder", ld.id)
                hot = ("ladder", ld.id) in hot_e
                col = "#ffd400" if sel else ("#ffffff" if hot else "#00c8ff")
                cv.create_line(ld.x * s, ld.y0 * s, ld.x * s, ld.y1 * s, fill=col,
                               width=4 if (sel or hot) else 2)
                for hy in (ld.y0, ld.y1):
                    cv.create_rectangle(ld.x * s - 3, hy * s - 3,
                                        ld.x * s + 3, hy * s + 3, outline=col)
            lcol = {"walk": "#9b8cff", "jump": "#ff9f1a", "drop": "#ff5fd0"}
            ldash = {"walk": (), "jump": (6, 4), "drop": (2, 3)}
            for lk in rm.links:
                pa, pb = rm.platform(lk.from_p), rm.platform(lk.to_p)
                if pa is None or pb is None:
                    continue
                sel = self._rt_sel == ("link", lk.id)
                hot = ("link", lk.id) in hot_e
                col = "#ffd400" if sel else ("#ffffff" if hot else lcol[lk.kind])
                cv.create_line(lk.from_x * s, pa.y * s, lk.to_x * s, pb.y * s,
                               fill=col, width=4 if (sel or hot) else 2,
                               dash=ldash[lk.kind], arrow=tk.LAST)
            for st in rm.stations:
                sel = self._rt_sel == ("station", st.id)
                col = "#ffd400" if sel else "#ffffff"
                x, y = st.x * s, st.y * s
                cv.create_oval(x - 4, y - 4, x + 4, y + 4, outline=col, width=2)
                cv.create_line(x - 7, y, x + 7, y, fill=col)
            for pid, mark, col in ((self._rt_startp, "▲起", "#7bd88f"),
                                   (self._rt_goalp, "★终", "#ff6b6b")):
                if pid is None:
                    continue
                p = rm.platform(pid)
                if p is not None:
                    cv.create_text((p.x0 + p.x1) / 2 * s, p.y * s + 12, text=mark,
                                   fill=col, font=("Microsoft YaHei UI", 8, "bold"))
        if self._rt_anchor is not None and self._rt_cursor is not None:
            (ax, ay), (cx, cy) = self._rt_anchor, self._rt_cursor
            if self.rt_map is not None:
                ax, ay = self.rt_map.to_base(ax, ay)
                cx, cy = self.rt_map.to_base(cx, cy)
            cv.create_line(ax * s, ay * s, cx * s, cy * s, fill="#00e5ff",
                           width=2, dash=(4, 3))
        if self._rt_pend is not None:
            p0x, p0y = self._rt_pend
            if self.rt_map is not None:
                p0x, p0y = self.rt_map.to_base(p0x, p0y)
            px, py = p0x * s, p0y * s
            cv.create_oval(px - 4, py - 4, px + 4, py + 4, outline="#00e5ff", width=2)
            if self._rt_cursor is not None:
                cv.create_line(px, py, self._rt_cursor[0] * s, self._rt_cursor[1] * s,
                               fill="#00e5ff", width=2, dash=(4, 3))
        self.v_rt_zoom.set(f"{self.rt_scale:.2f}x  {w}x{h}")

    def _rt_hit(self, lx, ly):
        """逻辑坐标 -> 元素命中 (小元素优先: 站桩>绳梯>连接>平台)"""
        rm = self.rt_map
        if rm is None:
            return None
        tol = max(3.0, 6.0 / self.rt_scale)
        for st in rm.stations:
            if abs(lx - st.x) <= tol and abs(ly - st.y) <= tol:
                return ("station", st.id)
        for ld in rm.ladders:
            if abs(lx - ld.x) <= tol and ld.y0 - tol <= ly <= ld.y1 + tol:
                return ("ladder", ld.id)
        for lk in rm.links:
            pa, pb = rm.platform(lk.from_p), rm.platform(lk.to_p)
            if pa is None or pb is None:
                continue
            if _seg_dist(lx, ly, lk.from_x, pa.y, lk.to_x, pb.y) <= tol:
                return ("link", lk.id)
        for p in rm.platforms:
            if p.x0 - tol <= lx <= p.x1 + tol and abs(ly - p.y) <= tol:
                return ("platform", p.id)
        return None

    # ---------- 路线编辑器: 交互 ----------

    # ---------- 路线编辑器: 从官方图导入平台/绳索（不必手绘） ----------
    def _rt_official_map_id(self) -> str:
        try:
            mid = str(getattr(self, "_world_map_id", "") or "")
            if mid:
                return mid
            c = getattr(self, "cfg", {}) or {}
            mid = str(((c.get("world") or {}).get("map_id") or "")).strip()
            if mid:
                return mid
        except Exception:                              # noqa: BLE001
            pass
        return "101040000"

    def _rt_import_official(self) -> None:
        """把官方图的平台与绳索导入当前路线（清空旧平台/绳梯/连接，保留站在平台上的站点映射）"""
        self._rt_ensure()
        import json as _json
        from tkinter import messagebox
        mid = self._rt_official_map_id()
        try:
            from world.mapdata import resolve_data_dir
            root = resolve_data_dir("data/world")
        except Exception:                              # noqa: BLE001
            root = os.path.join(ROOT, "data", "world")
        gpath = os.path.join(root, "graph", f"{mid}.graph.json")
        if not os.path.exists(gpath):
            self._rt_err(f"找不到官方图: {gpath}")
            return
        with open(gpath, encoding="utf-8") as f:
            graph = _json.load(f)
        try:
            from world.navcore import prepare_canvas
            prepare_canvas(graph, 250.0, 99.0)
        except Exception:                              # noqa: BLE001
            pass
        rm = self.rt_map
        if rm.platforms and not messagebox.askyesno(
                "从官方图导入", f"将清空当前 {len(rm.platforms)} 个平台与全部连接/绳梯，"
                              f"用官方图（{mid}）的平台与绳索替换。\n继续?"):
            return
        self._rt_push()
        # 官方图坐标空间就是 canvas 250x99；路线也统一到这里（平台/绳索按 1:1 落位）
        try:
            rm.coord_size = [250, 99]
            rm.minimap_rect = [6, 72, 250, 99]
        except Exception:                              # noqa: BLE001
            pass
        cs = [250, 99]
        kx = float(cs[0]) / 250.0
        ky = float(cs[1]) / 99.0

        rm.platforms.clear()
        rm.ladders.clear()
        for attr in ("links", "stations"):
            if hasattr(rm, attr):
                getattr(rm, attr).clear()
        for attr in ("jump_links", "drop_links", "portal_links", "teleport_links"):
            if hasattr(rm, attr) and isinstance(getattr(rm, attr), list):
                getattr(rm, attr).clear()

        gid2pid = {}
        for gp in graph.get("platforms") or []:
            try:
                x0 = int(round(float(gp["cx_min"]) * kx))
                x1 = int(round(float(gp["cx_max"]) * kx))
                y = int(round(float(gp["cy"]) * ky))
            except Exception:                          # noqa: BLE001
                continue
            if x1 - x0 < 3:
                x1 = x0 + 3
            try:
                p = rm.add_platform(x0, x1, y)
            except Exception:                          # noqa: BLE001
                continue
            gid2pid[int(gp["id"])] = int(p.id)

        from route.model import Ladder
        n_lad = 0
        for ld in graph.get("ladders") or []:
            try:
                lx = int(round(float(ld["cx"]) * kx))
                y0 = int(round(float(ld["cy1"]) * ky))
                y1 = int(round(float(ld["cy2"]) * ky))
            except Exception:                          # noqa: BLE001
                continue
            up = gid2pid.get(int(ld.get("top_platform_id") or -1))
            dn = gid2pid.get(int(ld.get("bottom_platform_id") or -1))
            if up is None or dn is None or up == dn:
                continue
            rm.ladders.append(Ladder(len(rm.ladders), lx, min(y0, y1), max(y0, y1), up, dn))
            n_lad += 1

        for _fn in ("_rt_zoom_fit", "_rt_counts", "_rt_redraw"):
            try:
                getattr(self, _fn)()
            except Exception:                          # noqa: BLE001
                pass
        try:
            self.v_rt_stat.set(f"官方图导入: 平台 {len(rm.platforms)} 个, 绳索 {n_lad} 条 "
                               f"(连接/起跳/下跳请继续手动画)")
        except Exception:                              # noqa: BLE001
            pass
        self._append(f"[route] 从官方图导入 {mid}: 平台 {len(rm.platforms)} / 绳索 {n_lad}\n",
                     "head")
        try:
            self._rt_dirty()
        except Exception:                              # noqa: BLE001
            pass

    def _rt_tool_changed(self):
        self._rt_pend = None
        self._rt_anchor = None
        self._rt_cursor = None
        self.v_rt_hint.set(RT_HINTS.get(self.v_rt_tool.get(), ""))
        if self.rt_cv.winfo_exists():
            self._rt_redraw()

    def _rt_press(self, ev):
        self._rt_ensure()
        try:
            self.rt_cv.focus_set()       # 方向键微调要画布有焦点
        except Exception:  # noqa: BLE001
            pass
        tool = self.v_rt_tool.get()
        lx, ly = self._rt_c2l(ev)
        if tool == "选择":
            self._rt_sel = self._rt_hit(lx, ly)
            self.v_rt_stat.set(
                f"选中 {RT_KIND_CN[self._rt_sel[0]]} #{self._rt_sel[1]}"
                if self._rt_sel else "未选中")
            self._rt_redraw()
        elif tool == "平台":
            self._rt_anchor = (lx, ly)
            self._rt_cursor = (lx, ly)
        elif tool in RT_EDGE_TOOLS:
            if self._rt_pend is None:
                self._rt_pend = (lx, ly)
                self._rt_cursor = (lx, ly)
                self.v_rt_hint.set(
                    f"第1点 ({lx:.0f},{ly:.0f}) — 再点第2点完成 (右键取消)")
                self._rt_redraw()
            else:
                self._rt_commit_edge(lx, ly)
        elif tool == "站桩":
            self._rt_commit_station(lx, ly)
        elif tool == "路线笔":
            self._pen_last = self._rt_c2base(ev)
            self._rt_pen_dab(self._pen_last)
            self._rt_redraw()

    def _rt_motion(self, ev):
        if (self.v_rt_tool.get() == "路线笔"
                and getattr(self, "_pen_last", None) is not None):
            p = self._rt_c2base(ev)
            self._rt_pen_line(self._pen_last, p)
            self._pen_last = p
            self._rt_redraw()
            return
        if self._rt_anchor is None and self._rt_pend is None:
            return
        self._rt_cursor = self._rt_c2l(ev)
        self._rt_redraw()

    def _rt_release(self, ev):
        self._pen_last = None
        if self._rt_anchor is None:
            return
        ax, ay = self._rt_anchor
        self._rt_anchor = None
        self._rt_cursor = None
        lx, ly = self._rt_c2l(ev)
        self._rt_do_platform(ax, ay, lx, ly)

    def _rt_press3(self, _ev):
        if self._rt_pend is not None or self._rt_anchor is not None:
            self._rt_pend = None
            self._rt_anchor = None
            self._rt_cursor = None
            self.v_rt_hint.set(RT_HINTS.get(self.v_rt_tool.get(), ""))
            self._rt_redraw()
        elif self._rt_sel is not None:
            self._rt_sel = None
            self._rt_redraw()

    def _rt_err(self, msg):
        self.v_rt_stat.set(msg)
        self._append(f"[route] {msg}\n", "err")
        self._rt_redraw()

    def _rt_do_platform(self, ax, ay, bx, by):
        self._rt_ensure()
        self._rt_push()
        try:
            p = self.rt_map.add_platform(ax, bx, (ay + by) / 2)
        except RouteError as e:
            self._rt_undo.pop()
            self._rt_err(str(e))
            return
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(f"平台 #{p.id}  y={p.y}  x=[{p.x0},{p.x1}]")

    def _rt_commit_edge(self, lx, ly):
        tool = self.v_rt_tool.get()
        kind = RT_EDGE_TOOLS[tool]
        a = self._rt_pend
        self._rt_pend = None
        self._rt_cursor = None
        self._rt_ensure()
        self._rt_push()
        try:
            if kind == "ladder":
                e = self.rt_map.add_ladder(a[0], a[1], lx, ly)
                desc = f"绳梯 #{e.id}  x={e.x}  y=[{e.y0},{e.y1}]  p{e.up}↔p{e.down}"
            else:
                e = self.rt_map.add_link(kind, a[0], a[1], lx, ly)
                desc = f"{tool} #{e.id}  p{e.from_p}→p{e.to_p}  {e.from_x}→{e.to_x}"
        except RouteError as ex:
            self._rt_undo.pop()
            self._rt_err(f"{tool}失败: {ex}")
            return
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(desc)
        self._append(f"[route] {desc}\n", "head")

    def _rt_commit_station(self, lx, ly):
        self._rt_ensure()
        self._rt_push()
        try:
            st = self.rt_map.add_station(lx, ly)
        except RouteError as ex:
            self._rt_undo.pop()
            self._rt_err(str(ex))
            return
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(f"站桩 #{st.id}  p{st.platform} @ x={st.x}")

    # ---------- 路线编辑器: 微调 (对齐麦嘟嘟 btn_map_nudge_* / resize_*) ----------
    def _rt_sync_ladders(self, pid=None):
        """平台移动后把挂在上面的梯子端点同步到平台 y (y0=上平台, y1=下平台)

        梯子的 y 范围必须等于两端平台的 y —— 否则"站定按↑"的高度判定错位,
        看起来就是"站在梯子上了却抓不到"。
        """
        for ld in self.rt_map.ladders:
            up = self.rt_map.platform(ld.up)
            dn = self.rt_map.platform(ld.down)
            if up is not None and (pid is None or ld.up == pid):
                ld.y0 = up.y
            if dn is not None and (pid is None or ld.down == pid):
                ld.y1 = dn.y

    def _rt_nudge(self, dx=0, dy=0, big=False):
        """微调选中元素: 1px (Shift/大按钮 = 5px), 可撤销

        为什么需要: 小地图 1px ≈ 游戏里 10~20px —— 梯子/平台画偏 1~2px,
        角色在游戏里就站偏半个身位, "站定按 ↑"永远抓不到, 只能靠跳抓瞎蒙
        (实机日志: 41 次跳抓 0 次站定挂上)。麦嘟嘟的编辑器也是靠
        btn_map_nudge_left/right/up/down 手工对齐的 (MAP_ROUTE_NUDGE_STEP)。
        """
        if not self._rt_sel:
            self.v_rt_stat.set("先用「选择」点中一个元素再微调")
            return
        if big:
            dx *= 5
            dy *= 5
        if not dx and not dy:
            return
        kind, eid = self._rt_sel
        rm = self.rt_map
        self._rt_push()
        if kind == "platform":
            p = rm.platform(eid)
            if p is None:
                self._rt_undo.pop()
                return
            p.x0 += dx
            p.x1 += dx
            p.y += dy
            self._rt_sync_ladders(p.id)
            msg = f"平台 #{eid} {dx:+d},{dy:+d} -> [{p.x0},{p.x1}] y={p.y}"
        elif kind == "ladder":
            ld = next((x for x in rm.ladders if x.id == eid), None)
            if ld is None:
                self._rt_undo.pop()
                return
            ld.x += dx
            ld.y0 += dy
            ld.y1 += dy
            msg = f"绳梯 #{eid} {dx:+d},{dy:+d} -> x={ld.x} y=[{ld.y0},{ld.y1}]"
        elif kind == "station":
            st = next((x for x in rm.stations if x.id == eid), None)
            if st is None:
                self._rt_undo.pop()
                return
            st.x += dx
            st.y += dy
            msg = f"站桩 #{eid} {dx:+d},{dy:+d} -> ({st.x},{st.y})"
        else:                                    # link: y 跟着平台, 只调 x
            lk = next((x for x in rm.links if x.id == eid), None)
            if lk is None:
                self._rt_undo.pop()
                return
            lk.from_x += dx
            lk.to_x += dx
            msg = f"连接 #{eid} {dx:+d} -> {lk.from_x}→{lk.to_x}"
        self._rt_path = None
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(msg + "  (可撤销)")

    def _rt_resize(self, which, delta, big=False):
        """平台端点伸缩: which=left 改 x0, right 改 x1 (delta 负=内缩, 正=外扩)"""
        if not self._rt_sel or self._rt_sel[0] != "platform":
            self.v_rt_stat.set("先用「选择」点中一个【平台】再调端点")
            return
        if big:
            delta *= 5
        p = self.rt_map.platform(self._rt_sel[1])
        if p is None:
            return
        self._rt_push()
        if which == "left":
            p.x0 += delta
            if p.x0 > p.x1 - 3:
                p.x0 = p.x1 - 3
        else:
            p.x1 += delta
            if p.x1 < p.x0 + 3:
                p.x1 = p.x0 + 3
        self._rt_sync_ladders(p.id)
        self._rt_path = None
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(f"平台 #{p.id} {'左' if which == 'left' else '右'}端 "
                           f"{delta:+d} -> [{p.x0},{p.x1}]  (可撤销)")

    def _rt_del_sel(self):
        if not self._rt_sel:
            self.v_rt_stat.set("先用「选择」点中一个元素")
            return
        kind, eid = self._rt_sel
        self._rt_ensure()
        self._rt_push()
        try:
            info = self.rt_map.remove(kind, eid)
        except RouteError as ex:
            self._rt_undo.pop()
            self._rt_err(str(ex))
            return
        self._rt_sel = None
        if kind == "platform":
            if self._rt_startp == eid:
                self._rt_startp = None
            if self._rt_goalp == eid:
                self._rt_goalp = None
        self._rt_path = None
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(f"已删除 {RT_KIND_CN[kind]} #{eid}{info}")

    def _rt_clear(self):
        if not messagebox.askyesno(APP_TITLE, "清空当前路线的所有平台与连线?\n(底图保留)"):
            return
        self._rt_ensure()
        self._rt_push()
        name = self.rt_map.name
        base = self.rt_map.base_image
        snap, tol = self.rt_map.snap, self.rt_map.walk_tol
        self.rt_map = RouteMap(name, snap=snap, walk_tol=tol, base_image=base)
        self._rt_sel = self._rt_pend = self._rt_path = None
        self._rt_startp = self._rt_goalp = None
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set("已清空 (可撤销)")

    # ---------- 路线编辑器: 地图库 (M8b — 参照麦嘟嘟: 新建/选图/改名/删除/导入) ----------
    @staticmethod
    def _rt_name_ok(name):
        return bool(re.fullmatch(r"[\w\u4e00-\u9fa5-]+", name or ""))

    @staticmethod
    def _rt_lib_list():
        try:
            return sorted(os.path.splitext(f)[0] for f in os.listdir("routes")
                          if f.endswith(".json"))
        except FileNotFoundError:
            return []

    def _rt_lib_refresh(self, select=None):
        """刷新下拉列表 (按搜索框过滤); select=指定显示名"""
        vals = self._rt_lib_list()
        _q = str(self.v_rt_lib_q.get()).strip().lower() \
            if getattr(self, "v_rt_lib_q", None) else ""
        if _q:
            vals = [v for v in vals if _q in v.lower()]
        if self.cb_rt_lib is not None:
            self.cb_rt_lib.configure(values=vals)
            cur = select if select is not None else str(self.v_rt_name.get())
            if cur or cur in vals:
                self.cb_rt_lib.set(cur)
        return vals

    def _rt_lib_boot(self, fname):
        """启动自举: 刷新地图库 -> 按 farm.yaml route.file 自动载入"""
        self._rt_lib_refresh()
        if fname:
            if os.path.isfile(os.path.join("routes", f"{fname}.json")):
                self._rt_load_name(fname, quiet=True)
                self._rt_lib_refresh(select=str(self.v_rt_name.get()))
                return
            self.v_rt_stat.set(f"route.file 指向的 {fname}.json 不存在 —「新建」创建")
        self._rt_zoom_fit()

    def _rt_dirty(self):
        """当前地图相对上次载入/保存是否有未落盘修改"""
        if self.rt_map is None:
            return False
        if self._rt_saved is None:
            c = self.rt_map.counts()
            return any(c.values())
        return self.rt_map.to_dict() != self._rt_saved

    def _rt_confirm_unsaved(self, action):
        """执行会替换/清掉当前地图的动作前询问; True=放行 (需要时已保存)"""
        if not self._rt_dirty():
            return True
        r = messagebox.askyesnocancel(
            APP_TITLE, f"当前地图「{self.rt_map.name}」有未保存修改.\n"
                       f"{action} 前先保存? (否=放弃修改)")
        if r is None:
            return False
        if r:
            # 存到当前内存地图自己的名字 — 此刻 v_rt_name 可能已被选图/导入改成目标名
            tgt = str(self.v_rt_name.get())
            self.v_rt_name.set(self.rt_map.name)
            self._rt_save()
            self.v_rt_name.set(tgt)
            return not self._rt_dirty()   # 保存失败 (如名字非法) → 中止
        return True                        # 用户选择放弃修改

    def _rt_lib_selected(self, _evt=None):
        """下拉选图: 脏检查 -> 载入 -> 同步显示"""
        name = str(self.v_rt_name.get()).strip()
        prev = self.rt_map.name if self.rt_map is not None else ""
        if name == prev:
            return
        if not self._rt_confirm_unsaved(f"载入「{name}」"):
            self.v_rt_name.set(prev)
            if self.cb_rt_lib is not None:
                self.cb_rt_lib.set(prev)
            return
        if not self._rt_load_name(name):
            self.v_rt_name.set(prev)
            if self.cb_rt_lib is not None:
                self.cb_rt_lib.set(prev)
            return
        self._rt_lib_refresh(select=str(self.v_rt_name.get()))
        try:
            self._save_route_cfg(str(self.v_rt_name.get()))   # 选图即记忆, 重启回该图
        except Exception as e:  # noqa: BLE001
            self._append(f"[route] farm.yaml 同步失败: {e}\n", "err")

    def _rt_lib_new(self):
        """新建地图: 命名 -> 空图立即落盘入库 -> 选中它"""
        if not self._rt_confirm_unsaved("新建地图"):
            return
        name = simpledialog.askstring(
            APP_TITLE, "新地图名 (中文/字母/数字/-/_):",
            initialvalue=str(self.v_rt_name.get()).strip() or "")
        if name is None:
            return
        name = name.strip()
        if not self._rt_name_ok(name):
            messagebox.showwarning(APP_TITLE, "地图名只能是中文/字母/数字/-/_ 且非空")
            return
        if os.path.isfile(os.path.join("routes", f"{name}.json")) and \
                not messagebox.askyesno(APP_TITLE, f"{name}.json 已存在, 覆盖为新地图?"):
            return
        snap = self._rt_int(self.v_rt_snap.get(), 10)
        tol = self._rt_int(self.v_rt_tol.get(), 14)
        self.rt_map = RouteMap(name, snap=snap, walk_tol=tol)
        self.rt_base = None
        self._rt_undo.clear()
        self._rt_sel = self._rt_pend = self._rt_path = None
        self._rt_startp = self._rt_goalp = None
        self.v_rt_name.set(name)
        self._rt_saved = self.rt_map.to_dict()
        self._rt_counts()
        self._rt_redraw()
        self._rt_zoom_fit()
        try:
            os.makedirs("routes", exist_ok=True)
            self.rt_map.save(os.path.join("routes", f"{name}.json"))
            self._save_route_cfg(name)
        except Exception as e:  # noqa: BLE001
            self._append(f"[route] 新建落盘失败: {e}\n", "err")
        self._rt_lib_refresh(select=name)
        self.v_rt_stat.set(f"已新建地图「{name}」— 画平台开画, 「保存」写盘")
        self._append(f"[route] 新建地图 {name}\n", "head")

    def _rt_lib_rename(self):
        """重命名当前地图 (json + 底图 png 跟着改名, route.file 同步)"""
        old = str(self.v_rt_name.get()).strip()
        if not old:
            self.v_rt_stat.set("先在地图库选中要重命名的地图")
            return
        new = simpledialog.askstring(APP_TITLE, f"重命名「{old}」为:",
                                     initialvalue=old)
        if new is None:
            return
        new = new.strip()
        if new == old:
            return
        if not self._rt_name_ok(new):
            messagebox.showwarning(APP_TITLE, "地图名只能是中文/字母/数字/-/_ 且非空")
            return
        if os.path.isfile(os.path.join("routes", f"{new}.json")) and \
                not messagebox.askyesno(APP_TITLE, f"{new}.json 已存在, 覆盖?"):
            return
        oldj = os.path.join("routes", f"{old}.json")
        newj = os.path.join("routes", f"{new}.json")
        oldb = os.path.join("routes", f"{old}_base.png")
        newb = os.path.join("routes", f"{new}_base.png")
        try:
            if os.path.isfile(oldj):
                os.replace(oldj, newj)
            if os.path.isfile(oldb):
                os.replace(oldb, newb)
        except OSError as e:
            self.v_rt_stat.set(f"重命名失败: {e}")
            return
        # 当前内存地图跟着改名 (未保存的修改保留在内存, 下次「保存」落新名)
        if self.rt_map is not None and self.rt_map.name == old:
            self.rt_map.name = new
            if self.rt_map.base_image == f"{old}_base.png":
                self.rt_map.base_image = f"{new}_base.png"
            if self._rt_saved is not None:
                self._rt_saved["name"] = new       # 快照同步, 防改名后误判"脏"
                if self._rt_saved.get("base_image") == f"{old}_base.png":
                    self._rt_saved["base_image"] = f"{new}_base.png"
        elif os.path.isfile(newj):        # 文件在但未载入 → 修正其内部名字/底图引用
            try:
                rm = RouteMap.load(newj)
                if rm.name == old or (rm.base_image or "") == f"{old}_base.png":
                    rm.name = new
                    if rm.base_image == f"{old}_base.png":
                        rm.base_image = f"{new}_base.png"
                    rm.save(newj)
            except Exception:  # noqa: BLE001
                pass
        if str((self.cfg.get("route") or {}).get("file") or "") == old:
            try:
                self._save_route_cfg(new)
            except Exception as e:  # noqa: BLE001
                self._append(f"[route] farm.yaml 同步失败: {e}\n", "err")
        self.v_rt_name.set(new)
        self._rt_cur = new
        self._rt_lib_refresh(select=new)
        self.v_rt_stat.set(f"已重命名 {old} → {new}")
        self._append(f"[route] 重命名 {old} → {new}\n", "head")

    def _rt_lib_delete(self):
        """删除库内当前选中的地图 (json + 底图)"""
        name = str(self.v_rt_name.get()).strip()
        jp = os.path.join("routes", f"{name}.json") if name else ""
        if not jp or not os.path.isfile(jp):
            self.v_rt_stat.set(f"路线不存在: {name}.json")
            return
        cur = self.rt_map is not None and self.rt_map.name == name
        extra = ""
        if cur and self._rt_dirty():
            extra = "\n(当前未保存修改将一并丢弃)"
        if not messagebox.askyesno(APP_TITLE, f"删除地图「{name}」及其底图?{extra}"):
            return
        removed = []
        for p in (jp, os.path.join("routes", f"{name}_base.png")):
            if os.path.isfile(p):
                try:
                    os.remove(p)
                    removed.append(os.path.basename(p))
                except OSError as e:
                    self._append(f"[route] 删除失败 {p}: {e}\n", "err")
        if str((self.cfg.get("route") or {}).get("file") or "") == name:
            try:
                self._save_route_cfg("")
            except Exception as e:  # noqa: BLE001
                self._append(f"[route] farm.yaml 同步失败: {e}\n", "err")
        if cur:
            self.rt_map = None
            self.rt_base = None
            self._rt_saved = None
            self._rt_cur = ""
            self._rt_undo.clear()
            self._rt_sel = self._rt_pend = self._rt_path = None
            self._rt_startp = self._rt_goalp = None
            self.v_rt_name.set("")
            self.v_rt_base.set("未设置 (可无底图直接画)")
            self._rt_counts()
            self._rt_redraw()
        self._rt_lib_refresh()
        self.v_rt_stat.set(f"已删除 {', '.join(removed)}")
        self._append(f"[route] 删除地图 {name} ({', '.join(removed)})\n", "head")

    def _rt_lib_import(self):
        """导入外部地图: 麦嘟嘟 .mapzip (读内层 map.json) 或散装 .json -> 入库"""
        if not self._rt_confirm_unsaved("导入地图"):
            return
        paths = filedialog.askopenfilenames(
            title="导入地图 (麦嘟嘟 .mapzip / 路线 .json)",
            initialdir="routes",
            filetypes=[("地图包/路线 JSON", "*.mapzip *.json"), ("所有文件", "*.*")])
        if not paths:
            return
        imported, skipped = [], []
        for path in paths:
            stem = os.path.splitext(os.path.basename(path))[0]
            try:
                if path.lower().endswith(".mapzip"):
                    import zipfile
                    with zipfile.ZipFile(path) as z:
                        d = json.loads(z.read("map.json").decode("utf-8"))
                else:
                    with open(path, encoding="utf-8-sig") as f:
                        d = json.load(f)
                rm = RouteMap.from_dict(d)
            except Exception as e:  # noqa: BLE001
                skipped.append(f"{stem}: 解析失败 {e}")
                continue
            name = str(rm.name or "").strip() or stem
            if not self._rt_name_ok(name):
                name = stem
            if not self._rt_name_ok(name):
                skipped.append(f"{stem}: 名字非法且无法从文件名推导")
                continue
            if not rm.platforms:
                skipped.append(f"{name}: 空地图 (无平台)")
                continue
            rm.name = name
            dst = os.path.join("routes", f"{name}.json")
            if os.path.isfile(dst) and not messagebox.askyesno(
                    APP_TITLE, f"{name}.json 已存在, 覆盖?"):
                skipped.append(f"{name}: 已存在, 跳过")
                continue
            try:
                rm.save(dst)
            except Exception as e:  # noqa: BLE001
                skipped.append(f"{name}: 保存失败 {e}")
                continue
            imported.append(name)
        if imported:
            self._rt_lib_refresh()
            self._rt_load_name(imported[-1], quiet=True)
            self._rt_lib_refresh(select=str(self.v_rt_name.get()))
            try:
                self._save_route_cfg(str(self.v_rt_name.get()))
            except Exception as e:  # noqa: BLE001
                self._append(f"[route] farm.yaml 同步失败: {e}\n", "err")
            self._append(f"[route] 已导入 {len(imported)} 张: "
                         f"{', '.join(imported)}\n", "head")
            cs = getattr(self.rt_map, "coord_size", None)
            if cs:
                self._append(
                    f"[route] 导入坐标空间 {cs[0]}x{cs[1]} — 用「手动框选截取」把底图 "
                    f"裁到同一小地图范围; 有偏差用「整体偏移」校准\n", "head")
        if skipped:
            self._append("[route] 跳过: " + "; ".join(skipped) + "\n", "err")
        self.v_rt_stat.set(f"导入完成: 成功 {len(imported)}, 跳过 {len(skipped)}")

    def _rt_calib(self):
        """底图<->路线 仿射校准 (缩放+平移; 不动元素坐标, 只改映射)"""
        def _num(s, d):
            try:
                return float(str(s.get()).strip() or d)
            except ValueError:
                return None
        sx = _num(self.v_rt_sx, 1.0)
        sy = _num(self.v_rt_sy, 1.0)
        ox = _num(self.v_rt_cx, 0.0)
        oy = _num(self.v_rt_cy, 0.0)
        if None in (sx, sy, ox, oy) or sx == 0 or sy == 0:
            self.v_rt_stat.set("校准值必须是数字, 且 sx/sy 非 0")
            return
        self._rt_ensure()
        self._rt_push()
        self.rt_map.base_scale = (sx, sy)
        self.rt_map.base_offset = (ox, oy)
        self._rt_path = None
        self._rt_redraw()
        self.v_rt_stat.set(f"校准 sx={sx} sy={sy} ox={ox} oy={oy} "
                           f"已应用 (点「保存」持久化)")

    def _rt_offset(self):
        """整体平移全部元素 (对齐导入地图与底图的坐标原点, 可撤销)"""
        try:
            dx = int(float(str(self.v_rt_dx.get()).strip() or 0))
            dy = int(float(str(self.v_rt_dy.get()).strip() or 0))
        except ValueError:
            self.v_rt_stat.set("偏移量必须是整数 (可为负)")
            return
        if dx == 0 and dy == 0:
            self.v_rt_stat.set("偏移量为 0, 无变化")
            return
        self._rt_ensure()
        if not (self.rt_map.platforms or self.rt_map.ladders
                or self.rt_map.links or self.rt_map.stations):
            self.v_rt_stat.set("当前地图没有元素可偏移")
            return
        self._rt_push()
        for p in self.rt_map.platforms:
            p.x0 += dx
            p.x1 += dx
            p.y += dy
        for ld in self.rt_map.ladders:
            ld.x += dx
            ld.y0 += dy
            ld.y1 += dy
        for st in self.rt_map.stations:
            st.x += dx
            st.y += dy
        for lk in self.rt_map.links:
            lk.from_x += dx
            lk.to_x += dx
        self._rt_path = None          # 坐标变了, 旧寻路高亮作废 (id 不变, 选中/起终点保留)
        self._rt_counts()
        self._rt_redraw()
        self.v_rt_stat.set(f"整体偏移 dx={dx} dy={dy} 已应用 (可撤销)")

    # ---------- 路线编辑器: 底图与文件 ----------
    def _rt_set_base(self, img, how):
        self._rt_ensure()
        # 原生坐标: 坐标空间 = 底图尺寸 (不缩放); 运行期裁剪按此尺寸取
        if img is not None:
            self.rt_map.coord_size = (int(img.shape[1]), int(img.shape[0]))
            how = f"{how} | 坐标空间={img.shape[1]}x{img.shape[0]}"
        self.rt_base = img
        h, w = img.shape[:2]
        if img is not None:
            self.rt_route = np.zeros((h, w, 3), np.uint8)
        self.v_rt_base.set(f"{w}x{h}  {how}")
        self._rt_zoom_fit()
        self.v_rt_stat.set("底图已就位 — 选工具开画")

    def _rt_from_preview(self):
        if not self._pv_ensure_live("按 ROI 截取底图"):
            self.v_rt_stat.set("无实时画面 — 已启动预览, 等画面出来再点「按 ROI 截取」")
            return
        frame = self._pv_live_frame()
        fh, fw = frame.shape[:2]
        rect = self._roi_rect_px("minimap")   # 窗口基准 (与 roi_px 同约定, 帧基准会错位)
        if rect is None:
            self.v_rt_stat.set("锚点未定位/缺 minimap ROI — 等锚点达标, 或用「手动框选截取」")
            return
        x0, y0, x1, y1 = rect
        if x0 < 0 or y0 < 0 or x1 > fw or y1 > fh:
            self.v_rt_stat.set(f"minimap ROI 超帧界 ({x0},{y0})-({x1},{y1}) > "
                               f"{fw}x{fh} — 窗口与帧不同步, 重开预览")
            return
        crop = frame[y0:y1, x0:x1].copy()
        if crop.size == 0 or min(crop.shape[:2]) < 8:
            self.v_rt_stat.set(f"minimap ROI 过小 ({x1 - x0}x{y1 - y0})")
            return
        self._rt_set_base(crop, "截自预览 minimap ROI")

    def _rt_crop_minimap(self):
        """M8b 手动框选截取小地图: 1:1 大图拖框 — 不依赖 rois.yaml 是否定位"""
        if self._pick_active:
            self.v_rt_stat.set("已有框选窗口在开 — 先完成或取消 (右键/Esc)")
            return
        if not self._pv_ensure_live("手动框选截取"):
            self.v_rt_stat.set("无实时画面 — 已启动预览, 等画面出来再点「手动框选截取」")
            return
        frame = self._pv_live_frame()
        fh, fw = frame.shape[:2]
        preset = target = None
        # ROI 只当预选提示与视口对准, 锚点没定位/缺ROI也能纯手动框 (黄虚线可拖框覆盖)
        rect = self._roi_rect_px("minimap")   # 窗口基准 (帧基准会错位到桌面)
        if rect is not None and rect[0] >= 0 and rect[1] >= 0 \
                and rect[2] <= fw and rect[3] <= fh:
            preset = rect
            target = ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
        self._pick_start(
            frame.copy(), cb=self._rt_crop_done, preset=preset, target=target,
            min_size=(40, 30), scale=0.5,
            title="框选小地图 — 按住左键拖框圈住整个小地图 (黄虚线=ROI 预选), 右键/Esc 取消")
        self.v_rt_stat.set(f"框选中 ({fw}x{fh} 半尺寸显示) — 拖框圈住小地图, 右键取消")

    def _rt_reset_base(self):
        """恢复默认: 清除手动框选底图 + 重置校准 (恢复按 ROI 自动识别)"""
        self._rt_ensure()
        self.rt_map.base_scale = (1.0, 1.0)
        self.rt_map.base_offset = (0.0, 0.0)
        self.v_rt_sx.set("1")
        self.v_rt_sy.set("1")
        self.v_rt_cx.set("0")
        self.v_rt_cy.set("0")
        self.rt_base = None
        self.v_rt_base.set("未设置 (可无底图直接画)")
        self._rt_from_preview()     # 按 rois.yaml ROI 自动重新截取
        self._rt_redraw()
        self.v_rt_stat.set("已恢复默认: 清除手动底图/校准, 改按 ROI 自动识别")

    def _rt_c2base(self, ev):
        return (self.rt_cv.canvasx(ev.x) / self.rt_scale,
                self.rt_cv.canvasy(ev.y) / self.rt_scale)

    def _rt_pen_rgb(self):
        n = self.cb_rt_pen.current()
        n = n if n >= 0 else 0
        return tuple(int(v) for v in self._rt_pen_names[n][0].split(','))

    def _rt_pen_line(self, a, b):
        if self.rt_route is None:
            return
        r, g, bl = self._rt_pen_rgb()
        cv2.line(self.rt_route, (int(a[0]), int(a[1])),
                 (int(b[0]), int(b[1])), (bl, g, r), 3)

    def _rt_pen_dab(self, p):
        if self.rt_route is None:
            return
        r, g, bl = self._rt_pen_rgb()
        cv2.circle(self.rt_route, (int(p[0]), int(p[1])), 2, (bl, g, r), -1)

    def _rt_pen_clear(self):
        if self.rt_route is not None:
            self.rt_route[:] = 0
            self._rt_redraw()
            self.v_rt_stat.set('彩色路线已清空')

    def _rt_route_photo(self):
        if self.rt_route is None or int(self.rt_route.sum()) == 0:
            return None
        w, h = self._rt_content_size()
        sw = max(1, int(round(w * self.rt_scale)))
        sh = max(1, int(round(h * self.rt_scale)))
        nb = (self.rt_route.sum(axis=2) > 30)
        if not nb.any():
            return None
        bgra = np.dstack([self.rt_route, (nb * 255).astype(np.uint8)])
        big = cv2.resize(bgra, (sw, sh), interpolation=cv2.INTER_NEAREST)
        ok, buf = cv2.imencode('.png', big)
        return tk.PhotoImage(master=self.rt_cv, 
            data=base64.b64encode(buf.tobytes()).decode('ascii'))

    def _rt_crop_done(self, crop, box):
        """框选小地图完成回调: 裁剪 -> 设为底图; 同时记下小地图在画面上的位置

        小地图面板大小随地图变 -> 把框存进路线的 minimap_rect, 预览/运行期按它画框,
        换图/换底图自动对, 不用再改 config/rois.yaml。
        """
        if crop is None or crop.size == 0 or min(crop.shape[:2]) < 8:
            self.v_rt_stat.set(f"框选过小/为空 ({box}) — 重新框选")
            return
        self._rt_set_base(crop, f"框选 @({box[0]},{box[1]})")
        _b = self._roi_basis()
        if _b:
            _bx, _by, _W, _H = (int(_b[0]), int(_b[1]), int(_b[2]), int(_b[3]))
        elif self._pv_geom is not None:
            _fr = self._pv_geom[3]
            _bx, _by, _W, _H = 0, 0, _fr.shape[1], _fr.shape[0]
        else:
            _W = _H = 0
        if _W > 0 and _H > 0:
            self._rt_ensure()
            self.rt_map.minimap_rect = (int(box[0] - _bx), int(box[1] - _by),
                                        int(box[2] - box[0]), int(box[3] - box[1]))
        self._append(f"[route] 小地图底图已截取: {crop.shape[1]}x{crop.shape[0]} "
                     f"@帧({box[0]},{box[1]}) — 已记为本图小地图位置(预览蓝框跟随); "
                     f"「保存」时随 <名字>_base.png 落盘\n", "head")

    def _rt_open_image(self):
        path = filedialog.askopenfilename(
            title="打开底图", filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp")])
        if not path:
            return
        img = imread_u(path)
        if img is None:
            self.v_rt_stat.set(f"读取失败: {os.path.basename(path)}")
            return
        self._rt_set_base(img, os.path.basename(path))

    def _rt_save(self):
        name = str(self.v_rt_name.get()).strip()
        if not self._rt_name_ok(name):
            messagebox.showwarning(APP_TITLE, "地图名只能是中文/字母/数字/-/_ 且非空 - "
                                       "点「新建」创建并命名地图")
            return
        self._rt_ensure()
        self._rt_apply_opts()
        self.rt_map.name = name
        os.makedirs("routes", exist_ok=True)
        if self.rt_base is not None:
            imwrite_u(os.path.join("routes", f"{name}_base.png"), self.rt_base)
            self.rt_map.base_image = f"{name}_base.png"
        if self.rt_route is not None and int(self.rt_route.sum()) > 0:
            imwrite_u(os.path.join("routes", f"{name}_route.png"), self.rt_route)
        path = os.path.join("routes", f"{name}.json")
        self.rt_map.save(path)
        self._rt_saved = self.rt_map.to_dict()      # 脏检测基准刷新 (M8b)
        self._rt_cur = name
        try:
            self._save_route_cfg(name)
        except Exception as e:  # noqa: BLE001
            self._append(f"[route] farm.yaml 同步失败: {e}\n", "err")
        self._rt_lib_refresh(select=name)
        self._append(f"[route] 已保存 {path}  {self.rt_map.counts_text()}\n", "head")
        self.v_rt_stat.set(f"已保存 {name}.json")

    def _rt_load_dlg(self):
        path = filedialog.askopenfilename(
            initialdir="routes", title="载入路线",
            filetypes=[("路线 JSON", "*.json")])
        if path:
            if not self._rt_confirm_unsaved("载入外部文件"):
                return
            if self._rt_load_path(path):
                self._rt_lib_refresh(select=str(self.v_rt_name.get()))

    def _rt_load_name(self, name, quiet=False):
        path = os.path.join("routes", f"{name}.json")
        if not os.path.isfile(path):
            if not quiet:
                self.v_rt_stat.set(f"路线不存在: {name}.json")
            return False
        return self._rt_load_path(path, quiet)

    def _rt_load_path(self, path, quiet=False):
        try:
            rm = RouteMap.load(path)
        except Exception as e:  # noqa: BLE001
            self.v_rt_stat.set(f"载入失败: {e}")
            return False
        self.rt_map = rm
        self._rt_saved = rm.to_dict()       # 脏检测基准 (M8b)
        self._rt_cur = rm.name
        self.v_rt_name.set(rm.name)
        self.v_rt_sx.set(f"{rm.base_scale[0]:g}")
        self.v_rt_sy.set(f"{rm.base_scale[1]:g}")
        self.v_rt_cx.set(f"{rm.base_offset[0]:g}")
        self.v_rt_cy.set(f"{rm.base_offset[1]:g}")
        self.rt_base = None
        base_note = "未设置"
        if rm.base_image:
            bp = (rm.base_image if os.path.isabs(rm.base_image)
                  else os.path.join(os.path.dirname(path), rm.base_image))
            img = imread_u(bp)
            if img is not None:
                self.rt_base = img
                base_note = f"{img.shape[1]}x{img.shape[0]}  {os.path.basename(bp)}"
                if not rm.coord_size:        # 旧图缺坐标空间 -> 补=底图尺寸
                    rm.coord_size = (int(img.shape[1]), int(img.shape[0]))
        self.v_rt_base.set(base_note)
        self.v_rt_snap.set(str(rm.snap))
        self.v_rt_tol.set(str(rm.walk_tol))
        self._rt_undo.clear()
        self._rt_sel = self._rt_pend = self._rt_path = None
        self._rt_startp = self._rt_goalp = None
        self._rt_counts()
        self._rt_zoom_fit()
        if not quiet:
            self._append(f"[route] 已载入 {os.path.basename(path)}  "
                         f"{rm.counts_text()}\n", "head")
            self.v_rt_stat.set(f"已载入 {rm.name}")
        return True

    # ---------- 路线编辑器: 寻路测试 ----------
    def _rt_set_start(self):
        if not self._rt_sel or self._rt_sel[0] != "platform":
            self.v_rt_stat.set("先「选择」一个平台, 再点起点/终点")
            return
        self._rt_startp = self._rt_sel[1]
        self.v_rt_stat.set(f"起点 = 平台 {self._rt_startp}")
        self._rt_redraw()

    def _rt_set_goal(self):
        if not self._rt_sel or self._rt_sel[0] != "platform":
            self.v_rt_stat.set("先「选择」一个平台, 再点起点/终点")
            return
        self._rt_goalp = self._rt_sel[1]
        self.v_rt_stat.set(f"终点 = 平台 {self._rt_goalp}")
        self._rt_redraw()

    def _rt_test_route(self):
        if self.rt_map is None or self._rt_startp is None or self._rt_goalp is None:
            self.v_rt_stat.set("先设起点与终点 (选择平台 → 起点/终点 → 寻路)")
            return
        sp = self.rt_map.platform(self._rt_startp)
        gp = self.rt_map.platform(self._rt_goalp)
        if sp is None or gp is None:
            self.v_rt_stat.set("起点/终点平台已不存在")
            return
        r = find_route(self.rt_map, sp.id, (sp.x0 + sp.x1) // 2,
                       gp.id, (gp.x0 + gp.x1) // 2)
        if r is None:
            self._rt_path = None
            self._rt_redraw()
            _hint = ""
            if self.rt_map.ladders and not any(
                    l.kind == "drop" for l in self.rt_map.links):
                _hint = " (绳梯只上不下: 下行请画「下跳」)"
            self.v_rt_stat.set("不可达 — 检查边方向与连通性" + _hint)
            self._append(f"[route] 寻路: 不可达{_hint}\n", "err")
            return
        plats, edges = set(), set()
        for st in r["steps"]:
            plats.add(st["platform"])
            if st["op"] == "ladder":
                plats.add(st["to"])
                for ld in self.rt_map.ladders:
                    if {ld.up, ld.down} == {st["platform"], st["to"]}:
                        edges.add(("ladder", ld.id))
                        break
            elif st["op"] in ("link", "jump", "drop"):
                plats.add(st["to"])
                kind = {"link": "walk", "jump": "jump", "drop": "drop"}[st["op"]]
                for lk in self.rt_map.links:
                    if (lk.kind == kind and lk.from_p == st["platform"]
                            and lk.to_p == st["to"]):
                        edges.add(("link", lk.id))
                        break
        self._rt_path = {"platforms": plats, "edges": edges}
        self._rt_redraw()
        self.v_rt_stat.set(f"cost={r['cost']:.0f}  {len(r['steps'])} 步")
        self._append(f"[route] 寻路 p{sp.id}→p{gp.id}: {route_text(r)}\n", "head")

    # ---- 页5 设置 ----
