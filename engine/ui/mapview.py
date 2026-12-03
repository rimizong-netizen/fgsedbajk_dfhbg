# -*- coding: utf-8 -*-
"""UI Mixin: 地图诊断页 —— 小地图路线 + 黄点实时叠加 (2026-10-26)

为什么要有这一页: 实机里"角色到底被算在哪条平台 / 黄点在路线什么位置 / 当前
在哪一步"只能靠脑补日志。这里把**路线图**和**黄点**画在同一张小地图上,
平台/绳梯/连接/站桩点一起显示, 一眼就能看出是画偏了、吸附错了、还是步骤不对。

数据来源 (只读, 不改任何状态):
  · 路线: config.farm.yaml -> route.file -> routes/<name>.json (+ _base.png 底图)
  · 黄点: 挂机会话里的 loop._dot_route (路线坐标) / _dot_plat (吸附平台)
  · 步骤: loop.nav.state / steps[si]
"""
import os

import cv2
import numpy as np

from ui.common import Tip, tk, ttk

_MV_REFRESH_MS = 60           # ~16Hz: 跟手一点 (画布很小, CPU 可以忽略)


class MapViewMixin:
    # ---------- 页面 ----------
    def _tab_mapview(self, fr):
        fr.rowconfigure(1, weight=1)
        fr.columnconfigure(0, weight=1)

        bar = ttk.Frame(fr)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(8, 2))
        self.v_mv_live = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="跟随挂机(实时)", variable=self.v_mv_live).pack(side="left")
        self.v_mv_labels = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="标注 id", variable=self.v_mv_labels).pack(side="left", padx=8)
        self.btn_mv_reload = ttk.Button(bar, text="重载路线", width=9,
                                        command=self._mv_reload)
        self.btn_mv_reload.pack(side="left")
        self.lbl_mv = ttk.Label(bar, text="—", foreground="#456")
        self.lbl_mv.pack(side="left", padx=10)
        Tip(self.lbl_mv, "小地图 + 路线 + 黄点。绿=平台 青=绳梯 黄=起跳 橙=下跳\n"
                         "红点=识别到的角色位置 品红=当前步要用的平台/绳梯")

        # 左: 画布
        self.mv_cv = tk.Canvas(fr, highlightthickness=0, bg="#0e1013", bd=0)
        self.mv_cv.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=(0, 8))
        self.mv_photo = None
        self.mv_img_id = self.mv_cv.create_image(0, 0, anchor="nw")

        # 右: 信息面板
        right = ttk.Frame(fr)
        right.grid(row=1, column=1, sticky="nsew", padx=(4, 8), pady=(0, 8))
        right.rowconfigure(0, weight=1)
        # 深色主题: 右侧信息面板原来写死浅色 #f7f9fb, 在深色界面里刺眼
        self.mv_txt = tk.Text(right, width=46, height=22, wrap="none",
                              font=("Consolas", 9), background="#171b21",
                              foreground="#d8dee7", insertbackground="#22d3ce",
                              relief="flat", highlightthickness=0)
        self.mv_txt.grid(row=0, column=0, sticky="nsew")

        self._mv_key = None
        self._mv_rm = None
        self._mv_base = None
        self._mv_after = None
        self._mv_err_n = 0
        self._mv_tick()

    def _mv_cancel(self):
        if getattr(self, "_mv_after", None):
            try:
                self.root.after_cancel(self._mv_after)
            except Exception:  # noqa: BLE001
                pass
            self._mv_after = None

    def _mv_reload(self):
        self._mv_key = None
        self._mv_rm = None
        self._mv_base = None
        self._mv_tick(force=True)

    # ---------- 路线/底图 ----------
    def _mv_route(self):
        """-> (RouteMap|None, 底图BGR|None)；按 (路径, mtime) 缓存"""
        from route.model import RouteMap
        name = str((self.cfg.get("route") or {}).get("file") or "").strip()
        if not name:
            return None, None
        path = os.path.join("routes", name + ".json")
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return None, None
        key = (path, mt)
        if self._mv_key == key:
            return self._mv_rm, self._mv_base
        try:
            rm = RouteMap.load(path)
        except Exception as e:  # noqa: BLE001
            self._mv_err("路线加载失败: %r" % (e,))
            return None, None
        base = None
        bp = os.path.join("routes", name + "_base.png")
        if os.path.isfile(bp):
            try:
                base = cv2.imdecode(np.fromfile(bp, dtype=np.uint8),
                                    cv2.IMREAD_COLOR)
            except Exception:  # noqa: BLE001
                base = None
        self._mv_key, self._mv_rm, self._mv_base = key, rm, base
        return rm, base

    # ---------- 数据采集 ----------
    def _mv_state(self):
        loop = None
        sess = getattr(self, "session", None)
        if sess is not None:
            loop = getattr(sess, "loop", None)
        nav = getattr(loop, "nav", None)
        dot = None
        plat = None
        hit = None
        if loop is not None:
            dot = getattr(loop, "_dot_route", None)
            plat = getattr(loop, "_dot_plat", None)
            hit = getattr(loop, "_dot_hit", None)
        step = None
        si = 0
        if nav is not None:
            try:
                si = int(nav.si)
                if 0 <= si < len(nav.steps):
                    step = nav.steps[si]
            except Exception:  # noqa: BLE001
                step = None
        return loop, nav, dot, plat, hit, step, si

    def _mv_err(self, msg):
        self._mv_err_n += 1
        if self._mv_err_n <= 3:
            print("[mapview] " + msg)

    # ---------- 绘制 ----------
    def _mv_tick(self, force=False):
        self._mv_cancel()
        try:
            # 2026-11-23: 「跟随挂机(实时)」勾选之前没人读 (死控件)。
            # 取消勾选 -> 停自动刷新 (还能手动「重载路线」), 省 CPU 也方便看截图。
            _live = True
            try:
                _v = getattr(self, "v_mv_live", None)
                if _v is not None:
                    _live = bool(_v.get())
            except Exception:  # noqa: BLE001
                _live = True
            if force or (_live and self._mv_selected()):
                self._mv_draw()
        except Exception as e:  # noqa: BLE001 — 诊断页自己不许把主程序带崩
            self._mv_err("绘制失败: %r" % (e,))
        self._mv_after = self.root.after(_MV_REFRESH_MS, self._mv_tick)

    def _mv_selected(self):
        try:
            return self.nb.index(self.nb.select()) == self.nb.index(self._mv_tab)
        except Exception:  # noqa: BLE001
            return True

    def _mv_draw(self):
        rm, base = self._mv_route()
        loop, nav, dot, plat, hit, step, si = self._mv_state()
        if rm is None:
            self._mv_msg("没有路线 (config/farm.yaml -> route.file)")
            return
        w, h = self._mv_size(rm, base)
        scale = self._mv_scale(w, h)
        img = self._mv_bg(base, w, h)

        cur_plat = step.get("platform") if step else None
        cur_ladder = None
        if step and step.get("op") == "ladder":
            cur_ladder = step.get("x")
        # 平台
        for p in rm.platforms:
            _c = (0, 230, 90) if p.id == cur_plat else (0, 140, 60)
            _t = 2 if p.id == cur_plat else 1
            cv2.line(img, (p.x0, p.y), (p.x1, p.y), _c, _t)
            if self.v_mv_labels.get():
                cv2.putText(img, "p%d" % p.id, (p.x0 + 1, p.y - 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.26, _c, 1, cv2.LINE_AA)
        # 绳梯
        for ld in rm.ladders:
            _c = (255, 0, 230) if (cur_ladder is not None
                                   and abs(ld.x - cur_ladder) <= 1) else (230, 210, 0)
            cv2.line(img, (ld.x, ld.y0), (ld.x, ld.y1), _c, 1)
            cv2.line(img, (ld.x - 2, ld.y0), (ld.x + 2, ld.y0), _c, 1)
            cv2.line(img, (ld.x - 2, ld.y1), (ld.x + 2, ld.y1), _c, 1)
            if self.v_mv_labels.get():
                cv2.putText(img, "L%d" % ld.id, (ld.x + 3, min(ld.y0, ld.y1) + 6),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.24, _c, 1, cv2.LINE_AA)
        # 连接 (walk 灰 / jump 黄 / drop 橙)
        for ln in rm.links:
            col = {"walk": (150, 150, 150), "jump": (0, 220, 255),
                   "drop": (0, 130, 255)}.get(ln.kind, (150, 150, 150))
            cv2.arrowedLine(img, (ln.from_x, self._mv_plat_y(rm, ln.from_p)),
                            (ln.to_x, self._mv_plat_y(rm, ln.to_p)), col, 1,
                            tipLength=0.28)
        # 站桩点
        for st in rm.stations:
            cv2.circle(img, (st.x, st.y), 2, (255, 220, 0), -1)
        # 黄点
        if dot is not None:
            dx, dy = int(round(dot[0])), int(round(dot[1]))
            cv2.circle(img, (dx, dy), 3, (0, 0, 255), -1)
            cv2.line(img, (dx - 6, dy), (dx + 6, dy), (0, 0, 255), 1)
            cv2.line(img, (dx, dy - 6), (dx, dy + 6), (0, 0, 255), 1)
            if plat is not None:
                cv2.putText(img, "P%d" % plat.id, (dx + 5, dy - 3),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 0, 255), 1, cv2.LINE_AA)

        big = cv2.resize(img, (w * scale, h * scale), interpolation=cv2.INTER_NEAREST)
        ok, buf = cv2.imencode(".ppm", big)
        if not ok:
            self._mv_err("编码失败")
            return
        # master 必须显式给: 否则图片绑到默认解释器, 画布在另一个解释器 ->
        # TclError: image "pyimageN" doesn't exist (地图诊断页偶发绘制失败)
        self.mv_photo = tk.PhotoImage(master=self.mv_cv, data=buf.tobytes(),
                                      format="PPM")
        self.mv_cv.config(width=w * scale, height=h * scale)
        self.mv_cv.itemconfig(self.mv_img_id, image=self.mv_photo)
        self._mv_info(rm, base, loop, nav, dot, plat, hit, step, si, w, h)

    def _mv_size(self, rm, base):
        if base is not None:
            return int(base.shape[1]), int(base.shape[0])
        if rm.coord_size:
            return int(rm.coord_size[0]), int(rm.coord_size[1])
        if rm.minimap_rect:
            return int(rm.minimap_rect[2]), int(rm.minimap_rect[3])
        return 258, 76

    @staticmethod
    def _mv_scale(w, h):
        s = 1
        while s < 6 and (w * (s + 1) <= 900) and (h * (s + 1) <= 460):
            s += 1
        return s

    def _mv_bg(self, base, w, h):
        if base is not None:
            img = base.copy()
            if img.shape[1] != w or img.shape[0] != h:
                img = cv2.resize(img, (w, h), interpolation=cv2.INTER_NEAREST)
            if img.ndim == 2:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            return img
        img = np.full((h, w, 3), 26, np.uint8)
        for x in range(0, w, 20):
            cv2.line(img, (x, 0), (x, h), (38, 38, 38), 1)
        for y in range(0, h, 20):
            cv2.line(img, (0, y), (w, y), (38, 38, 38), 1)
        return img

    @staticmethod
    def _mv_plat_y(rm, pid):
        for p in rm.platforms:
            if p.id == pid:
                return p.y
        return 0

    def _mv_msg(self, text):
        self.mv_txt.delete("1.0", "end")
        self.mv_txt.insert("1.0", text)
        self.lbl_mv.config(text=text[:60])

    def _mv_info(self, rm, base, loop, nav, dot, plat, hit, step, si, w, h):
        name = str((self.cfg.get("route") or {}).get("file") or "")
        lines = []
        lines.append("地图 %s   底图 %s %dx%d" % (
            name or "-", "有" if base is not None else "无", w, h))
        if rm.coord_size:
            lines.append("coord_size=%s  minimap_rect=%s" % (rm.coord_size, rm.minimap_rect))
        if loop is None:
            lines.append("")
            lines.append("未在挂机: 只显示路线 (启动挂机后这里会出现黄点)")
        else:
            st = getattr(loop, "st", {}) or {}
            gate = "gate" if st.get("gate") else "off"
            lines.append("nav=%s  步 %d/%d  门禁=%s  黄点 %.1fHz" % (
                getattr(nav, "state", "?"), si + 1,
                len(getattr(nav, "steps", []) or []), gate,
                float(getattr(loop, "dot_hz", 0.0) or 0.0)))
            if step:
                lines.append("当前步: " + self._mv_step_text(step))
            if dot is not None:
                dy = dot[1]
                txt = "黄点 路线(%.0f,%.0f)" % (dot[0], dy)
                if plat is not None:
                    txt += "  吸附 p%d (y=%d, Δy=%+d)" % (plat.id, plat.y, int(round(dy - plat.y)))
                else:
                    txt += "  未吸附到平台!"
                lines.append(txt)
                near = self._mv_near(rm, dot[0], dy)
                if near:
                    lines.append("最近平台 " + near)
            else:
                lines.append("黄点: 未识别 (小地图被挡/门禁暂停?)")
            if hit is not None:
                try:
                    lines.append("小地图命中 (%d,%d)" % (int(hit[0]), int(hit[1])))
                except Exception:  # noqa: BLE001
                    pass
        lines.append("")
        lines.append("平台 %d  绳梯 %d  连接 %d  站桩 %d" % (
            len(rm.platforms), len(rm.ladders), len(rm.links), len(rm.stations)))
        lines.append("")
        lines.append("平台: " + ", ".join(
            "p%d[%d,%d]@%d" % (p.id, p.x0, p.x1, p.y) for p in rm.platforms[:8]))
        lines.append("绳梯: " + ", ".join(
            "L%d x=%d y%d~%d(p%d→p%d)" % (ld.id, ld.x, ld.y0, ld.y1, ld.up, ld.down)
            for ld in rm.ladders[:8]))
        self.mv_txt.delete("1.0", "end")
        self.mv_txt.insert("1.0", "\n".join(lines))
        self.lbl_mv.config(text="p点(%s)  %s" % (
            "-" if plat is None else plat.id,
            getattr(nav, "state", "IDLE") if loop is not None else "未挂机"))

    @staticmethod
    def _mv_step_text(step):
        op = step.get("op")
        if op == "walk":
            return "走 p%s→%s" % (step.get("platform"), step.get("to_x"))
        if op == "link":
            return "平接 p%s→p%s (%s→%s)" % (step.get("platform"), step.get("to"),
                                           step.get("from_x"), step.get("to_x"))
        if op == "ladder":
            return "绳梯 p%s→p%s x=%s" % (step.get("platform"), step.get("to"), step.get("x"))
        if op == "jump":
            return "起跳 p%s@%s→p%s@%s" % (step.get("platform"), step.get("from_x"),
                                        step.get("to"), step.get("to_x"))
        if op == "drop":
            return "下跳 p%s@%s→p%s@%s" % (step.get("platform"), step.get("from_x"),
                                        step.get("to"), step.get("to_x"))
        return str(op)

    @staticmethod
    def _mv_near(rm, x, y):
        best = None
        for p in rm.platforms:
            dy = abs(p.y - y)
            inside = p.x0 - 1 <= x <= p.x1 + 1
            d = dy + (0 if inside else min(abs(x - p.x0), abs(x - p.x1)))
            if best is None or d < best[0]:
                best = (d, p, dy, inside)
        if not best:
            return ""
        _, p, dy, inside = best
        return "p%d (Δy=%+d, x%s范围[%d,%d]%s)" % (
            p.id, int(round(y - p.y)), "" if inside else "不在",
            p.x0, p.x1, "" if inside else " -> 判'不在平台'")
