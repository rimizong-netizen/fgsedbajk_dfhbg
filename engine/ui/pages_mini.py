"""测谎小游戏代打（页面）—— 只保留这一件事：LKVM 共享内存取帧 + 白星/检测 + KMBOX 跟随"""
from __future__ import annotations

import os
import sys

import time

import tkinter as tk

from ui import theme as T
from ui.widgets import Card, PillButton


class MiniGamePageMixin:
    # ---------------- 页面 ----------------
    # ---------------- 页面 ----------------
    def _page_mini(self, parent):
        wrap = parent
        c1 = Card(wrap, "UM 桥接执行端（识别交给 UnifiedMonitor，动作走 KMBOX）", pad=12)
        c1.pack(fill="x")

        row = tk.Frame(c1.body, bg=T.BG_CARD)
        row.pack(fill="x")
        PillButton(row, "\u25B6  \u63A5\u6536\u7AEF(\u672C\u673A)",
                   command=self._mini_bridge_start, width=140).pack(side="left")
        PillButton(row, "\u25A0  \u63A5\u6536\u7AEF", command=self._mini_bridge_stop,
                   kind="ghost", width=100).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F50D  \u81EA\u52A8\u53D1\u73B0",
                   command=self._mini_discover, kind="ghost",
                   width=110).pack(side="left", padx=(8, 0))
        self.btn_umb = PillButton(row, "\u25B6  UM \u6865\u63A5",
                                  command=self._mini_umb_start, kind="ghost",
                                  width=110)
        self.btn_umb.pack(side="left", padx=(8, 0))
        PillButton(row, "\u25A0  \u6865\u63A5", command=self._mini_umb_stop,
                   kind="ghost", width=90).pack(side="left", padx=(8, 0))
        PillButton(row, "\U0001F4F7  \u622A\u786E\u8BA4\u6A21\u677F",
                   command=self._mini_confirm_tool, kind="ghost",
                   width=130).pack(side="left", padx=(8, 0))
        self.lbl_mini = tk.Label(row, text="\u672A\u542F\u52A8", bg=T.BG_CARD,
                                 fg=T.TEXT_MUTED, font=T.F_SM)
        self.lbl_mini.pack(side="left", padx=(12, 0))

        self.lbl_mini_info = tk.Label(
            c1.body, justify="left", anchor="w", bg=T.BG_CARD, fg=T.TEXT_DIM,
            font=T.F_CAP, wraplength=980,
            text=("\u94FE\u8DEF\uff1a\u6E38\u620F\u673A \u53D1\u9001\u7AEF "
                  "-> \u672C\u673A\u300C\u63A5\u6536\u7AEF\u300D\u5199\u672C\u673A LKVM "
                  "\u6BB5 -> UM \u5171\u4EAB\u5185\u5B58\u91C7\u96C6\u8BC6\u522B "
                  "-> UM \u6865\u63A5\u4E0B\u53D1 move_px -> \u672C\u9875\u300CUM "
                  "\u6865\u63A5\u300D\u7528 KMBOX \u6267\u884C\u3002\n"
                  "UM \u91CC\uff1a\u91C7\u96C6=\u5171\u4EAB\u5185\u5B58\u3001"
                  "\u63A7\u5236\u6A21\u5F0F=\U0001F517\u6302\u673A\u811A\u672C\u660E"
                  "\u6587\u6865\u63A5(127.0.0.1:24910)\u3002"
                  "\u65E5\u5FD7\uff1alogs\\lkvm_net.log\u3001UI \u65E5\u5FD7\u6846"))
        self.lbl_mini_info.pack(fill="x", pady=(6, 0))

        c2 = Card(wrap, "\u8FD0\u884C\u65E5\u5FD7", pad=10)
        c2.pack(fill="both", expand=True, pady=(10, 0))
        self.txt_mini = tk.Text(c2.body, height=14, bg=T.BG_INPUT, fg=T.TEXT,
                                font=("Consolas", 9), relief="flat",
                                wrap="none")
        sb = tk.Scrollbar(c2.body, command=self.txt_mini.yview)
        self.txt_mini.configure(yscrollcommand=sb.set)
        self.txt_mini.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self._mini_svc = None
        self._umb = None
        self._mini_sync()

    # ---------------- 日志 ----------------
    def _mini_log(self, msg: str):
        try:
            self.txt_mini.insert("end", f"{time.strftime('%H:%M:%S')} {msg}\n")
            self.txt_mini.see("end")
            if int(self.txt_mini.index("end-1c").split(".")[0]) > 800:
                self.txt_mini.delete("1.0", "300.0")
        except Exception:                          # noqa: BLE001
            pass

    # ---------------- 配置 ----------------
    def _mini_cfg(self) -> dict:
        try:
            import yaml
            doc = {}
            for _cand in ("config/farm.yaml", "engine/config/farm.yaml",
                          os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "config", "farm.yaml"),
                          os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "farm.yaml")):
                try:
                    if os.path.exists(_cand):
                        with open(_cand, encoding="utf-8") as f:
                            doc = yaml.safe_load(f) or {}
                        self._mini_log(f"UM 桥接配置: {_cand}")
                        break
                except Exception:                  # noqa: BLE001
                    continue
            return dict(doc.get("lkvm") or {})
        except Exception:                          # noqa: BLE001
            return {}

    # ---------------- 动作 ----------------
    # ---------------- 桥接执行端: 找/建 KMBOX ----------------
    def _umb_injector(self):
        """复用挂机会话的 Injector；没有就返回 (None, None)"""
        try:
            sess = getattr(self, "session", None)
            loop = getattr(sess, "loop", None) if sess is not None else None
            if loop is None:
                loop = getattr(self, "loop", None)
            if loop is not None:
                inj = getattr(loop, "inj", None)
                holds = getattr(loop, "holds", None)
                if inj is not None:
                    self._mini_log("桥接执行端复用挂机 KMBOX")
                    # 若当前桥接用的是"独立连接", 立刻切到挂机这条并关掉旧的
                    try:
                        umb = getattr(self, "_umb", None)
                        cur = getattr(getattr(umb, "pointer", None), "inj", None)
                        if umb is not None and cur is not None and cur is not inj:
                            from farm.um_bridge import InjectorPointer
                            umb.set_pointer(InjectorPointer(inj))
                            self._mini_log("已把桥接切到挂机连接（关闭独立连接，避免两客户端抢盒子）")
                    except Exception as e:         # noqa: BLE001
                        self._mini_log(f"切换桥接连接失败: {e!r}")
                    return inj, holds
        except Exception:                          # noqa: BLE001
            pass
        return None, None

    def _umb_make_injector(self):
        """没有挂机会话时，自己连一次 KMBOX（仅桥接使用）"""
        try:
            from core.injector import Injector
            inj = Injector()
            if inj.connect():
                self._mini_log("桥接执行端已连接 KMBOX（独立连接）")
                return inj
            self._mini_log("⚠ KMBOX 连接失败：桥接只能演练（不动鼠标）")
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"⚠ KMBOX 初始化异常: {e!r}（桥接只能演练）")
        return None

    # ---------------- UM 桥接执行端 ----------------
    def _mini_umb_bind_farm_when_ready(self):
        """后台轮询：挂机启动后把桥接从独立连接切到挂机连接（防 index 错位）"""
        import threading

        def _poll():
            import time as _t
            for _ in range(600):
                try:
                    inj, holds = self._umb_pick_injector()
                    umb = getattr(self, "_umb", None)
                    if inj is not None and umb is not None:
                        cur = getattr(getattr(umb, "pointer", None), "inj", None)
                        if cur is not None and cur is not inj:
                            from farm.um_bridge import InjectorPointer
                            umb.set_pointer(InjectorPointer(inj))
                            self._mini_log("桥接已切到挂机 KMBOX（独立连接已关闭）")
                        return
                except Exception:                  # noqa: BLE001
                    pass
                _t.sleep(2.0)
        threading.Thread(target=_poll, name="umb-bind", daemon=True).start()

    def _mini_umb_start(self):
        if getattr(self, "_umb", None) is not None:
            self._mini_log("UM 桥接已在运行")
            return
        try:
            import yaml
            with open("config/farm.yaml", encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            ub = dict(doc.get("um_bridge") or {})
            from farm.um_bridge import InjectorPointer, UmBridgeServer
            # 优先复用挂机会话的 KMBOX（同一个 Injector，不会开两条连接）
            inj, holds = self._umb_injector()
            self._umb_inj = None
            if inj is None and not ub.get("dry"):
                inj = self._umb_make_injector()
                if inj is not None:
                    self._umb_inj = inj        # 自建的，停止时要 close
            self._umb = UmBridgeServer(
                ub, log=self._mini_log, holds=holds,
                pointer=(InjectorPointer(inj) if inj is not None else None),
                panel_box=ub.get("panel_box") or [0, 0, 0, 0],
                frame_fn=lambda: (self.session.cap.latest()[0]
                                  if getattr(self, "session", None) is not None
                                  and getattr(self.session, "cap", None) is not None
                                  else None),
                confirm_cfg=ub)
            if self._umb.start():
                self._mini_log("UM 桥接执行端已监听 "
                               f"{self._umb.listen}")
            else:
                self._mini_log(f"启动失败: {self._umb.last_error}")
                self._umb = None
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"UM 桥接启动异常: {e!r}")

    def _mini_confirm_tool(self):
        """打开截【确认】按钮模板的小工具（拖框 -> 保存 -> 自动回测并写配置）"""
        try:
            from ui.confirm_tool import open_confirm_tool
            top = open_confirm_tool(self)
            if top is None:
                self._mini_log("⚠ 截模板需要先启动采集（共享内存采集端或预览）")
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"截模板工具异常: {e!r}")

    def _mini_umb_stop(self):
        if getattr(self, "_umb", None) is None:
            return
        try:
            self._umb.stop()
        except Exception:                          # noqa: BLE001
            pass
        self._umb = None
        inj = getattr(self, "_umb_inj", None)
        if inj is not None:
            try:
                inj.close()
            except Exception:                      # noqa: BLE001
                pass
            self._umb_inj = None
        self._mini_log("UM 桥接已停止")

    # ---------------- 自动发现（UM discover_shm_streams 同款） ----------------
    def _mini_discover(self):
        try:
            from core.lkvm import discover_streams, pick_active
            streams = discover_streams()
            if not streams:
                # 同一条消息 5 秒内只记一次（避免连点/轮询刷屏）
                _msg = "未扫描到活跃的 LKVM v1 共享内存源"
                _now = time.monotonic()
                if (_msg != getattr(self, "_mini_last_lack_msg", "")
                        or _now - getattr(self, "_mini_last_lack_t", 0.0) > 5.0):
                    self._mini_last_lack_msg = _msg
                    self._mini_last_lack_t = _now
                    self._mini_log(_msg)
                    self._mini_log("  检查顺序：① 机器人机点「▶ 接收端(本机)」 "
                                   "② 游戏机发送端填本机 IP(端口 443) "
                                   "③ 发送端窗口里应显示『发送中』")
                return
            self._mini_log(f"扫描到 {len(streams)} 个源:")
            for st in streams:
                age = st.get("age_ms")
                self._mini_log(
                    f"  {st['name']}  {st.get('width')}x{st.get('height')} "
                    f"seq={st.get('seq')} pid={st.get('writer_pid')} "
                    f"age={'-' if age is None else round(age, 1)}ms")
            best = pick_active(streams)
            if best is not None:
                self._mini_log(f"自动选择: {best['name']}")
                if self._mini_svc is not None:
                    self._mini_svc.cfg["lkvm_name"] = str(best["name"])
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"自动发现失败: {e!r}")

    # ---------------- 接收端（另一台机发帧 -> 本机 LKVM 段） ----------------
    def _mini_bridge_start(self):
        import os
        import subprocess
        import sys
        if getattr(self, "_mini_bridge", None) is not None and \
                self._mini_bridge.poll() is None:
            self._mini_log("接收端已在运行")
            return
        cfg = self._mini_cfg()
        name = str(cfg.get("name") or cfg.get("lkvm_name")
                   or "LocalKVM_Frame_v1")
        listen = str(cfg.get("listen") or cfg.get("bridge_listen")
                     or "0.0.0.0:443")
        py = sys.executable
        if getattr(sys, "frozen", False):
            cand = os.path.join(os.getcwd(), ".venv", "Scripts", "python.exe")
            py = cand if os.path.exists(cand) else "python.exe"
        args = [py, "-X", "utf8", os.path.join("tools", "lkvm_net.py"),
                "recv", "--listen", listen, "--name", name]
        try:
            os.makedirs("logs", exist_ok=True)
            f = open("logs/lkvm_net.log", "ab", buffering=0)
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            self._mini_bridge = subprocess.Popen(
                args, cwd=os.getcwd(), stdout=f, stderr=subprocess.STDOUT,
                env=env)
            self._mini_bridge_log = f
            self._mini_log("接收端已启动: " + " ".join(args))
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"接收端启动失败: {e!r}")

    def _mini_bridge_stop(self):
        p = getattr(self, "_mini_bridge", None)
        if p is None:
            return
        try:
            p.terminate()
            try:
                p.wait(timeout=3)
            except Exception:                      # noqa: BLE001
                p.kill()
        except Exception:                          # noqa: BLE001
            pass
        self._mini_bridge = None
        try:
            self._mini_bridge_log.close()
        except Exception:                          # noqa: BLE001
            pass
        self._mini_log("接收端已停止")

    # ---------------- 写入端（本机抓窗口 -> 共享内存） ----------------
    def _mini_writer_start(self):
        """在**本机**启动 LKVM 写入端（抓游戏窗口）。

        游戏在另一台机器时，请在那台机器上跑同一个脚本。
        """
        import os
        import subprocess
        import sys
        if getattr(self, "_mini_writer", None) is not None:
            if self._mini_writer.poll() is None:
                self._mini_log("写入端已在运行")
                return
        cfg = self._mini_cfg()
        name = str(cfg.get("name") or "LocalKVM_Frame_v1")
        win = str(cfg.get("writer_window") or "")
        crop = str(cfg.get("writer_crop") or "")
        fps = int(float(cfg.get("writer_fps") or cfg.get("capture_fps")
                         or 30))
        py = sys.executable
        if getattr(sys, "frozen", False):
            cand = os.path.join(os.getcwd(), ".venv", "Scripts", "python.exe")
            py = cand if os.path.exists(cand) else "python.exe"
        src = str(cfg.get("writer_source") or "screen").lower()
        args = [py, "-X", "utf8", os.path.join("tools", "lkvm_writer.py"),
                "run",
                "--name", name, "--fps", str(fps),
                "--source", ("screen" if src == "screen" else "window"),
                "--window", win]
        if crop:
            args += ["--crop", crop]
        try:
            os.makedirs("logs", exist_ok=True)
            f = open("logs/lkvm_writer.log", "ab", buffering=0)
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            self._mini_writer = subprocess.Popen(
                args, cwd=os.getcwd(), stdout=f, stderr=subprocess.STDOUT,
                env=env)
            self._mini_writer_log = f
            self._mini_log("写入端已启动: " + " ".join(args))
        except Exception as e:                     # noqa: BLE001
            self._mini_log(f"写入端启动失败: {e!r}")

    def _mini_writer_stop(self):
        p = getattr(self, "_mini_writer", None)
        if p is None:
            return
        try:
            p.terminate()
            try:
                p.wait(timeout=3)
            except Exception:                      # noqa: BLE001
                p.kill()
        except Exception:                          # noqa: BLE001
            pass
        self._mini_writer = None
        try:
            self._mini_writer_log.close()
        except Exception:                          # noqa: BLE001
            pass
        self._mini_log("写入端已停止")

    # ---------------- 状态同步 ----------------
    def _mini_sync_guard(self):
        """app 轮询调用：页面还没建/没启动时安静跳过"""
        if not hasattr(self, "lbl_mini_info"):
            return
        self._mini_sync()

    def _mini_sync(self):
        svc = getattr(self, "_mini_svc", None)
        st = {}
        if svc is not None:
            try:
                st = svc.status()
            except Exception:                      # noqa: BLE001
                st = {}
        lines = []
        if st:
            state = str(st.get("state") or "")
            src = st.get("source") or {}
            lines += [
                f"状态 {state} · 本次命中 "
                f"{st.get('hits', 0)}/{st.get('frames', 0)}"
                f" · 接管 {st.get('sessions', 0)} 次",
                f"帧源 LKVM={src.get('name', '-')} "
                f"{'已连' if src.get('connected') else '未连'} "
                f"{src.get('frame') or '-'} "
                f"fps={src.get('fps', 0)} age={src.get('age_ms', -1)}ms",
            ]
        wp = getattr(self, "_mini_writer", None)
        alive = wp is not None and wp.poll() is None
        bp = getattr(self, "_mini_bridge", None)
        balive = bp is not None and bp.poll() is None
        ub = getattr(self, "_umb", None)
        if ub is not None:
            ust = ub.status()
            lines.append("执行端 " + str(ust.get("pointer") or "-")
                         + ("" if not ust.get("dry") else " · 演练模式")
                         + (f" · 已跳过 {ust['dry_drops']}"
                            if ust.get("dry_drops") else ""))
            lines.append(f"UM 桥接 {ust.get('state')} · 移动 "
                         f"{ust.get('moves')} · 点击 {ust.get('clicks')}"
                         f" · 接管 {ust.get('takeovers')}")
        lines.append("接收端 " + (f"运行中 pid={bp.pid}"
                                              if balive else "未启动")
                     + " · 写入端 "
                     + (f"运行中 pid={wp.pid}" if alive else "未启动"))
        if st.get("probe"):
            lines.append(f"探测: {st['probe']}")
        if st.get("err"):
            lines.append(f"错误: {st['err']}")
        if not lines:
            return
        try:
            self.lbl_mini_info.configure(text="\n".join(lines))
        except Exception:                          # noqa: BLE001
            pass
        if svc is not None and svc.running:
            try:
                self.lbl_mini.configure(text="运行中", fg=T.OK)
            except Exception:                      # noqa: BLE001
                pass
        try:
            self.after(600, self._mini_sync_guard)
        except Exception:                          # noqa: BLE001
            pass