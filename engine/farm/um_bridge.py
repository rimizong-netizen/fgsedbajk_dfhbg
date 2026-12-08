"""UM「挂机脚本明文桥接」执行端（TCP NDJSON 服务端）

实测协议（2026-11-29 用 UM v1.2.3 抓到的真实报文，见 docs/diag 与 logs/um_bridge_lines.log）：

    下行(UM -> 脚本):
      {"id":1,"op":"ping"}
      {"op":"start","game_type":"shapes","phase":"ACTIVE","ttl_ms":2000,
       "mouse_mode":"absolute","release_all":true,"id":2}
      {"op":"move_px","x":417,"y":258,"width":750,"height":500,"noreply":true}
      {"op":"end","game_type":"shapes","phase":"IDLE","reason":"shm_writer_stopped","id":3}
    上行(脚本 -> UM):
      {"id":<同 id>,"ok":true,"hid_connected":true,"mouse_mode":"absolute"}

要点:
  · **UM 是客户端**（它主动 create_connection 到 脚本 监听的口子），所以本模块是 TCP 服务端
  · `move_px` 的 (x,y) 是**面板内坐标**，width/height 是面板尺寸；执行端要用 panel_box
    把面板坐标换算到整屏绝对坐标，再交给 KMBOX
  · `start/end` 用来做"接管/让位"（挂机期间暂停本脚本的键鼠，避免打架）
"""
from __future__ import annotations

import json
import socket
import threading
import time

ACK_DEFAULTS = {"ok": True, "hid_connected": True, "mouse_mode": "absolute"}


class InjectorPointer:
    """把 core.injector.Injector 包成桥接需要的"指针"

    · absolute_frame(x, y) -> injector.abs_snap(x, y)
      （KMBOX 只有相对报文，abs_snap 内部是"相对追打"；越界/跳变过大一律拒绝，不退化成相对位移）
    · click_at / click_here  -> injector 同名方法
    · mouse_down / mouse_up  -> injector 有就调用，没有就退化成 click/release_all
    · release_all            -> injector.release_all()
    """

    def __init__(self, inj):
        self.inj = inj

    # ---- 信息 ----
    def describe(self) -> str:
        inj = self.inj
        if inj is None:
            return "未接入"
        tip = "dry" if getattr(inj, "dry", False) else "live"
        try:
            box = (getattr(inj, "km", None) or {})
            ip = ""
            if isinstance(box, dict):
                ip = str(box.get("ip") or "")
            if not ip:
                ip = str(getattr(inj, "ip", "") or "")
        except Exception:                          # noqa: BLE001
            ip = ""
        return f"Injector({tip}{' ' + ip if ip else ''})"

    # ---- 原点同步 ----
    def resync(self) -> bool:
        """把光标真的撞到角落、清掉跟踪原点（每次接管开始调一次）"""
        fn = getattr(self.inj, "home_cursor", None)
        if fn is None:
            return False
        try:
            return bool(fn())
        except Exception:                          # noqa: BLE001
            return False

    # ---- 动作 ----
    def absolute_frame(self, x, y, fast: bool = True):
        if not hasattr(self.inj, "abs_snap"):
            raise RuntimeError("injector 没有 abs_snap")
        sw = int(getattr(self.inj, "screen_w", 1920) or 1920)
        sh = int(getattr(self.inj, "screen_h", 1080) or 1080)
        ix, iy = int(round(x)), int(round(y))
        if not (0 <= ix < sw and 0 <= iy < sh):
            raise RuntimeError(f"目标越界 ({ix},{iy}) 超出屏幕 {sw}x{sh}")
        # ★ 固件绝对定位优先：不依赖原点，也就没有"撞角没到位 -> 整场偏移"
        if str(getattr(self.inj, "abs_move", "relative")).lower() == "auto":
            move_to = getattr(self.inj, "abs_move_to", None)
            if callable(move_to) and move_to(ix, iy):
                return
        if not self.inj.abs_snap(ix, iy):
            raise RuntimeError("abs_snap 失败")

    def move_frame(self, dx, dy):
        self.inj.move_rel(int(round(dx)), int(round(dy)))

    def click_at(self, x, y, button="left"):
        fn = getattr(self.inj, "click_at", None)
        if fn is None:
            self.click_here(button=button)
            return
        fn(float(x), float(y), button=button)

    def click_here(self, button="left"):
        fn = getattr(self.inj, "click_here", None)
        if fn is not None:
            fn(button=button)

    def mouse_down(self, button="left"):
        fn = getattr(self.inj, "mouse_down", None)
        if fn is not None:
            fn(button=button)
            return
        # 没有按下/抬起 API: 用一次极短点击代替（KMBOX 侧仍会产生按下+抬起）
        self.click_here(button=button)

    def mouse_up(self, button="left"):
        fn = getattr(self.inj, "mouse_up", None)
        if fn is not None:
            try:
                fn(button=button)
                return
            except Exception:                      # noqa: BLE001
                pass
        # 兜底：解掩码 + 裸发抬起（只 release_all 抬的是键盘，鼠标键会卡住）
        try:
            self.inj.unmask_all()
        except Exception:                          # noqa: BLE001
            pass
        cli = getattr(self.inj, "client", None)
        if cli is not None:
            try:
                cli.button(button, False)
                return
            except Exception:                      # noqa: BLE001
                pass
        self.release_all()

    def press_esc(self, ms: int = 60) -> bool:
        """按 ESC（走 injector.press_esc；没有就退化成 key_press）"""
        fn = getattr(self.inj, "press_esc", None)
        if callable(fn):
            try:
                return bool(fn(ms))
            except Exception:                      # noqa: BLE001
                pass
        cli = getattr(self.inj, "client", None)
        key = getattr(self.inj, "keys", {}) or {}
        try:
            from kmbox_universal import HidKey as _HK
            return bool(cli.key_press(_HK.ESCAPE, duration_ms=ms))
        except Exception:                          # noqa: BLE001
            return False

    def release_all(self):
        fn = getattr(self.inj, "release_all", None)
        if fn is not None:
            fn()


class UmBridgeServer:
    def __init__(self, cfg: dict | None = None, *, log=print, pointer=None,
                 holds=None, panel_box=None, dry: bool = False, frame_fn=None,
                 confirm_cfg: dict | None = None):
        c = dict(cfg or {})
        self.listen = str(c.get("listen") or "0.0.0.0:24910")
        self.panel_box = list(panel_box or c.get("panel_box") or [0, 0, 0, 0])
        self.dry = bool(dry or c.get("dry"))
        self.log = log
        self.pointer = pointer
        self.holds = holds
        self._srv = None
        self._th = None
        self._stop = threading.Event()
        self._conns = []
        self._lock = threading.Lock()
        self.state = "idle"          # idle | listening | connected
        self.takeover = False
        self.stats = {"moves": 0, "clicks": 0, "hb": 0, "pings": 0,
                      "takeovers": 0, "ends": 0, "unknown": 0}
        self.last_msg = ""
        self.last_error = ""
        self.dry_drops = 0            # 因 dry/未接入而被跳过的动作次数
        self.drops = 0                # 下发被拒绝/失败的动作次数（越界、异常）
        self.cfg = dict(c or {})       # 原始配置（resync_on_start 等开关）
        self.frame_fn = frame_fn       # () -> 最新采集帧（用于结算确认检测）
        self.confirm_cfg = dict(confirm_cfg or c or {})   # 默认就用 um_bridge 段配置
        try:
            _sc = list(c.get("screen") or [1920, 1080])
            self.screen_w, self.screen_h = int(_sc[0]), int(_sc[1])
        except Exception:                          # noqa: BLE001
            self.screen_w, self.screen_h = 1920, 1080
        self.panel_fit = str(c.get("panel_fit") or "stretch").strip().lower()
        self._map_logged = False
        self._move_log_n = 0
        self._follow_n = 0
        self._follow_t0 = 0.0
        self._synced_for_move = False
        self._um_clicked = False       # 本次接管 UM 是否已经点过（防重复点确认）
        self._confirmer = None         # farm.auto_confirm.AutoConfirmer
        self._sync_pending = False
        self._last_target = (0, 0)
        self._last_jump = 0.0
        self.pointer_name = "未接入"
        self._frames = 0

    # ------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        host, _, port = self.listen.rpartition(":")
        host = host or "0.0.0.0"
        try:
            port = int(port or 24910)
        except ValueError:
            self.last_error = f"listen 端口不合法: {self.listen}"
            return False
        try:
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            s.listen(4)
            s.settimeout(0.5)
        except OSError as e:
            self.last_error = f"绑定 {host}:{port} 失败: {e}"
            self.log(f"[umb] {self.last_error}")
            return False
        self._srv = s
        self._stop.clear()
        self._th = threading.Thread(target=self._accept_loop, name="um-bridge",
                                    daemon=True)
        self._th.start()
        self.state = "listening"
        try:
            _pb = [float(v) for v in (self.panel_box + [0, 0, 0, 0])[:4]]
        except Exception:                          # noqa: BLE001
            _pb = [0.0, 0.0, 0.0, 0.0]
        if _pb[2] <= 40 or _pb[3] <= 40:
            self.log("[umb] ⚠ panel_box 未标定（0,0,0,0）：UM 的面板坐标会被"
                     "按 1:1 当屏幕坐标发出去 -> 鼠标会乱飞。"
                     "请在「UM 桥接」页把游戏画面区域坐标填进 um_bridge.panel_box")
        self.pointer_name = (self.pointer.describe()
                             if hasattr(self.pointer, "describe")
                             else ("已接入" if self.pointer is not None else "未接入"))
        if self.dry:
            self.log("[umb] 执行端: **演练模式 dry=True**（只记录，不动鼠标；"
                     "把 um_bridge.dry 设为 false）")
        elif self.pointer is None:
            self.log("[umb] ⚠ 执行端: 未接入 KMBOX（pointer=None）——只会打 (dry) 日志，"
                     "鼠标不会动。请先启动挂机（复用其 KMBOX）或检查 device.yaml")
        else:
            self.log(f"[umb] 执行端: {self.pointer_name}（实时下发）")
        self.log(f"[umb] 桥接执行端已监听 {host}:{port} "
                 f"（UM 里把『桥接地址与端口』指到这里）")
        return True

    def stop(self):
        self._stop.set()
        for c in list(self._conns):
            try:
                c.close()
            except Exception:                      # noqa: BLE001
                pass
        self._conns.clear()
        try:
            if self._srv is not None:
                self._srv.close()
        except Exception:                          # noqa: BLE001
            pass
        self._srv = None
        th = self._th
        if th is not None and th.is_alive():
            th.join(timeout=2.0)
        self._th = None
        self.state = "idle"
        if self.takeover:
            self._release()
        self.log("[umb] 桥接执行端已停止")

    # ------------------------------------------------------------ 接受连接
    def _accept_loop(self):
        assert self._srv is not None
        while not self._stop.is_set():
            try:
                conn, peer = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(1.0)
            self._conns.append(conn)
            self.state = "connected"
            self.log(f"[umb] UM 已连接 ({peer[0]}:{peer[1]})")
            threading.Thread(target=self._reader, args=(conn,),
                             name="um-bridge-conn", daemon=True).start()

    def _reader(self, conn):
        buf = b""
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    txt = line.decode("utf-8", "ignore").strip()
                    if txt:
                        self._handle(conn, txt)
        finally:
            try:
                conn.close()
            except Exception:                      # noqa: BLE001
                pass
            if conn in self._conns:
                self._conns.remove(conn)
            if not self._conns and not self._stop.is_set():
                self.state = "listening"
                self.log("[umb] UM 断开，等待重连")
            if self.takeover:
                self._release()

    # ------------------------------------------------------------ 报文处理
    def _handle(self, conn, txt: str):
        self.last_msg = txt[:300]
        try:
            obj = json.loads(txt)
        except Exception:                          # noqa: BLE001
            self.stats["unknown"] += 1
            return
        if not isinstance(obj, dict):
            return
        op = str(obj.get("op") or "").lower()
        rid = obj.get("id")
        if op == "ping":
            self.stats["pings"] += 1
            self._ack(conn, rid)
            return
        if op == "start":
            self.stats["takeovers"] += 1
            self.takeover = True
            self._sync_pending = True
            self._synced_for_move = False
            self._um_clicked = False
            self.log(f"[umb] 接管开始 game={obj.get('game_type')} "
                     f"phase={obj.get('phase')} ttl={obj.get('ttl_ms')}ms "
                     f"mouse_mode={obj.get('mouse_mode')}")
            self._pause_farm()
            self._ack(conn, rid)
            return
        if op == "end":
            self.stats["ends"] += 1
            self.log(f"[umb] 接管结束 reason={obj.get('reason')}")
            self._release_buttons_only()
            self._auto_confirm()
            self._resume_farm()
            self._ack(conn, rid)
            return
        if op in ("move_px", "move"):
            self._move(obj)
            if not obj.get("noreply"):
                self._ack(conn, rid)
            return
        if op in ("click", "mouse_click"):
            self._um_clicked = True
            self._click(obj)
            if not obj.get("noreply"):
                self._ack(conn, rid)
            return
        if op in ("mouse_down", "down"):
            self._mouse_button(obj, down=True)
            self._ack(conn, rid)
            return
        if op in ("mouse_up", "up"):
            self._mouse_button(obj, down=False)
            self._ack(conn, rid)
            return
        if op in ("release_all", "release"):
            self._pointer_release()
            self._ack(conn, rid)
            return
        if op in ("hb", "heartbeat"):
            self.stats["hb"] += 1
            self._ack(conn, rid)
            return
        self.stats["unknown"] += 1
        self.log(f"[umb] 未识别的 op={op!r}: {txt[:200]}")
        self._ack(conn, rid)

    def _ack(self, conn, rid):
        if rid is None:
            return
        try:
            payload = dict(ACK_DEFAULTS)
            payload["id"] = rid
            payload["mouse_mode"] = "absolute"
            conn.sendall((json.dumps(payload, separators=(",", ":"))
                          + "\n").encode())
        except Exception:                          # noqa: BLE001
            pass

    # ------------------------------------------------------------ dry 判定
    def _skip_dry(self, what: str, detail: str = "") -> bool:
        """dry 或未接入指针时跳过动作；返回 True 表示已跳过（并已计数/打日志）"""
        if not (self.dry or self.pointer is None):
            return False
        self.dry_drops += 1
        n = self.dry_drops
        if n == 1 or n % 200 == 0:
            why = "dry=True" if self.dry else "pointer=None"
            self.log(f"[umb] (dry) {what}{(' ' + detail) if detail else ''} "
                     f"· 原因={why} · 已跳过 {n} 次")
        return True

    # ------------------------------------------------------------ 坐标换算
    def to_screen(self, x, y, width, height):
        """面板坐标 -> 屏幕绝对坐标。

        panel_box 已标定 = 面板在屏幕上的矩形（px,py,pw,ph）。
        未标定 **不能 1:1 直传**（UM 的面板坐标只有 0..width，直传会让光标永远
        在左上角那一小块里徘徊）——按"面板 = 整屏"处理，并按面板尺寸做缩放。
        """
        px, py, pw, ph = [float(v) for v in (self.panel_box + [0, 0, 0, 0])[:4]]
        try:
            mx = max(1.0, float(width))
            my = max(1.0, float(height))
        except (TypeError, ValueError):
            return float(x), float(y)
        if pw <= 40 or ph <= 40:
            # 未标定 -> 面板就当整屏（这是 UM 面板的默认语义：整帧缩放显示）
            px, py = 0.0, 0.0
            pw, ph = float(self.screen_w), float(self.screen_h)
            if not self._map_logged:
                self._map_logged = True
                self.log(f"[umb] 坐标映射: 面板 {mx:.0f}x{my:.0f} -> 屏幕 "
                         f"{pw:.0f}x{ph:.0f} ({self.panel_fit}) · "
                         f"panel_box 未标定，按整屏处理")
        if self.panel_fit in ("letterbox", "contain"):
            # 面板里等比显示整帧（UM 保持纵横比时会有黑边）:
            # 用 panel_box 的纵横比当作真实画面比例，去 contain 到面板 (mx x my)
            fa = (pw / ph) if ph else 1.0
            pa = mx / my if my else 1.0
            if pa > fa:                       # 面板更宽 -> 左右黑边
                dh = my
                dw = my * fa
                bx = (mx - dw) / 2.0
                by = 0.0
            else:                             # 面板更高 -> 上下黑边
                dw = mx
                dh = mx / fa if fa else my
                bx = 0.0
                by = (my - dh) / 2.0
            return px + (float(x) - bx) * (pw / max(1.0, dw)), \
                py + (float(y) - by) * (ph / max(1.0, dh))
        # stretch（默认）: 面板像素 -> 屏幕像素 直接按比例放大
        return px + float(x) * (pw / mx), py + float(y) * (ph / my)

    def _move(self, obj):
        try:
            x = float(obj.get("x", obj.get("dx", 0)))
            y = float(obj.get("y", obj.get("dy", 0)))
        except (TypeError, ValueError):
            return
        w = obj.get("width") or obj.get("w") or 0
        h = obj.get("height") or obj.get("h") or 0
        ax, ay = self.to_screen(x, y, w, h) if w and h else (x, y)
        # 坐标跳变检测（说明坐标空间/缩放变了）
        _jump = max(abs(ax - self._last_target[0]), abs(ay - self._last_target[1]))
        if self._follow_n and _jump > 200:
            self._last_jump = _jump
            if _jump - self._last_jump >= 0:
                pass
        self._last_target = (ax, ay)
        if self._move_log_n < 3 and not self.dry:
            self._move_log_n += 1
            self.log(f"[umb] move 面板({x:.0f},{y:.0f})/{w:.0f}x{h:.0f} "
                     f"-> 屏幕({ax:.0f},{ay:.0f})")
        # ---- 追踪 CSV（与 UM session json / 游戏机 km_trace.log 同表对比）----
        try:
            import datetime as _dt
            _p = getattr(self, "_trace_path", None)
            if _p is None:
                import os as _os
                _os.makedirs("logs", exist_ok=True)
                _p = self._trace_path = _os.path.join(
                    "logs",
                    "umb_trace_%s.csv" % _dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
                with open(_p, "w", encoding="utf-8") as _f:
                    _f.write("iso,panel_x,panel_y,panel_w,panel_h,screen_x,screen_y,dry\n")
            with open(_p, "a", encoding="utf-8") as _f:
                _f.write("%s,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%d\n" % (
                    _dt.datetime.now().isoformat(timespec="milliseconds"),
                    x, y, w, h, ax, ay, 1 if self.dry else 0))
        except Exception:
            pass
        self.stats["moves"] += 1
        if self._skip_dry("move", f"面板({x:.0f},{y:.0f}) -> 屏幕({ax:.0f},{ay:.0f})"):
            return
        # 本次接管的第一条 move: 先确认挂机已完全停住, 再撞角归零
        # (start/WARNING 阶段撞角没用: 到真正控鼠时可能隔几秒, 光标已被挪走)
        if not getattr(self, "_synced_for_move", False):
            self._synced_for_move = True
            self._resync_origin("first_move")
            try:
                self.holds.pause("um_bridge") if self.holds is not None else None
            except Exception:                      # noqa: BLE001
                pass
        self._follow_n += 1
        try:
            fn = getattr(self.pointer, "absolute_frame", None)
            if fn is not None:
                fn(ax, ay)
            else:
                self.pointer.move_frame(int(round(ax)), int(round(ay)))
        except Exception as e:                     # noqa: BLE001
            self.last_error = f"move 失败: {e!r}"
            self.drops += 1
            _t = time.monotonic()
            if _t - getattr(self, "_move_err_t", 0.0) > 1.0:
                self._move_err_t = _t
                self.log(f"[umb] move 丢弃 #{self.drops}: {self.last_error}")

        # ---- 1Hz 跟随汇总（与 UM 的 follow_count / screen_point 对照）----
        _now = time.monotonic()
        if self._follow_t0 == 0.0:
            self._follow_t0 = _now
        elif _now - self._follow_t0 >= 1.0:
            _dt = _now - self._follow_t0
            _n = self._follow_n - getattr(self, "_follow_n_prev", 0)
            self._follow_n_prev = self._follow_n
            self._follow_t0 = _now
            inj = getattr(self.pointer, "inj", None)
            _r = getattr(inj, "abs_reports", 0)
            _sk = getattr(inj, "abs_skips", 0)
            _fa = getattr(inj, "abs_fail", 0)
            _res = getattr(inj, "abs_residual", (0, 0))
            _xy = getattr(inj, "_abs_xy", (0, 0))
            _dist = getattr(inj, "abs_dist", (0, 0))
            self.log(f"[umb] 跟随 {_n / _dt:.1f}Hz 目标屏幕({ax:.0f},{ay:.0f}) "
                     f"跟踪位({_xy[0]},{_xy[1]}) 距离({_dist[0]},{_dist[1]}) "
                     f"报文={_r} 死区跳过={_sk} 失败={_fa} 丢弃={self.drops}")

    def _click(self, obj):
        self.stats["clicks"] += 1
        if self._skip_dry("click", f"({obj.get('x')},{obj.get('y')})"):
            return
        button = str(obj.get("button") or "left")
        try:
            x, y = obj.get("x"), obj.get("y")
            if x is not None and y is not None:
                ax, ay = self.to_screen(float(x), float(y),
                                        obj.get("width") or 0,
                                        obj.get("height") or 0)
                fn = getattr(self.pointer, "click_at", None)
                if fn is not None:
                    fn(ax, ay, button=button)
                    return
            fn2 = getattr(self.pointer, "click_here", None)
            if fn2 is not None:
                fn2(button=button)
        except Exception as e:                     # noqa: BLE001
            self.last_error = f"click 失败: {e!r}"

    def _mouse_button(self, obj, down: bool):
        if self._skip_dry("mouse_down" if down else "mouse_up",
                          str(obj.get("button") or "left")):
            return
        name = "down" if down else "up"
        try:
            fn = getattr(self.pointer, f"mouse_{name}", None)
            if fn is not None:
                fn(button=str(obj.get("button") or "left"))
        except Exception as e:                     # noqa: BLE001
            self.last_error = f"mouse_{name} 失败: {e!r}"

    def _pointer_release(self):
        if self.pointer is None:
            return
        for attr in ("release_all", "release"):
            fn = getattr(self.pointer, attr, None)
            if fn is not None:
                try:
                    fn()
                except Exception:                  # noqa: BLE001
                    pass
                break

    # ------------------------------------------------------------ 挂机让位
    def _resync_origin(self, reason: str = "takeover") -> None:
        """接管开始 -> 重新撞角定原点（避免沿用旧回合的 _abs_xy 造成整体偏移）"""
        if self.dry or self.pointer is None:
            return
        _cfg = getattr(self, "cfg", None) or {}
        if not bool(_cfg.get("resync_on_start", True)):
            return
        # 固件 move_to 是绝对坐标：不需要原点，跳过撞角（省 700ms 且更稳）
        _inj = getattr(self.pointer, "inj", None)
        if str(getattr(_inj, "abs_move", "relative")).lower() == "auto":
            self.log(f"[umb] 原点同步({reason}): 跳过（abs_move=auto，固件 move_to 绝对定位）")
            return
        fn = getattr(self.pointer, "resync", None)
        if fn is None:
            return
        import time as _t
        for _try in range(2):
            t0 = _t.monotonic()
            try:
                ok = bool(fn())
            except Exception as e:                 # noqa: BLE001
                ok = False
                self.log(f"[umb] 原点同步异常（第{_try + 1}次）: {e!r}")
            dt = (_t.monotonic() - t0) * 1000
            if ok:
                self.log(f"[umb] 原点同步({reason}): OK（第{_try + 1}次，{dt:.0f}ms，"
                         f"resync_on_start={bool(_cfg.get('resync_on_start', True))}）")
                return
            self.log(f"[umb] 原点同步({reason}): 失败（第{_try + 1}次，{dt:.0f}ms）"
                     f"，重试前先排空残留应答")
            try:
                self.pointer.inj._drain_sock()
            except Exception:                      # noqa: BLE001
                pass

    def _pause_farm(self):
        if self.holds is not None:
            try:
                self.holds.pause("um_bridge")
            except Exception:                      # noqa: BLE001
                pass

    def _release_buttons_only(self) -> None:
        """释放按住的键并**硬清残留**（鼠标按下态/掩码/键盘按住）

        UM 发过 mouse_down、或上一会话崩在按下态时，盒子会一直按住左键 ->
        我们的确认点击与手动点击都失效（实机"启动后鼠标点不动"）。
        这里改走 Injector.hard_release_all()，一次性清干净。
        """
        self.takeover = False
        try:
            self._pointer_release()
        except Exception:                          # noqa: BLE001
            pass
        inj = getattr(self.pointer, "inj", None)
        hard = getattr(inj, "hard_release_all", None)
        if callable(hard):
            try:
                r = hard()
                self.log(f"[umb] 接管结束硬释放: 鼠标键 {r.get('mouse_up')} / "
                         f"掩码 {r.get('mask')} 项 / 键盘补抬 {r.get('key_up')} 个"
                         f" / dry={getattr(inj, 'dry', None)}"
                         f" / client={'有' if getattr(inj, 'client', None) is not None else '无'}"
                         f" / keys={len(getattr(inj, 'keys', {}) or {})}"
                         f" / mask_flag={r.get('mask_flag')}")
            except Exception as e:                 # noqa: BLE001
                self.last_error = f"_release_buttons_only hard: {e!r}"
            return
        # 兜底：没有 hard_release_all 就逐项来
        up = getattr(self.pointer, "mouse_up", None)
        um = getattr(self.pointer, "unmask_all", None)
        for fn, kw in ((up, {"button": "left"}), (up, {"button": "right"}), (um, {})):
            if fn is None:
                continue
            try:
                fn(**kw)
            except Exception as e:                 # noqa: BLE001
                self.last_error = f"_release_buttons_only: {e!r}"

    def _resume_farm(self):
        if self.holds is not None:
            try:
                self.holds.resume("um_bridge")
            except Exception:                      # noqa: BLE001
                pass

    def _release(self):
        self._release_buttons_only()
        self._resume_farm()

    def _obtain_frame(self):
        """取一帧：优先 frame_fn（挂机采集），拿不到就用 LKVM 共享内存（UM 会话帧）

        挂机暂停/让渡时会 release 采集卡 -> frame_fn 返回 None，
        结算确认就永远看不到画面（表现为"最高分 0.000 / 没按 ESC"）。
        """
        f = None
        if self.frame_fn is not None:
            try:
                f = self.frame_fn()
            except Exception:                      # noqa: BLE001
                f = None
        if f is not None:
            return f
        if not bool(self.confirm_cfg.get("confirm_use_shm", True)):
            return None
        try:
            if getattr(self, "_shm_src", None) is None:
                from core.lkvm import LkvmFrameSource
                name = str(self.confirm_cfg.get("confirm_shm_name") or "LocalKVM_Frame_v1")
                src = LkvmFrameSource(name, fps=30.0, log=lambda m: None)
                if not src.start():
                    self._shm_src = False
                    return None
                src.acquire("um_confirm")
                self._shm_src = src
                self.log(f"[confirm] 帧源兜底: 已接入 LKVM 共享内存 {name}")
            if self._shm_src is False:
                return None
            _r = self._shm_src.latest()            # -> (frame, seq, t_seq)
            fr = _r[0] if isinstance(_r, tuple) else _r
            if fr is not None and getattr(fr, "shape", (0, 0))[0] > 0:
                return fr
        except Exception as e:                     # noqa: BLE001
            self._shm_src = False
            self.log(f"[confirm] LKVM 兜底帧源不可用: {e!r}")
        return None

    def _auto_confirm(self):
        """结算弹窗自动点【确认】：检测 -> abs_snap -> 单击 -> 复检重试"""
        try:
            from farm.auto_confirm import AutoConfirmer
        except Exception as e:                     # noqa: BLE001
            self.log(f"[confirm] 模块导入失败: {e!r}")
            return
        if self.frame_fn is None:
            self.log("[confirm] 没有帧源（frame_fn=None）-> 跳过自动确认")
            return
        if self.pointer is None or getattr(self, "dry", False):
            self.log("[confirm] 未接入指针/dry -> 跳过自动确认")
            return
        try:
            if self._confirmer is None:
                self._confirmer = AutoConfirmer(self.confirm_cfg, log=self.log)
            conf = self._confirmer
            if not conf.enabled:
                return
            if self._um_clicked:
                self.log("[confirm] 本次接管 UM 已点过 -> 跳过兜底检测")
                return
            # 先确保有原点（撞角过就不用重撞）
            r = conf.run(
                get_frame=self._obtain_frame,
                pointer=self.pointer,
                to_screen=lambda cx, cy: self.to_screen(cx, cy,
                                                        self.panel_box[2] if len(self.panel_box) > 2 else 0,
                                                        self.panel_box[3] if len(self.panel_box) > 3 else 0),
                um_clicked=self._um_clicked,
            )
            try:
                rr = conf._hard_release(self.pointer)
            except Exception:                      # noqa: BLE001
                pass
            st = self.stats
            _acted = bool(r.get("clicked") or r.get("escaped"))
            st["confirm_clicked"] = int(st.get("confirm_clicked", 0)) + (1 if _acted else 0)
            st["confirm_skip"] = int(st.get("confirm_skip", 0)) + (0 if _acted else 1)
            self.log(f"[confirm] 结果 action={getattr(self._confirmer, 'action', '?')} "
                     f"clicked={r.get('clicked')} escaped={r.get('escaped')} reason={r.get('reason')} "
                     f"score={r.get('score')} tries={r.get('tries')}")
        except Exception as e:                     # noqa: BLE001
            self.log(f"[confirm] 自动确认异常（不影响恢复挂机）: {e!r}")

    # ------------------------------------------------------------ 状态
    def set_pointer(self, pointer, *, close_old: bool = True) -> None:
        """运行中切换执行连接（把"独立连接"换成挂机的那个，避免两个客户端抢盒子）"""
        old = self.pointer
        self.pointer = pointer
        self.pointer_name = getattr(pointer, "describe", lambda: "set")() if pointer else "none"
        self.log(f"[umb] 执行端已切换 -> {self.pointer_name}")
        if close_old and old is not None and old is not pointer:
            old_inj = getattr(old, "inj", None)
            new_inj = getattr(pointer, "inj", None) if pointer is not None else None
            if old_inj is not None and old_inj is not new_inj:
                try:
                    fn = getattr(old_inj, "close", None)
                    if callable(fn):
                        fn()
                        self.log("[umb] 已关闭旧的独立 KMBOX 连接")
                except Exception as e:             # noqa: BLE001
                    self.log(f"[umb] 关闭旧连接失败: {e!r}")

    def status(self) -> dict:
        st = dict(self.stats)
        st.update({
            "state": self.state,
            "listen": self.listen,
            "takeover": self.takeover,
            "conns": len(self._conns),
            "dry": self.dry,
            "pointer": self.pointer_name,
            "dry_drops": self.dry_drops,
            "drops": getattr(self, "drops", 0),
            "panel_box": self.panel_box,
            "last_msg": self.last_msg,
            "last_error": self.last_error,
        })
        return st
