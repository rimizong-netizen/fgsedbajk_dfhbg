"""kmbox 注入封装: 连接管理 + 按键原语 (异常保底抬键)

安全设计:
- hold() 用 try/finally 保证 key_up, Ctrl+C 中止也不会吞键
- close() 时 release_all() 兜底重放一次抬键
- 协议走明文 key_press: B<->盒子为 USB 网卡物理隔离链路, A 端不可见,
  加密无实际增益 -> 留 M5 议 (kmbox_universal 另有 enc_* 接口)
"""
import threading
import time

import os
import yaml
from kmbox_universal import AbsoluteMouseConfig, HidKey, KMBoxClient

# 鼠标"绝对坐标"的角落基准点 (与 kmbox_universal._target_delta_from_corner 对应)
_MOUSE_CORNERS = {"top_left": (0, 0), "top_right": (1, 0),
                  "bottom_left": (0, 1), "bottom_right": (1, 1)}


def absolute_mouse_cfg(dev: dict) -> AbsoluteMouseConfig:
    """按 device.yaml 算出绝对鼠标配置。

    ⚠ **分辨率必须等于真实桌面**: kmbox_universal 默认 2560x1440, 用它算
    "从角落挪到 (x,y)" 的偏移量 -> 1920x1080 桌面上 4 个角有 3 个会算错
    (挪过头被屏幕边缘裁掉) -> 鼠标点击落在别处 (键盘不受影响, 所以很难发现)。
    """
    km = dev.get("kmbox") or {}
    sz = (dev.get("capture") or {}).get("size") or [1920, 1080]
    return AbsoluteMouseConfig(
        screen_width=int(km.get("screen_w") or sz[0] or 1920),
        screen_height=int(km.get("screen_h") or sz[1] or 1080))


class Injector:
    def __init__(self, device_cfg: str = "config/device.yaml",
                 keybinds_cfg: str = "config/keybinds.yaml"):
        # KINGSMAN_DRY=1: 演练模式 —— 不连 KMBox, 所有发键/点击都空转。
        # 自动化测试/构建自检必须带它, 否则会在游戏里真的按出东西。
        self.dry = str(os.environ.get("KINGSMAN_DRY", "")).lower() in (
            "1", "true", "yes", "on")
        self._dry_logged = False
        if self.dry:
            print("[inject] 演练模式 (KINGSMAN_DRY=1): 不发任何键/鼠标事件")
        from core.devcfg import load as _load_devcfg
        _dev = _load_devcfg(device_cfg)     # device.yaml + device.local.yaml（本机真 IP）
        km = _dev["kmbox"]
        with open(keybinds_cfg, encoding="utf-8") as f:
            kb = yaml.safe_load(f)
        self.keys = {name: getattr(HidKey, code)
                     for name, code in kb.items() if isinstance(code, str)}
        uuid = km.get("uuid") or km["mac"]
        # 绝对鼠标: 分辨率喂真实桌面 (见 absolute_mouse_cfg 注释)
        _amc = absolute_mouse_cfg(_dev)
        self.screen_w, self.screen_h = _amc.screen_width, _amc.screen_height
        # 鼠标移动是**硬件动画**(move_duration_ms), 动画没跑完就点会点在半路上 ->
        #   自己控制: 移动 -> 等 settle -> 点击 (库里的 click_at 不做这个等待)
        self.mouse_settle = float(km.get("mouse_settle_ms", 200)) / 1000.0
        # 小步移动: 单次大位移会被截断; 步间连发也会被丢 -> 600px 一步 + 400ms 间隔
        self.mouse_step = int(km.get("mouse_step_px", 600) or 600)
        # 绝对定位守护（KMBOX 只有相对报文，追打必须防"目标跳变/越界"）
        self.screen_w = int(km.get("screen_w") or 1920)
        self.screen_h = int(km.get("screen_h") or 1080)
        self.abs_jump_guard_px = int(km.get("abs_jump_guard_px", 400) or 0)
        self.abs_auto_move = str(km.get("abs_auto_move", "true")).lower() in (
            "1", "true", "yes", "on")
        self.abs_auto_dur_ms = int(km.get("abs_auto_dur_ms", 60) or 60)
        self.abs_glide_ms = int(km.get("abs_glide_ms", 300) or 300)
        self.abs_sync_window_s = float(km.get("abs_sync_window_s", 4.0) or 4.0)
        self.abs_deadband_px = int(km.get("abs_deadband_px", 2) or 0)
        # 设备增益: 发 1px 实际走 gain px（默认 1.0；用 tools/calibrate_kmbox.py 实测）
        try:
            self.abs_gain = max(0.05, float(km.get("abs_gain", 1.0) or 1.0))
        except Exception:                          # noqa: BLE001
            self.abs_gain = 1.0
        # 每帧总位移上限（小步快跑: 60Hz x 48px = 2880px/s，足够跟形状；
        # 一次性发 8 条 1016px 会被盒子丢连发 -> 模型与真实光标分离）
        self.abs_max_px_per_frame = int(km.get("abs_max_px_per_frame", 48) or 0)
        self.abs_report_gap_ms = int(km.get("abs_report_gap_ms", 2) or 0)
        self._abs_synced_t = 0.0
        self.abs_snap_max_reports = int(km.get("abs_snap_max_reports", 8) or 8)
        # 单条报文的安全步长: KMBOX 固件会截断大位移，宁可多分几条也别"以为走了"
        # 设备实测: 单发 600px 精确，更大被截断；连发会被丢（<120ms 的第二发不生效）
        self.abs_step_px = max(16, int(km.get("abs_step_px")
                                       or km.get("mouse_step_px", 600) or 600))
        self.abs_pace_ms = max(0, int(km.get("abs_pace_ms", 150) or 0))
        # 撞角: 小步 + 短延时 + 累计够量（避免单包截断/吞包导致残差随机）
        self.abs_home_step_px = max(32, int(km.get("abs_home_step_px", 60) or 60))
        self.abs_home_total_px = max(500, int(km.get("abs_home_total_px", 2500) or 2500))
        self.abs_home_settle_ms = int(km.get("abs_home_settle_ms")
                                      or self.abs_pace_ms or 150)
        self._abs_send_t = 0.0
        self._guard_log_t = 0.0
        # 诊断计数（um_bridge 会读）
        self.abs_calls = 0
        self.abs_reports = 0
        self.abs_skips = 0
        self.abs_fail = 0
        self.abs_last = (0, 0)          # 最近一次目标
        self.abs_residual = (0, 0)      # 最近一次剩余未发完的差量
        self.abs_dist = (0, 0)          # 距目标还有多远（本帧上限截断后的余量）
        self.mouse_step_gap = float(km.get("mouse_step_gap_ms", 400) or 400)
        # 到位后的系统偏移补偿: 实测"撞角+分步"到位后光标稳定落在目标**左上 33px**
        self.mouse_off_x = int(km.get("mouse_off_x", 33) or 0)
        self.mouse_off_y = int(km.get("mouse_off_y", 33) or 0)
        # 绝对定位状态: 撞过一次角(定原点)后, 之后都用"从上一点相对移动"
        self._abs_xy = (0, 0)
        self._abs_ok = False
        # 绝对定位走哪条路: relative=只用最基础的相对移动命令(默认, 最保险)
        #                  auto=库的 move_to (靠盒子固件做动画, 有的盒子不认)
        self.abs_move = str(km.get("abs_move", "relative")).strip().lower()
        # auto_connect=False: 交给 connect() 显式连接, 失败能返回 False 而不是
        # 在构造函数里抛库异常 (KMBox 没上电时上层根本没法给可读提示)
        try:
            self.client = KMBoxClient(
                km["ip"], int(km["port"]), uuid,
                timeout=float(km.get("timeout_ms", 2000)) / 1000.0,
                auto_connect=False,
                absolute_mouse=_amc)
        except TypeError:          # 老版本库没有 auto_connect 参数
            self.client = KMBoxClient(
                km["ip"], int(km["port"]), uuid,
                timeout=float(km.get("timeout_ms", 2000)) / 1000.0,
                absolute_mouse=_amc)
        self._held: set = set()
        self._mouse_held: set = set()   # 按住的鼠标键（抬失败要重试）
        # ⚠ 必须是 RLock: click_at 持锁后还要调 abs_move_to (同线程再取一次锁)。
        # 用普通 Lock 会自我死锁 -> 整个注入子系统永久卡死 (自动重连/自动卖装必踩)。
        self._lk = threading.RLock()
        # ★ ACK 序号错位自愈 (2026-12-10 实机死因):
        #   KMBox 复位后序号从 0 重数, 我们还在 381 -> 每条都 Response mismatch ->
        #   上层"连续 5 次 ACK 失败"停机 -> 注入全停 -> 角色站桩被打死。
        #   这里把 mismatch 就地消化: 重新握手(序号归零), 并用 resync_serial 通知上层清零计数。
        self.resync_serial = 0         # 每成功自救一次 +1
        self.ack_mismatch_n = 0        # 累计错位次数 (诊断)
        self._resyncing = False
        self._install_ack_guard()
        self.last = None  # 最近按键 (name, t) — UI 按键记录

    def _install_ack_guard(self) -> None:
        """给底层客户端的 ACK 校验挂一层: 一旦 Response mismatch 就地 resync。

        只改实例属性, 不动 site-packages: 打包进 exe 的库文件保持原样。
        """
        cli = getattr(self, "client", None)
        if cli is None or getattr(cli, "_dsh_ack_guard", False):
            return
        orig = getattr(cli, "_recv_validate", None)
        if orig is None:
            return

        def _guarded(expected, *a, **kw):
            try:
                return orig(expected, *a, **kw)
            except Exception as e:                 # noqa: BLE001
                if "mismatch" in str(e).lower():
                    self._on_mismatch()
                raise

        try:
            cli._recv_validate = _guarded
            cli._dsh_ack_guard = True
            cli._dsh_recv_orig = orig
        except Exception:                          # noqa: BLE001
            pass

    def _rebuild_link(self) -> bool:
        """重建链路: 造新 socket -> 关旧 -> 换上 -> 重新握手。

        重要: kmbox_universal 的 connect() 只重置序号+发 CONNECT，**不会自建 socket**；
        所以必须先按它自己的 _socket_factory() 造一个新 socket，绝不能把 _sock 置 None
        (否则后续 sendto(None) -> AttributeError, 注入直接中断)。
        """
        import socket as _socket
        import time as _t
        cli = getattr(self, "client", None)
        if cli is None:
            return False
        fac = getattr(cli, "_socket_factory", None)
        new = None
        try:
            new = fac() if callable(fac) else _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        except Exception as e:                 # noqa: BLE001
            print(f"[inject] 重建 socket 失败: {e!r}")
        if new is not None:
            try:
                new.settimeout(float(getattr(cli, "timeout", 2.0) or 2.0))
            except Exception:                  # noqa: BLE001
                pass
        old = getattr(cli, "_sock", None)
        try:
            if old is not None:
                old.close()
        except Exception:                      # noqa: BLE001
            pass
        try:
            cli.close()                        # 停 monitor 等(若实现里有)
        except Exception:                      # noqa: BLE001
            pass
        if new is None:
            return False                       # 保留旧引用(虽已关) 也好过留 None
        cli._sock = new
        _t.sleep(0.05)
        try:
            cli.connect()                      # 重置 index=0 + 发 CONNECT
            return True
        except Exception as e:                 # noqa: BLE001
            print(f"[inject] 重连失败: {e!r}")
            return False

    def _on_mismatch(self) -> None:
        """序号错位自救: 重建链路; 失败走指数退避, 冷却期内不再狂重连。"""
        import time as _t
        if getattr(self, "_resyncing", False):
            return
        now = _t.monotonic()
        if now < float(getattr(self, "_reconnect_block_until", 0.0) or 0.0):
            return                             # 冷却中: 等盒子恢复, 别把设备打爆
        self._resyncing = True
        try:
            self.ack_mismatch_n = int(getattr(self, "ack_mismatch_n", 0)) + 1
            if self._rebuild_link():
                self._reconnect_wait = 0.0
                self._reconnect_block_until = 0.0
                self.resync_serial = int(getattr(self, "resync_serial", 0)) + 1
                print(f"[inject] 序号错位 -> 已重建链路 "
                      f"(第 {self.ack_mismatch_n} 次, serial={self.resync_serial})")
            else:
                _w = float(getattr(self, "_reconnect_wait", 0.0) or 0.0)
                _w = min(8.0, max(1.0, _w * 2.0 if _w else 1.0))
                self._reconnect_wait = _w
                self._reconnect_block_until = now + _w
                if self.ack_mismatch_n in (5, 10) or self.ack_mismatch_n % 10 == 0:
                    print(f"[inject] 序号错位累计 {self.ack_mismatch_n} 次, 重建失败 -> "
                          f"冷却 {_w:.0f}s 后重试 (检查 KMBox 是否被其它程序占用/掉线)")
        finally:
            self._resyncing = False

    def _dry_ok(self) -> bool:
        """演练模式统一出口: 打一次日志然后当成成功"""
        # getattr: 测试会用 Injector.__new__ 绕过 __init__ 造对象, 那时没有 dry 字段
        if not getattr(self, "dry", False):
            return False
        if not getattr(self, "_dry_logged", False):
            print("[inject] 演练模式: 跳过 KMBox 连接/发键")
            self._dry_logged = True
        return True

    def connect(self) -> bool:
        if self._dry_ok():
            return True
        with self._lk:
            try:
                ok = bool(self.client.connect())
            except Exception as e:  # noqa: BLE001
                print(f"[inject] kmbox 连接失败: {e!r} "
                      f"(检查盒子电源/网线/IP/端口)")
                return False
        if ok:
            # ★ 只做"轻量解卡"：有残留才发 1~3 个报文；
            #   不再在这里跑 hard_release_all（20 个报文会插到桥接第一条 move 前面，
            #   把 home_cursor 的 ACK 编号顶乱，表现为"初始定位失效"）
            try:
                self._unstuck_cheap()
            except Exception as e:                 # noqa: BLE001
                print(f"[inject] 轻量解卡异常（忽略）: {e!r}")
        return ok

    def _key(self, name: str):
        """按键名 -> HidKey; 未知键打一条明确的提示并返回 None

        2026-11-23: 界面上用户会直接填 `9` / `a` / `f9`, 而这里要的是 NUM9/A/F9。
        以前直接 self.keys[name] -> KeyError, 线程里被 catch 掉 -> 表现为
        "设置好了没生效"。现在先归一化, 认不出就明确报可用清单。
        """
        # ★ 顺序很重要: **动作名优先** (keybinds.yaml 的 attack/jump/left/pickup…)。
        # V198 把归一化放在前面, "attack" 被 keynames 判成"认不出" -> 所有攻击全部
        # 发不出去 (日志只打一次 `按键 'attack' 认不出`), 表现为"开始挂机后不攻击"。
        if name in self.keys:
            return self.keys[name]
        try:
            from core.keynames import validate
        except Exception:  # noqa: BLE001
            return self.keys.get(name)
        canon, ok, msg = validate(name)
        if not ok:
            if not getattr(self, "_badkey_logged", set()).__contains__(str(name)):
                self._badkey_logged = getattr(self, "_badkey_logged", set())
                self._badkey_logged.add(str(name))
                print(f"[inject] {msg}")
            return None
        k = self.keys.get(canon)
        if k is not None:
            return k
        # keybinds.yaml 只登记了"动作名"(attack/pickup/...), 用户手填的游戏技能键
        # (NUM9/A/F9) 不在里面 -> 直接查 HidKey 全表, 否则会静默失效。
        try:
            from kmbox_universal import HidKey
            k = getattr(HidKey, canon, None)
        except Exception:  # noqa: BLE001
            k = None
        if k is None:
            print(f"[inject] 按键 {name!r} 归一化为 {canon}, 但 HidKey 里没有它 "
                  f"(换一个键名, 或看 keynames.hint 的可用清单)")
        return k

    def tap(self, name: str, hold_ms: float) -> bool:
        key = self._key(name)          # 先校验键名 (dry 也一样), 未知键直接 False
        if key is None:
            return False
        if self._dry_ok():
            return True
        with self._lk:
            ok = self.client.key_press(key,
                                       duration_ms=max(20, int(hold_ms)))
        self.last = (name, time.time())
        if not ok:
            print(f"[inject] tap {name} ACK 失败")
        return bool(ok)

    def hold(self, name: str, ms: float) -> bool:
        key = self._key(name)
        if key is None:
            return False
        if self._dry_ok():
            return True
        with self._lk:
            ok = self.client.key_down(key)
            if ok:
                self._held.add(name)
        if not ok:
            print(f"[inject] key_down {name} ACK 失败")
            return False
        self.last = (name, time.time())
        try:
            time.sleep(ms / 1000.0)     # 睡眠不持锁 -> 期间攻击线程可发 tap
        finally:
            with self._lk:
                ok_up = bool(self.client.key_up(key))
                if ok_up:
                    self._held.discard(name)
                else:
                    # 抬键 ACK 失败 = 物理键可能还按着 -> **留在 _held**,
                    # 让 release_all/close 再抬一次 (否则角色会一直朝某方向走)
                    print(f"[inject] key_up {name} ACK 失败 (留待 release_all 重试)")
        return True

    # ---- 对话框/登录流程用 (掉线重连 第1步) ----
    def press_enter(self, ms: int = 90) -> bool:
        if self._dry_ok():
            return True
        """回车确认。不在游戏键位表里, 直接用 HidKey.ENTER。

        为什么优先用回车而不是点鼠标: 回车不需要坐标换算(点鼠标要"画面坐标->桌面
        坐标", 依赖采集卡分辨率与桌面一致 + 窗口不缩放), 少一个会错位的环节。
        """
        with self._lk:
            ok = self.client.key_press(HidKey.ENTER,
                                       duration_ms=max(20, int(ms)))
        if ok:
            self.last = ("enter", time.time())
        else:
            print("[inject] enter ACK 失败")
        return bool(ok)

    # ---------------- 裸发送（不等 ACK） ----------------
    def resync(self, reason: str = "") -> bool:
        """协议错位自救：排空残留应答 + 重新握手（同一线程内调用）"""
        with self._lk:
            try:
                self._drain_sock()
            except Exception:                      # noqa: BLE001
                pass
            if self._rebuild_link():
                self.resync_serial = int(getattr(self, "resync_serial", 0)) + 1
                print(f"[inject] 已 resync{(' (' + reason + ')') if reason else ''} "
                      f"(serial={self.resync_serial})")
                return True
            return False

    def _drain_sock(self) -> None:
        """非阻塞读空 socket 里的残留应答（防止旧包污染下一次校验）"""
        try:
            sock = getattr(self.client, "_sock", None)
            if sock is None:
                return
            old = None
            try:
                old = sock.gettimeout()
                sock.setblocking(False)
                while True:
                    try:
                        sock.recvfrom(65535)
                    except Exception:                  # noqa: BLE001
                        break
            finally:
                if old is not None:
                    sock.settimeout(old)
        except Exception:                              # noqa: BLE001
            pass

    def _resync_box(self) -> bool:
        """序号错乱/超时后自愈：排空残留 + 重新握手"""
        try:
            self._drain_sock()
            self.client.connect()
            self.resync_serial = int(getattr(self, "resync_serial", 0)) + 1
            return True
        except Exception as e:                         # noqa: BLE001
            print(f"[inject] 盒子重连失败: {e}")
            return False

    def _fire(self, cmd: int, dx: int, dy: int, dur: int = None) -> bool:
        """裸发送：只发不等 ACK

        没有内部字段的实现（测试桩/其它客户端）自动退回公共 API。
        """
        c = self.client
        if not all(hasattr(c, a) for a in ("_next_head", "_mouse", "_sock", "_server")):
            try:
                return bool(c.move_auto(int(dx), int(dy), int(dur or 60))
                            if dur is not None else c.move(int(dx), int(dy)))
            except Exception:                          # noqa: BLE001
                return False
        try:
            head = c._next_head(cmd) if dur is None else c._next_head(cmd, int(dur))
            c._mouse.x = int(dx)
            c._mouse.y = int(dy)
            payload = c._mouse.to_bytes()
            c._sock.sendto(head.to_bytes() + payload, c._server)
            c._mouse.reset_motion()
            return True
        except Exception as e:                         # noqa: BLE001
            print(f"[inject] 裸发送失败: {e}")
            return False

    def _fire_move(self, dx: int, dy: int) -> bool:
        from kmbox_universal import commands as _cmd
        return self._fire(_cmd.CMD_MOUSE_MOVE, dx, dy)

    def _fire_auto(self, dx: int, dy: int, dur: int) -> bool:
        from kmbox_universal import commands as _cmd
        return self._fire(_cmd.CMD_MOUSE_AUTOMOVE, dx, dy, int(dur))

    def _auto_dur(self, dx: int, dy: int) -> int:
        base = int(getattr(self, "abs_auto_dur_ms", 60) or 60)
        return max(30, min(120, base + int(max(abs(dx), abs(dy)) / 120)))

    def home_cursor(self) -> bool:
        """撞角归零：两段短时长 move_auto 把光标顶到 (0,0)。

        实测: 裸 move 连发会被固件吞；move_auto(30~60ms) 3/3 精确且肉眼瞬移。
        所以先推 X 再推 Y，靠屏幕边缘裁掉多余位移。
        """
        if self._dry_ok():
            return True
        for _try in range(2):
            ok = self._home_cursor_once(_try + 1)
            if ok:
                return True
        print("[inject] home_cursor 两次都失败（盒子应答错位？先跑 tools\\unstick_mouse.py）")
        return False

    def _home_cursor_once(self, attempt: int) -> bool:
        with self._lk:
            try:
                self._hc_t0 = time.monotonic()
                # ★ 撞角前必须先把鼠标掩码清掉：mask_x/mask_y 开着时
                #   move/move_auto 会被固件直接屏蔽（鼠标原地不动，但 _abs_xy 照记）
                _m0 = int(getattr(self.client, "_mask_flag", 0) or 0)
                try:
                    self._unmask_all_locked(force=True)
                    self._drain_sock()
                except Exception as e:             # noqa: BLE001
                    print(f"[inject] 撞角前解掩码异常: {e!r}")
                _m1 = int(getattr(self.client, "_mask_flag", 0) or 0)
                if _m1:
                    print(f"[inject] ⚠ 掩码未清干净 mask_flag={_m1:#x}（原 {_m0:#x}）"
                          f" -> resync 后重试")
                    try:
                        self.client.connect()
                        self._unmask_all_locked(force=True)
                        self._drain_sock()
                        _m1 = int(getattr(self.client, "_mask_flag", 0) or 0)
                    except Exception as e:         # noqa: BLE001
                        print(f"[inject] resync 后解掩码仍失败: {e!r}")
                if _m1:
                    print(f"[inject] ❌ 掩码清不掉（mask_flag={_m1:#x}），撞角无效；"
                          f"请到「过测谎」页点「解除卡键」后重试")
                    return False
                w = int(getattr(self, "screen_w", 1920) or 1920)
                h = int(getattr(self, "screen_h", 1080) or 1080)
                gain = max(0.05, float(getattr(self, "abs_gain", 1.0) or 1.0))
                dur = max(60, min(400, int(getattr(self, "abs_glide_ms", 300) or 300)))
                self._drain_sock()
                ok = False
                if getattr(self, "abs_auto_move", True):
                    ok = self._fire_auto(int(-(w + 80) / gain), 0, dur)
                    if ok:
                        time.sleep(dur / 1000.0 + 0.04)
                        ok = self._fire_auto(0, int(-(h + 80) / gain), dur)
                        if ok:
                            time.sleep(dur / 1000.0 + 0.04)
                if not ok:
                    # 兜底：分块裸 move（间隔 >=abs_pace_ms，单包 <=300px）
                    step = 300
                    gap = max(0.20, int(getattr(self, "abs_pace_ms", 250)) / 1000.0)
                    need = (w + 80) + (h + 80)
                    n = int(need / (step * gain)) + 3
                    for _ in range(max(2, n)):
                        self._fire_move(-step, -step)
                        time.sleep(gap)
                self._abs_xy = (0, 0)
                self._abs_ok = True
                self._abs_synced_t = time.monotonic()
                self._abs_send_t = time.monotonic()
                self._need_glide = True        # 首跳用滑行时长（用户要滑过去，不要闪现）
                dt = 0.0
                try:
                    dt = (time.monotonic() - float(getattr(self, "_hc_t0", time.monotonic()))) * 1000
                except Exception:                  # noqa: BLE001
                    pass
                print(f"[inject] home_cursor 归零成功: 方式={'auto' if ok else 'fallback'} "
                      f"第{attempt}次 {dt:.0f}ms")
                return True
            except Exception as e:                     # noqa: BLE001
                print(f"[inject] home_cursor 第 {attempt} 次异常: {e}")
                try:
                    self._drain_sock()
                except Exception:                      # noqa: BLE001
                    pass
                return False

    def _move_steps(self, dx: int, dy: int) -> None:
        """按 mouse_step_px 分步相对移动 (单发大位移会被截断; 连发会被丢)。"""
        _step = max(8, int(self.mouse_step))
        _gap = max(0.0, float(self.mouse_step_gap)) / 1000.0
        rx, ry = int(dx), int(dy)
        while rx or ry:
            sx = max(-_step, min(_step, rx))
            sy = max(-_step, min(_step, ry))
            self.client.move(sx, sy)
            rx -= sx
            ry -= sy
            if rx or ry:
                time.sleep(_gap)

    def _guard_log(self, msg: str) -> None:
        """守护日志限流（每 2 秒最多一条）"""
        import time as _t
        now = _t.monotonic()
        if now - getattr(self, "_guard_log_t", 0.0) < 2.0:
            return
        self._guard_log_t = now
        print(f"[inject] {msg}")

    def abs_snap(self, x: int, y: int, wait_settle: bool = False) -> bool:
        """快速绝对定位（相对追打 + 短时长 move_auto）。

        顺序: 越界校验 -> 死区 -> jump_guard(窗口 abs_sync_window_s) ->
              短时长 move_auto(30~120ms) / 兜底分块 move(>=200ms,<=300px/包)
              -> 立刻按 sent*gain 累加 _abs_xy

        wait_settle=True 时（首跳）会等 dur+40ms 让动画落稳；连续跟随时不等，
        避免把跟随帧率拖垮。
        """
        if self._dry_ok():
            return True
        tx = int(x) + int(self.mouse_off_x)
        ty = int(y) + int(self.mouse_off_y)
        sw = int(getattr(self, "screen_w", 1920) or 1920)
        sh = int(getattr(self, "screen_h", 1080) or 1080)
        if not (0 <= tx < sw and 0 <= ty < sh):
            self._guard_log(f"abs_snap 目标越界 ({tx},{ty}) 屏幕 {sw}x{sh} -> 丢弃"
                            f"（检查 um_bridge.panel_box 是否标定）")
            return False
        self._last_settle_ms = 0
        ok = self._abs_snap_locked(tx, ty, wait_settle)
        if ok and self._last_settle_ms:
            time.sleep(self._last_settle_ms / 1000.0)     # 锁外等待，避免阻塞 click
        return ok

    def _abs_snap_locked(self, tx: int, ty: int, wait_settle: bool) -> bool:
        with self._lk:
            try:
                if not getattr(self, "_abs_ok", False):
                    if not self.home_cursor():
                        return False
                gain = max(0.05, float(getattr(self, "abs_gain", 1.0) or 1.0))
                dx = tx - self._abs_xy[0]
                dy = ty - self._abs_xy[1]

                _tr = str(os.environ.get("KINGSMAN_ABS_TRACE", "")).lower() in ("1", "true", "yes")
                if _tr:
                    print(f"[abs] 目标({tx},{ty}) 原点基准={self._abs_xy} 差量=({dx},{dy})")
                guard = int(getattr(self, "abs_jump_guard_px", 400) or 0)
                win = float(getattr(self, "abs_sync_window_s", 4.0) or 4.0)
                fresh = (time.monotonic() - getattr(self, "_abs_synced_t", 0.0)) < win
                if guard > 0 and not fresh and (abs(dx) > guard or abs(dy) > guard):
                    self._guard_log(f"abs_snap 跳变过大 dx={dx} dy={dy}"
                                    f"（guard={guard}px）-> 重定原点")
                    if not self.home_cursor():
                        return False
                    dx = tx - self._abs_xy[0]
                    dy = ty - self._abs_xy[1]

                deadband = int(getattr(self, "abs_deadband_px", 2) or 0)
                self.abs_calls = getattr(self, "abs_calls", 0) + 1
                self.abs_last = (tx, ty)
                if abs(dx) <= deadband and abs(dy) <= deadband:
                    self.abs_skips = getattr(self, "abs_skips", 0) + 1
                    self.abs_residual = (0, 0)
                    return True

                if getattr(self, "_need_glide", False) or wait_settle:
                    dur = max(60, min(400, int(getattr(self, "abs_glide_ms", 300) or 300)))
                    self._need_glide = False
                else:
                    dur = int(getattr(self, "abs_track_dur_ms", 18) or 18)
                    dur = max(6, min(60, dur + int(max(abs(dx), abs(dy)) / 400)))
                use_auto = bool(getattr(self, "abs_auto_move", True))

                if use_auto:
                    if not self._fire_auto(int(round(dx / gain)),
                                           int(round(dy / gain)), dur):
                        use_auto = False

                if use_auto:
                    sent_x = int(round(dx / gain))
                    sent_y = int(round(dy / gain))
                    n = 1
                    # ★ 等固件把这一帧动画走完再记账：不等的话下一帧会叠在动画上，
                    #   位移会累积成"越跟越偏"，最终光标满屏乱飞
                    if bool(getattr(self, "abs_wait_anim", True)):
                        time.sleep(dur / 1000.0 + 0.004)
                    if _tr:
                        print(f"[abs]   auto 发送 ({sent_x},{sent_y}) dur={dur}")
                else:
                    # 兜底：分块裸 move，严格间隔与单包上限
                    step = 300
                    pace = max(0.20, int(getattr(self, "abs_pace_ms", 250)) / 1000.0)
                    _m = max(abs(dx), abs(dy))
                    if _m > 1200:
                        dx = int(round(dx * 1200 / _m))
                        dy = int(round(dy * 1200 / _m))
                    sent_x = sent_y = n = 0
                    rx, ry = int(dx), int(dy)
                    while (rx or ry) and n < 4:
                        sx = max(-step, min(step, int(round(rx / gain))))
                        sy = max(-step, min(step, int(round(ry / gain))))
                        if not sx and not sy:
                            break
                        self._fire_move(sx, sy)
                        n += 1
                        rx -= int(round(sx * gain))
                        ry -= int(round(sy * gain))
                        sent_x += int(round(sx * gain))
                        sent_y += int(round(sy * gain))
                        if (rx or ry) and n < 4:
                            time.sleep(pace)

                self._abs_xy = (self._abs_xy[0] + int(round(sent_x * gain)),
                                self._abs_xy[1] + int(round(sent_y * gain)))
                self._abs_send_t = time.monotonic()
                self.abs_reports = getattr(self, "abs_reports", 0) + max(1, n)
                self.abs_residual = (int(round(tx - self._abs_xy[0])),
                                     int(round(ty - self._abs_xy[1])))
                self.abs_dist = self.abs_residual
                self._last_settle_ms = (dur + 40) if wait_settle else 0
                return True
            except Exception as e:                     # noqa: BLE001
                self.abs_fail = getattr(self, "abs_fail", 0) + 1
                print(f"[inject] abs_snap 异常: {e}")
                return False

    def abs_move_to(self, x: int, y: int) -> bool:
        """把光标移到 (x,y)。

        流程: **整个登录流程只撞角一次** (home_cursor 定原点); 之后每次点击都是
        "从上一个已知位置相对移动过去" —— 不重复撞角 (重复撞角 = 光标一直乱飞
        + 每次白花 1.2s)。

        abs_move=auto 时改走固件 move_to (个别盒子支持; 默认 relative 最保险)。
        """
        tx = int(x) + int(self.mouse_off_x)
        ty = int(y) + int(self.mouse_off_y)
        with self._lk:
            try:
                if self.abs_move == "auto":
                    _ok = bool(self.client.move_to(tx, ty))
                    self._abs_xy = (tx, ty)
                    self._abs_ok = bool(_ok)
                    if not _ok:
                        self.abs_fail += 1
                        self._guard_log(f"move_to({tx},{ty}) 返回失败 -> 本帧用相对兜底")
                else:
                    if not getattr(self, "_abs_ok", False):
                        # 没有已知原点 -> **先撞角定原点** (RLock 可重入 ✓)
                        # 旧代码把**绝对目标当成相对位移** -> 光标落到 cursor+(x,y),
                        # 且 _abs_xy 被记成 (tx,ty) -> 之后每次点击都带这个固定偏差
                        # (实测: 自动卖装/任务点击点歪)。撞角失败就别乱动。
                        if not self.home_cursor():
                            print("[inject] abs_move_to: 撞角定原点失败, 放弃移动")
                            return False
                    dx, dy = tx - self._abs_xy[0], ty - self._abs_xy[1]
                    self._move_steps(dx, dy)
                    self._abs_xy = (tx, ty)
                # move_to 是固件绝对定位：不需要 wait_settle，否则 700ms 会把跟随压到 1.4Hz
                if self.mouse_settle > 0 and self.abs_move != "auto":
                    time.sleep(self.mouse_settle)
                return True
            except Exception as e:  # noqa: BLE001
                print(f"[inject] abs_move_to 异常: {e}")
                # ⚠ 不清 _abs_ok: 清掉 -> 下次点击又撞一次角 = 光标又"乱飞"
                return False

    def move_rel(self, dx: int, dy: int) -> bool:
        """相对移动 (闭环修正用): 走最基础的 CMD_MOUSE_MOVE。"""
        with self._lk:
            try:
                return bool(self.client.move(int(dx), int(dy)))
            except Exception as e:  # noqa: BLE001
                print(f"[inject] move_rel 异常: {e}")
                return False

    # ------------------------------------------------------------ 鼠标按键（真实抬放）
    def mouse_down(self, button: str = "left") -> bool:
        """真实按下鼠标键（异常先排空残留 ACK 再重试 1 次）"""
        with self._lk:
            for i in range(2):
                try:
                    ok = bool(self.client.button(button, True))
                except Exception as e:             # noqa: BLE001
                    if i:
                        print(f"[inject] mouse_down {button} 失败: {e}")
                    ok = False
                if ok:
                    self._mouse_held.add(str(button))
                    return True
            return False

    def mouse_up(self, button: str = "left", retries: int = 2) -> bool:
        """真实抬键：异常先排空残留 ACK 再重试（最多 2 次，避免洪泛）"""
        name = str(button)
        last = None
        for i in range(max(1, int(retries))):
            try:
                with self._lk:
                    ok = bool(self.client.button(name, False))
            except Exception as e:                 # noqa: BLE001
                last = e
                ok = False
                time.sleep(0.03)
            if ok:
                self._mouse_held.discard(name)
                return True
            time.sleep(0.02)
        if last is not None:
            print(f"[inject] mouse_up {name} 失败（已排空重试）：{last}")
        self._mouse_held.add(name)
        return False

    _MASK_BITS = (("mask_left", 0x01), ("mask_right", 0x02), ("mask_middle", 0x04),
                  ("mask_side1", 0x08), ("mask_side2", 0x10), ("mask_wheel", 0x20),
                  ("mask_x", 0x40), ("mask_y", 0x80))

    def unmask_all(self, force: bool = False) -> bool:
        """清掉盒子鼠标屏蔽位；force=True 时**忽略本地缓存**，8 个掩码全发一遍"""
        with self._lk:
            return self._unmask_all_locked(force)

    def _unmask_all_locked(self, force: bool = False) -> bool:
        try:
            flag = int(getattr(self.client, "_mask_flag", 0) or 0)
        except Exception:                          # noqa: BLE001
            flag = 0xFF
        if force:
            flag = 0xFF                            # 全清（本地缓存可能是过期的 0）
        if not flag:
            return True
        ok_any = False
        for nm, bit in self._MASK_BITS:
            if not (flag & bit):
                continue
            fn = getattr(self.client, nm, None)
            if not callable(fn):
                continue
            try:
                if fn(False):
                    ok_any = True
            except Exception:                      # noqa: BLE001
                pass
        return ok_any

    def isdown(self, button: str = "left"):
        """查当前按键状态（真机排查用，持锁防止与移动/发键交错）"""
        with self._lk:
            return self._isdown_locked(button)

    def _isdown_locked(self, button: str = "left"):
        fn = getattr(self.client, f"isdown_{button}", None)
        try:
            return bool(fn()) if callable(fn) else None
        except Exception:                          # noqa: BLE001
            return None

    def _preclick_clean(self) -> None:
        """点击前清状态：**只有真有残状态才发报文**（0 报文是最优解）"""
        try:
            flag = int(getattr(self.client, "_mask_flag", 0) or 0)
        except Exception:                          # noqa: BLE001
            flag = 0
        held = getattr(self, "_mouse_held", set())
        if not flag and not held:
            return
        try:
            self.unmask_all()
        except Exception:                          # noqa: BLE001
            pass
        if "left" in held:
            self.mouse_up("left")

    def click_here(self, button: str = "left", ms: int = 60) -> bool:
        """在**光标当前位置**点击 (闭环已把光标挪到位, 这里不能再移动)。"""
        self._preclick_clean()                      # 防"左键卡在按下"导致点不动
        with self._lk:
            try:
                ok = self.client.click(button, max(20, int(ms)))
            except Exception as e:  # noqa: BLE001
                print(f"[inject] click_here 异常: {e}")
                ok = False
        if ok:
            self.last = ("click", time.time())
        else:
            print("[inject] click_here ACK 失败")
        return bool(ok)

    def click_at(self, x: float, y: float, button: str = "left",
                 ms: int = 60) -> bool:
        """绝对坐标点击 (采集卡画面坐标 = A 端桌面坐标)。

        用来自动重连的鼠标步骤: 点【确定】/点【连接】/点大区·频道·角色格子。
        自己走 定位 -> 等硬件动画跑完 -> 点击 (库里的 click_at 直接发完移动就点,
        而且用的是固件动画命令 -> 实测点了没反应)。
        """
        self._preclick_clean()
        with self._lk:
            try:
                self.abs_move_to(int(x), int(y))
                ok = self.client.click(button, max(20, int(ms)))
            except Exception as e:  # noqa: BLE001
                print(f"[inject] click_at 异常: {e}")
                ok = False
        if ok:
            self.last = ("click", time.time())
        else:
            print("[inject] click_at ACK 失败")
        return bool(ok)

    def type_text(self, text: str, delay_ms: int = 80) -> bool:
        """键盘打字 (登录账号/密码用)。密码经 kmbox 发出, 不落日志。"""
        if not text:
            return True
        with self._lk:
            ok = bool(self.client.type_text(str(text), delay_ms=int(delay_ms)))
        if not ok:
            print("[inject] type_text ACK 失败")
        return ok

    def press_esc(self, ms: int = 60) -> bool:
        """按一次 ESC（测谎结算弹窗用它消除，避免鼠标点击被卡键影响）"""
        with self._lk:
            try:
                ok = bool(self.client.key_press(HidKey.ESCAPE, duration_ms=max(20, int(ms))))
            except Exception as e:                 # noqa: BLE001
                print(f"[inject] press_esc 异常: {e}")
                ok = False
        if ok:
            self.last = ("esc", time.time())
        else:
            print("[inject] press_esc ACK 失败")
        return ok

    def press_tab(self, ms: int = 60) -> bool:
        """TAB (登录界面在账号/密码框之间切换)"""
        with self._lk:
            ok = self.client.key_press(HidKey.TAB, duration_ms=max(20, int(ms)))
        if ok:
            self.last = ("tab", time.time())
        return bool(ok)

    def press_dir(self, dirn: str, ms: int = 60) -> bool:
        """按一下方向键 (登录后的大区/频道/角色选择用)。

        走**游戏键位表**的 left/right/up/down (config/keybinds.yaml) —— 登录菜单和游戏里
        用的是同一组方向键, 以后改键位也会自动跟着变。
        """
        k = self.keys.get(str(dirn).strip().lower())
        if k is None:
            return False
        with self._lk:
            ok = self.client.key_press(k, duration_ms=max(20, int(ms)))
        if ok:
            self.last = (f"dir:{dirn}", time.time())
        else:
            print(f"[inject] {dirn} ACK 失败")
        return bool(ok)

    def key_down(self, name: str) -> bool:
        """M7a: 非阻塞按下 (组合技用, 如方向按住+跳tap; 调用方须配对 key_up)"""
        key = self._key(name)
        if key is None:
            return False
        with self._lk:
            ok = bool(self.client.key_down(key))
            if ok:
                self._held.add(name)
        if ok:
            self.last = (name, time.time())
        else:
            print(f"[inject] key_down {name} ACK 失败")
        return ok

    def key_up(self, name: str) -> bool:
        key = self._key(name)
        if key is None:
            self._held.discard(name)      # 未知键: 至少别让它留在"按住"集合里
            return False
        with self._lk:
            ok = bool(self.client.key_up(key))
            if ok:
                self._held.discard(name)
        if not ok:
            # 抬键 ACK 失败 = 物理键可能仍按住 -> 留在 _held, release_all/close 重试
            print(f"[inject] key_up {name} ACK 失败 (留待 release_all 重试)")
        return ok

    _SAFE_KEYS = ("left", "right", "up", "down", "jump", "attack", "pickup",
                  "up_key", "down_key", "pot", "buff", "pet")

    def _unstuck_cheap(self) -> None:
        """轻量解卡：只在真有残留时动手（1~3 个报文，不改 ACK 节奏）"""
        cli = getattr(self, "client", None)
        if cli is None or self._dry_ok():
            return
        done = []
        try:
            flag = int(getattr(cli, "_mask_flag", 0) or 0)
        except Exception:                          # noqa: BLE001
            flag = 0
        if not flag and not getattr(self, "_mouse_held", set()):
            return                                 # 干净：一个报文都不发
        with self._lk:
            for btn in ("left", "right"):
                try:
                    if bool(getattr(cli, f"isdown_{btn}", lambda: False)()):
                        cli.button(btn, False)
                        done.append(f"up:{btn}")
                except Exception:                  # noqa: BLE001
                    pass
            if flag:
                for nm, bit in self._MASK_BITS:
                    if not (flag & bit):
                        continue
                    fn = getattr(cli, nm, None)
                    if callable(fn):
                        try:
                            fn(False)
                            done.append(nm)
                        except Exception:          # noqa: BLE001
                            pass
        if done:
            print(f"[inject] 轻量解卡: {done}")

    def hard_release_all(self, *, quiet: bool = False) -> dict:
        """硬释放：抬鼠标键 + 清鼠标/键盘掩码 + 对常用键补抬（幂等）

        实机"启动后鼠标点不动"就是上一会话在盒子上留下的按下态/掩码。
        这里做一次性清理：~15 个报文，之后所有常规路径仍是 0 报文快路径。
        """
        out = {"mouse_up": [], "mask": 0, "key_up": 0, "errors": []}
        if self._dry_ok():
            return out
        cli = getattr(self, "client", None)
        if cli is None:
            if not quiet:
                print("[inject] 硬释放跳过：client 未连接")
            return out
        # ★ 必须与发键/移动同一把锁：否则这些命令会把 ACK 编号插队，
        #   导致 home_cursor 之后第一条 abs_snap 编号对不上（初始定位失效）
        self._lk.acquire()
        try:
            res = self._hard_release_locked(out, cli, quiet)
            # ★ 一条都没成功 = 连接已错位（ACK 对不上），resync 后重试一次
            if not res.get("mouse_up") and not res.get("mask") and not res.get("key_up"):
                print(f"[inject] ⚠ 硬释放全部失败（errors={res.get('errors')[:3]}）"
                      f" -> resync 后重试一次")
                try:
                    self._drain_sock()
                    self.client.connect()
                except Exception as e:             # noqa: BLE001
                    print(f"[inject] resync 失败: {e!r}")
                out2 = {"mouse_up": [], "mask": 0, "key_up": 0, "errors": []}
                res = self._hard_release_locked(out2, cli, quiet)
            if res.get("errors"):
                print(f"[inject] 硬释放异常明细（前3）: {res['errors'][:3]}")
            try:
                res["mask_flag"] = int(getattr(cli, "_mask_flag", 0) or 0)
            except Exception:                      # noqa: BLE001
                res["mask_flag"] = -1
            return res
        finally:
            self._lk.release()

    def _hard_release_locked(self, out, cli, quiet: bool) -> dict:

        def _try(fn, *a, **k):
            try:
                return bool(fn(*a, **k))
            except Exception as e:                 # noqa: BLE001
                out["errors"].append(f"{getattr(fn, '__name__', '?')}: {e!r}")
                return False

        # 鼠标键：左/右/中 各抬一次（不管账本怎么说）
        for btn in ("left", "right", "middle"):
            if _try(cli.button, btn, False):
                out["mouse_up"].append(btn)
                self._mouse_held.discard(btn)
        # 鼠标掩码：全部清（不看 _mask_flag，那是我们自己的缓存，可能已经过期）
        for nm, _bit in self._MASK_BITS:
            fn = getattr(cli, nm, None)
            if callable(fn) and _try(fn, False):
                out["mask"] += 1
        # 键盘掩码：常用键逐个 unmask（接口是 unmask_keyboard(key)）
        umk = getattr(cli, "unmask_keyboard", None)
        if callable(umk):
            for name in self._SAFE_KEYS:
                k = self.keys.get(name)
                if k is None:
                    continue
                if _try(umk, k):
                    out["mask"] += 1
        # 键盘：对常用键补一次 key_up（盒子可能还按着）
        for name in self._SAFE_KEYS:
            k = self.keys.get(name)
            if k is None:
                continue
            if _try(cli.key_up, k):
                out["key_up"] += 1
                self._held.discard(name)
        # 收尾：排掉可能多出来的应答，并重新握手，把 盒子/本端 index 对齐
        try:
            self._drain_sock()
            self.client.connect()
            out["resynced"] = True
        except Exception as e:                     # noqa: BLE001
            out["errors"].append(f"resync: {e!r}")
        if not quiet:
            print(f"[inject] 硬释放完成: 鼠标键 {out['mouse_up']} / 掩码 {out['mask']} 项 "
                  f"/ 键盘补抬 {out['key_up']} 个 / 重握手={'OK' if out.get('resynced') else 'FAIL'}"
                  + (f" / 异常 {out['errors'][:2]}" if out["errors"] else ""))
        return out

    def release_all(self) -> None:
        if self._dry_ok():
            return True
        # ★ 只处理实际存在的状态（没按下、没置位 -> 一个报文都不发）
        try:
            held = list(getattr(self, "_mouse_held", set()))
            try:
                flag = int(getattr(self.client, "_mask_flag", 0) or 0)
            except Exception:                      # noqa: BLE001
                flag = 0
            for btn in held:
                self.mouse_up(btn, retries=2)
            if flag:
                self.unmask_all()
        except Exception:                          # noqa: BLE001
            pass
        """抬起所有按住的键。逐键容错: 一个超时不能连累其它键 (否则退出后
        角色会一直朝某个方向跑 —— 物理键还按着, 程序已经没了)。"""
        with self._lk:
            for _ in range(3):
                if not self._held:
                    break
                for name in list(self._held):
                    try:
                        _k = self.keys.get(name)
                        if _k is None:
                            try:
                                from core.keynames import normalize
                                _k = self.keys.get(normalize(name))
                            except Exception:  # noqa: BLE001
                                _k = None
                        if _k is None:
                            self._held.discard(name)   # 认不出的键不可能真按着
                            continue
                        ok = bool(self.client.key_up(_k))
                        if ok:
                            self._held.discard(name)
                        else:
                            # ACK 失败 -> 物理键可能还按着 -> 不许从账本里删,
                            # 留给下一轮重试 (否则角色会一直朝某个方向走)
                            print(f"[inject] key_up {name} ACK 失败, 保留在 _held 重试")
                    except Exception as e:  # noqa: BLE001
                        print(f"[inject] 抬键 {name} 失败(重试中): {e!r}")
            if self._held:
                print(f"[inject] ⚠ 仍有键没抬起来: {sorted(self._held)} "
                      f"— 请手动按一下对应键")

    def close(self) -> None:
        try:
            self.release_all()
        except Exception as e:  # noqa: BLE001
            print(f"[inject] release_all 异常: {e!r}")
        finally:
            try:
                self.client.close()
            except Exception as e:  # noqa: BLE001
                print(f"[inject] client.close 异常: {e!r}")
