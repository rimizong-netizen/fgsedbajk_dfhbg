# -*- coding: utf-8 -*-
import os
import sys
import time
"""Kingsman UI 主窗 (拆分后: 参数/路线/预览/页面 见对应 mixin)"""
from farm.supervisor import RestartPolicy
from ui.common import (APP_TITLE, COUNTER_KEYS, MapGate, Session, VERSION, _QueueWriter, filedialog, livecheck_tool, load_config, messagebox, os, preflight_tool, queue, sys, threading, time, tk, ttk, yaml)
from ui.pages_mini import MiniGamePageMixin
from ui.pages_lie import LiePageMixin
from ui.params import ParamsMixin
from ui.preview import PreviewMixin
from ui.pages import PagesMixin


from ui.pages_center import CenterPageMixin


from ui.pages_adv import AdvPageMixin
from ui.pages_combat import CombatPageMixin
from ui.pages_log import LogPageMixin
from ui.newmap_page import NewMapPageMixin
from ui.pages_mob import MobPageMixin
from ui.pages_monitor import MonitorPageMixin
from ui.pages_settings import SettingsPageMixin
from ui.pages_stats import StatsPageMixin


class KingsmanUI(ParamsMixin, PreviewMixin,
                 PagesMixin, CenterPageMixin, MonitorPageMixin, MobPageMixin,
                 CombatPageMixin, LogPageMixin, AdvPageMixin,
                 SettingsPageMixin, NewMapPageMixin, StatsPageMixin, MiniGamePageMixin,
                 LiePageMixin):
    MAX_LOG_LINES = 3000
    def __init__(self, q):
        self.q = q
        self.session = None
        self.worker = None
        self.tool_worker = None
        self.tool_busy = None
        try:
            self.cfg = load_config()
        except Exception as e:  # noqa: BLE001 — 坏配置不该让 windowed exe 静默退出
            messagebox.showerror(
                APP_TITLE,
                f"配置读取失败，程序无法启动：\n\n{e}\n\n"
                "文件：config/farm.yaml\n"
                "处理：把它改回正常 YAML（或从备份恢复）后重开。")
            raise SystemExit(2)
        # 会话看护策略 (异常结束自动重启): 配置在 farm.yaml 的 supervisor 段
        self.supervisor = RestartPolicy.from_cfg(self.cfg)
        # 全局热键: F1 开始/停止 (控制中心按钮文案一直写着 F1, 但其实没绑),
        # F5 保存参数。绑在 root 上, 任何页面都生效。
        # 注意: self.root 在下面才创建, 这里绑必然 AttributeError(被 except 吞掉),
        # 真正的绑定放在 _build_root 之后 (见下方), 否则 F1/F5 根本没生效。
        self._hotkeys_bound = False
        self._done_ack = True
        # 定时器 id: 关窗时先取消, 避免 destroy 时 Tcl 命令已被删过 (报
        # "can't delete Tcl command", 用户看起来像卡死/关不掉)
        self._pv_after = None
        self._pump_after = None
        self._poll_after = None
        self.preview_on = False
        self.preview_cap = None
        self.preview_own = False
        self.preview_dec = None
        self.preview_det = None
        self.preview_nt = None      # M6b 名牌检测器 (预览/挂机独立构建)
        self._pv_mobs = []
        self._pv_n = 0
        # 预览后台线程的状态 (原来只在 _pv_open 里建, 直接调 _pv_render 会 AttributeError)
        self._pvd_lock = threading.Lock()
        self._pvd_job = None
        self._pvd_djob = None        # 待算决策/名字的帧
        self._pvd_mobs = []
        self._pvd_stop = threading.Event()
        self._pv_dec_hit = None      # 后台算好的 {st, box, msc, name, bulb}
        self._pv_st = None
        self._pv_name = None        # 预览名牌命中缓存 (每3帧刷新)
        self._pv_geom = None        # (scale, ox, oy, frame) canvas<->帧坐标换算
        self._pv_geom_t = 0.0       # _pv_geom 的取帧时刻 (monotonic), 判画面新鲜度
        self._pick_active = False   # 名字框选模式 (1:1 大图弹窗)
        self._pick_frame = None     # 框选期间冻结的帧 (所见=所裁)
        self._pick_geom = None
        self._pick_a = None
        self._pick_win = None       # 框选 Toplevel
        self._pick_cv = None        # 框选大图画布 (canvas 坐标 == 帧坐标)
        self._pick_photo = None
        self._pick_cb = None        # M8b 泛化: 框选完成回调 (None=名字模板原行为)
        self._pick_min = (12, 6)    # 最小框 (名字 ~100x18 / 小地图 >= 40x30)
        self._pick_preset = None    # ROI 预选提示框 (帧坐标 x0,y0,x1,y1)
        # M8a 路线编辑器状态
        self.rt_map = None            # RouteMap (None=未建, 首次操作自动建)
        self.rt_base = None           # 底图 BGR (None=网格空白画布)
        self.rt_route = None          # 彩色路线图层 (BGR, 底图尺寸)
        self.rt_photo = None
        self.rt_scale = 1.0
        self._photo = None
        self._rois = {}
        try:
            with open("config/rois.yaml", encoding="utf-8") as f:
                self._rois = yaml.safe_load(f).get("rois", {})
        except Exception:
            pass
        self._pv_map = None
        self.map_gate = MapGate(self.cfg.get("minimap") or {})

        self.root = tk.Tk()
        try:
            self.root.bind("<F1>", lambda _e: self._toggle_run())
            self.root.bind("<F5>", lambda _e: self._save_params())
            self._hotkeys_bound = True
        except Exception as e:  # noqa: BLE001
            print(f"[ui] 热键绑定失败: {e!r}")
        _exe = os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)
        try:
            _stamp = time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(_exe)))
        except Exception:                                  # noqa: BLE001
            _stamp = "?"
        self._build_stamp = f"{VERSION} · 构建 {_stamp}"
        self.root.title(f"{APP_TITLE}  {self._build_stamp}")
        self.root.geometry("1380x900")
        self.root.minsize(1180, 760)
        # ---- 外观: 深色主题 + 左侧导航外壳 (对齐 MaiDuDu run.exe 风格) ----
        from ui import theme as _th
        from ui.shell import Shell as _Shell
        try:
            _th.apply_theme(self.root)
        except Exception as _e:  # noqa: BLE001 — 主题挂了也必须能出窗口
            print(f"[ui] 主题应用失败(用默认): {_e!r}")
        self.shell = _Shell(self.root, [
            ("\u2302", "控制中心"), ("\u25a4", "挂机状态监视"),
            ("\u25a6", "游戏画面预览"),
            ("\u25c8", "地图与路线"),
            ("\u2726", "怪物模板"), ("\u2694", "战斗参数"),
            ("\u2699", "高级参数"),
            ("\u25ce", "UM 桥接"),
            ("\u25b2", "过测谎"),
            ("\u25a3", "挂机运行日志"),
            ("\u2692", "设置"),
        ])
        # 页面全部挂到 shell.body 里 (而不是 root), 由侧栏切页
        self.body = self.shell.body
        self.shell.on_nav = self._nav_go
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self._init_vars(self.cfg)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(
                APP_TITLE,
                f"配置缺段或类型不对 ({e!r})\n\n"
                f"检查 config/farm.yaml 是否有 potion/macro/safety/vision 各段,\n"
                f"以及 jump_every_s 这类字段是否为 [a, b] 两个数。")
            raise
        self._build()
        # 全局热键: F1 开始/停止 (控制中心按钮文案写着 F1), F5 保存参数
        # 注意: 必须放在 _build 之后 —— root 在 117 行才创建, 早了绑不上
        try:
            self.root.bind("<F1>", lambda _e: self._toggle_run())
            self.root.bind("<F5>", lambda _e: self._save_params())
        except Exception as e:  # noqa: BLE001
            print(f"[ui] 热键绑定失败: {e!r}")
        # 换页改成 grid_remove (只保留当前页在布局里) 之后, 首次切页只要 11~16ms,
        # 不再需要预热 (预热本身要 1.4s, 反而拖慢启动)
        self._refresh_summary()
        try:
            fn0 = getattr(self, "_refresh_route_badge", None)
            if callable(fn0):
                fn0()
        except Exception:                              # noqa: BLE001
            pass
        try:
            _rt = str((self.cfg.get("route") or {}).get("file") or "")
            self.shell.set_map(_rt or "未选地图")
            self.shell.set_status(right=f"v{VERSION}")
        except Exception:  # noqa: BLE001
            pass
        self._log_build_stamp()
        # 启动即自动捕获游戏窗口 (麦嘟嘟式开箱即见画面): 等窗口绘制后自动开预览
        # -> 独立采集链 + 锚点找窗, 状态栏/预览直接出画面; 无采集卡时后台 FAIL
        #    只进日志不弹窗; 点"启动挂机"时会自动关预览释放采集卡 (见 _start)
        self._prewarm_capture()
        # 开机就启读数线程(HP/MP/等级/经验/金币): 打开软件即可见, 不用先开预览/挂机
        self.root.after(800, self._start_live_reading)
        self.root.after(400, self._pv_open)

    def _start_live_reading(self):
        """开机即读数: HP/MP/等级/经验条/经验值/金币 (不依赖预览或挂机)"""
        try:
            lr = self._live_reader()
            if lr is not None:
                self._append("[stats] 开机读数已启动 (HP/MP/等级/经验/金币)\n", "head")
        except Exception as e:  # noqa: BLE001
            try:
                self._append(f"[stats] 开机读数启动失败: {e!r}\n", "err")
            except Exception:  # noqa: BLE001
                pass

    def _prewarm_capture(self):
        """启动就后台开采集卡（冷开实测 4~15 秒，别等点预览/挂机才开）"""
        import threading as _th

        def _go():
            try:
                from core.capture import shared as _sh
                _sh().acquire("app-prewarm")
                # 预热只是"提前把设备打开"; 20 秒后把这份引用还回去,
                # 让预览/挂机自己的引用决定设备开多久(不然会常驻多一路解码)
                import time as _t
                _t.sleep(20.0)
                _sh().release("app-prewarm")
            except Exception:                     # noqa: BLE001
                pass

        try:
            _th.Thread(target=_go, daemon=True, name="cap-prewarm").start()
        except Exception:                         # noqa: BLE001
            pass

    def _btn_state(self, name: str, state: str) -> None:
        """旧「运行」页已删 -> 这些按钮可能不存在: 有就设, 没有就跳过"""
        w = getattr(self, name, None)
        if w is None:
            return
        try:
            w.configure(state=state)
        except Exception:  # noqa: BLE001
            pass


    def _preflight(self, cfg):
        """启动前预检 -> (问题列表, 提示行数). 只报不拦 (拦了会挡住"先跑起来看看")

        覆盖: 配置静态校验 / 采集卡 / KMBox / 怪物模板 / 路线 / 键位
        """
        probs = []
        # 1) 配置静态校验
        try:
            from farm.runner import validate_config
            probs.extend(validate_config(cfg))
        except Exception as e:  # noqa: BLE001
            probs.append(f"校验器异常: {e!r}")
        # 1b) 新路线（P0-2）：source 命中 newmap 时检查 routes_new/<map_id>.json 是否可用
        try:
            route_c = cfg.get("route") or {}
            world_c = cfg.get("world") or {}
            src = str(route_c.get("source", "auto") or "auto").lower()
            mid = str(world_c.get("map_id") or "").strip()
            nm = str(route_c.get("newmap_file") or mid or "").strip()
            try:
                from newmap.route import NewRoute as _NR
                _dir = _NR.dir_path()
            except Exception:                      # noqa: BLE001
                _dir = os.path.join(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "config", "routes_new")
            p = os.path.join(_dir, f"{nm or mid}.json")
            exists = bool(nm or mid) and os.path.exists(p)
            if src == "newmap" and not exists:
                probs.append(f"新路线未找到：{p}（挂机会退回旧路线或未装配导航）")
                self._append(f"[预检] 新路线缺失: {p}\n", "err")
            elif exists:
                import json as _json
                try:
                    d = _json.load(open(p, encoding="utf-8"))
                    n_plat = len(d.get("platforms") or [])
                    n_link = len(d.get("links") or [])
                    n_pat = len(d.get("patrol") or [])
                    self._append(f"[预检] 新路线 {os.path.basename(p)}: "
                                 f"平台 {n_plat} / 连接 {n_link} / 巡逻 {n_pat}"
                                 f"  → {('newmap' if src != 'legacy' else 'legacy(未启用)')}\n",
                                 "head")
                    if src != "legacy" and (n_plat < 2 or n_pat < 2):
                        probs.append(f"新路线 {os.path.basename(p)} 内容过少"
                                     f"（平台 {n_plat} / 巡逻 {n_pat}），可能跑不起来")
                except Exception as _e:                # noqa: BLE001
                    probs.append(f"新路线文件损坏: {p} ({_e!r})")
        except Exception as _e:                        # noqa: BLE001
            probs.append(f"新路线预检异常: {_e!r}")

        # 2) 采集卡
        try:
            import yaml as _y
            with open("config/device.yaml", encoding="utf-8") as f:
                dev = _y.safe_load(f) or {}
            # ⚠ 预检**绝不开设备**: 探测会抢卡(用户会话起不来/预览黑屏) 且
            #   在 UI 线程阻塞数秒(界面变卡)。真正的可用性由会话的 CaptureThread 报告。
            idx = int((dev.get("capture") or {}).get("index", 0) or 0)
            _busy = (getattr(self, "preview_cap", None) is not None
                     or self._session_live())
            try:
                _note = (f"采集卡: index={idx} 由预览/会话持有, 启动时接管"
                         if _busy else
                         f"采集卡: index={idx} 将在启动时打开 (预检不探测, 免得抢设备)")
                self._append(f"[预检] {_note}\n", "head")
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            probs.append(f"config/device.yaml 读不出来: {e!r}")
        # 3) KMBox 配置是否填了
        try:
            import yaml as _y
            with open("config/device.yaml", encoding="utf-8") as f:
                dev = _y.safe_load(f) or {}
            km = dev.get("kmbox") or {}
            if not str(km.get("ip") or "").strip():
                probs.append("KMBox 未配置 (device.yaml kmbox.ip 为空)")
            # 盒子 ID 在本工程里叫 mac(8位十六进制 UUID), 也兼容写 uuid
            if not (str(km.get("mac") or "").strip()
                    or str(km.get("uuid") or "").strip()):
                probs.append("KMBox 未配置 (device.yaml kmbox.mac/uuid 为空)")
        except Exception:  # noqa: BLE001
            pass
        # 4) 怪物模板
        try:
            mo = cfg.get("mob") or {}
            if mo.get("enabled", True):
                from vision import moblib
                lib = moblib.lib_dir(cfg)
                if not lib:
                    probs.append("怪物帧库找不到 (mob/_frames 或 mob.lib_dir)")
                else:
                    sel = moblib.get_selection(lib)
                    if not sel:
                        probs.append(f"本图怪清单为空 ({lib}/_selected.json) -> 识别不会报框")
        except Exception as e:  # noqa: BLE001
            probs.append(f"怪物模板检查异常: {e!r}")
        # 5) 路线
        try:
            rt = cfg.get("route") or {}
            rp = str(rt.get("file") or "").strip()
            src = str(rt.get("source") or "auto").strip().lower()
            newmap_on = False
            if src != "legacy":
                nm = str(rt.get("newmap_file")
                         or (cfg.get("world") or {}).get("map_id") or "")
                if nm and os.path.exists(os.path.join(
                        "config", "routes_new", f"{nm}.json")):
                    newmap_on = True
            if (not newmap_on and rp
                    and not os.path.exists(os.path.join("routes", f"{rp}.json"))):
                probs.append(f"路线文件不存在: routes/{rp}.json")
        except Exception:  # noqa: BLE001
            pass
        return probs

    def _toggle_run(self) -> None:
        """F1: 没在跑就启动, 在跑就停"""
        try:
            if self._session_live():
                self._stop()
            else:
                self._start()
        except Exception as e:  # noqa: BLE001
            self._append(f"[热键] F1 失败: {e!r}\n", "err")

    def _save_params(self) -> None:
        """F5: 保存参数 (等同设置页的保存)"""
        try:
            self._save()
            self._append("[热键] F5 已保存参数\n", "head")
        except Exception as e:  # noqa: BLE001
            self._append(f"[热键] F5 保存失败: {e!r}\n", "err")

    def _restart_session(self) -> None:
        """看护触发的重启: 会话已结束, 直接再起一次 (会重新走预检)"""
        if self._session_live():
            return
        self._append("[看护] 自动重启会话\n", "head")
        try:
            self._start()
        except Exception as e:  # noqa: BLE001
            self._append(f"[看护] 重启失败: {e!r}\n", "err")

    def _log_build_stamp(self):
        """启动打一行"这是哪个构建" —— 排查时最怕分不清跑的是新包还是旧包"""
        try:
            p = sys.executable
            st = os.stat(p)
            import time as _t
            # 带上**完整路径 + 版本号**: 这台机器上同时存在多份 kingsman.exe
            # (根目录 / engine / app), 只打文件名根本分不清跑的是哪一份旧包
            from ui.common import VERSION as _ver
            self._append(f"[build] {p} "
                         f"{st.st_size // 1024}KB "
                         f"{_t.strftime('%m-%d %H:%M', _t.localtime(st.st_mtime))} "
                         f"ver={_ver}\n", "head")
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 变量与解析 ----------------
    def _open(self, rel):
        path = os.path.abspath(rel)
        if not os.path.exists(path):
            messagebox.showinfo(APP_TITLE, f"不存在: {path}")
            return
        try:
            os.startfile(path)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"打开失败:\n{path}\n{e}")

    @staticmethod
    def _devinfo():
        try:
            with open("config/device.yaml", encoding="utf-8") as f:
                d = yaml.safe_load(f)
            km, cp = d.get("kmbox", {}), d.get("capture", {})
            return (f"采集卡: {cp.get('source_name')}  {cp.get('backend').upper()}  "
                    f"{cp['size'][0]}x{cp['size'][1]}@{cp.get('fps')}\n"
                    f"kmbox: {km.get('ip')}:{km.get('port')}  uuid={km.get('mac')}\n"
                    f"本机: {km.get('host_ip')}  网卡 {km.get('host_nic')}")
        except Exception as e:  # noqa: BLE001
            return f"device.yaml 读取失败: {e}"

    def _session_live(self):
        return bool(self.session and self.worker and self.worker.is_alive()
                    and not self.session.done.is_set())

    def _start(self):
        if self._session_live():
            return
        try:
            minutes = float(self.v_min.get() or 0)
            if minutes < 0:
                raise ValueError("时长不能为负")
            cfg = self._collect()
        except ValueError as e:
            messagebox.showwarning(APP_TITLE, str(e))
            return
        # P0-2: 启动前把"当前生效来源"刷到顶部 chip 与控制中心
        try:
            fn = getattr(self, "_refresh_route_badge", None)
            if callable(fn):
                fn()
            desc = ""
            try:
                nm_fn = getattr(self, "_nm_active_desc", None)
                desc = nm_fn() if callable(nm_fn) else ""
            except Exception:                          # noqa: BLE001
                desc = ""
            if desc:
                self.shell.set_map(desc)
        except Exception:                              # noqa: BLE001
            pass

        # 授权门 (P1): 未激活/到期/封禁 -> 更早拦下并给明确文案
        try:
            from core.license import allow_farm as _lic_allow, status_line as _lic_line
            _lok, _lst = _lic_allow()
        except Exception as _le:                    # noqa: BLE001
            _lok, _lst = True, {"status": "error", "msg": repr(_le)}
        if not _lok:
            self._append(f"[lic] {_lic_line(_lst)} — {_lst.get('msg', '')}\n", "err")
            try:
                messagebox.showwarning(
                    APP_TITLE,
                    f"当前授权不能挂机：{_lic_line(_lst)}\n\n{_lst.get('msg', '')}\n\n"
                    "到「设置 → 授权 / 卡密」输入卡密激活或续费。\n"
                    "（预览、标定、统计等功能照常可用）")
            except Exception:                       # noqa: BLE001
                pass
            return
        # 2026-11-23: 用户说"设置好了似乎没生效" —— 启动时把按键设置体检一遍,
        # 并把本次界面上的 features/开关落盘 (不点保存也不会丢)
        try:
            _warn = self._auto_key_warnings(cfg)
            for _w in _warn:
                self._append(_w + "\n", "err")
            self._persist_quick(cfg)
        except Exception as _e:  # noqa: BLE001
            self._append(f"[cfg] 启动前应用界面设置失败(忽略): {_e!r}\n", "err")
        if self.preview_on and self.preview_own:
            self._append("[ui] 启动挂机 -> 预览改用挂机会话画面 (释放独立采集)\n", "head")
            self._append("[ui] 想看画面: 点左侧「游戏画面预览」—— 挂机中直接读会话帧, "
                         "不会再抢采集卡, 也不占识别预算\n", "head")
            self._pv_detach()
        # 启动预检: 配置/采集卡/KMBox/模板/路线 一次报全 (只日志+弹窗, 不拦)
        try:
            _pfp = self._preflight(cfg)
        except Exception:  # noqa: BLE001
            _pfp = []
        if _pfp:
            for _p in _pfp[:12]:
                self._append(f"[预检!] {_p}\n", "err")
            try:
                messagebox.showwarning(
                    APP_TITLE,
                    "启动前预检发现 {} 个问题:\n\n{}\n\n"
                    "(仍然会尝试启动; 起不来大概率就是这些)".format(
                        len(_pfp), "\n".join(_pfp[:10])))
            except Exception:  # noqa: BLE001
                pass
        else:
            self._append("[预检] 全部通过\n", "head")
        # 掉线自动重连: 开了就检查"真能跑起来吗" —— 模板缺失 / 三步全 0 时明示 (不拦)
        # (账号/密码不由本工具输入: 交给**游戏内「自动登录」**记住, 所以这里不检查凭据)
        try:
            _pf = self._reconnect_preflight(cfg)
            if _pf:
                self._append(_pf[1], _pf[0])
        except Exception:  # noqa: BLE001
            pass
        minutes = minutes or None
        self.session = Session(cfg, minutes=minutes, stop=threading.Event())
        self.worker = threading.Thread(target=self.session.run, daemon=True, name="farm")
        self._done_ack = False
        self._session_t0 = time.monotonic()
        self._set_running(True)
        self.v_state.set("启动中…")
        self.worker.start()

    def _reconnect_preflight(self, cfg):
        """掉线自动重连就绪自检 -> (日志级别, 文字) | None (没开=不提示)。

        ⚠ **不检查账号/密码** —— 那由游戏内「自动登录」负责, 本工具不打字。
        只检查"真能跑起来吗": 掉线模板在不在 / 大区·频道·角色 有没有可选项。
        """
        _rc = cfg.get("reconnect") or {}
        if not _rc.get("auto_login"):
            return None
        _notes = []
        _tpl = str(_rc.get("template") or "vision/templates/disconnect.png")
        if not os.path.isfile(_tpl):
            _notes.append(f"没截「掉线对话框」模板 ({_tpl}) -> 认不出掉线")
        _picks = [int(_rc.get(k) or 0) for k in ("server_idx", "channel_idx", "char_idx")]
        _clicks = any(_rc.get(k) for k in ("server_click", "channel_click", "char_click"))
        if not any(_picks) and not _clicks:
            _notes.append("大区/频道/角色都填 0 -> 登录后不会选任何东西")
        if _notes:
            return ("err", "[reconnect] 自动重连已开启, 但 " + "; ".join(_notes) + "\n")
        return ("head",
                "[reconnect] 自动重连已开启: 掉线 -> 确定 -> 连接 -> 大区/频道/角色 -> "
                "回游戏继续挂机 (账号密码由游戏内「自动登录」记住, 本工具不打字)\n")

    def _set_running(self, running):
        self._btn_state("btn_start", "disabled" if running else "normal")
        self._btn_state("btn_stop", "normal" if running else "disabled")

    def _stop(self):
        if self._session_live():
            self.session.stop.set()
            self.v_state.set("停止中…")
            self._btn_state("btn_stop", "disabled")

    # ---------------- 感知: 模板 ----------------
    def _run_tool(self, name):
        if self.tool_worker and self.tool_worker.is_alive():
            return
        if name == "livecheck" and (self._session_live() or self.preview_on):
            messagebox.showwarning(APP_TITLE, "livecheck 需独占采集卡, 请先关闭预览/停止挂机")
            return
        fn = preflight_tool.main if name == "preflight" else livecheck_tool.main
        self.tool_busy = name
        self._btn_state("btn_pf", "disabled")
        self._btn_state("btn_lc", "disabled")
        self._append(f"[自检] 开始 {name} ...\n", "head")

        def _go():
            try:
                fn()
            except SystemExit as e:
                if e.code not in (0, None):
                    print(f"[自检] {name} 失败 rc={e.code}")
            except AssertionError as e:
                print(f"FAIL: {name}: {e}")
            except Exception as e:  # noqa: BLE001
                print(f"FAIL: {name}: {e!r}")
            finally:
                self.tool_busy = None

        self.tool_worker = threading.Thread(target=_go, daemon=True, name=f"tool-{name}")
        self.tool_worker.start()

    def _export_log(self):
        path = filedialog.asksaveasfilename(
            title="导出日志", defaultextension=".txt",
            initialdir=os.path.abspath("."),
            initialfile=f"kingsman_log_{time.strftime('%Y%m%d_%H%M%S')}.txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log.get("1.0", "end"))
            self._append(f"[ui] 日志已导出: {path}\n", "head")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"导出失败: {e}")

    # ---------------- 日志/状态 ----------------
    # ------------------------------------------------------------ 实时读数
    def _live_frame_src(self):
        """给 LiveReader 的帧源: 挂机会话帧优先, 其次预览的独立采集"""
        try:
            if self._session_live() and getattr(self.session, "cap", None):
                fr = self.session.cap.latest()[0]
                if fr is not None:
                    return fr
        except Exception:  # noqa: BLE001
            pass
        try:
            cap = getattr(self, "preview_cap", None)
            if cap is not None:
                fr = cap.latest()[0]
                if fr is not None:
                    return fr
        except Exception:  # noqa: BLE001
            pass
        # 空闲也要能读数: 分享采集链(和预览/挂机同一条流), 由这里持一个引用,
        # 设备会在需要时自动打开 —— 这样"刚开软件"就能看到 HP/MP/等级/经验
        try:
            from core.capture import shared as _sh
            cap = _sh()
            if not getattr(self, "_hud_cap_ref", False):
                if cap.acquire("hud"):
                    self._hud_cap_ref = True
            fr = cap.latest()[0]
            if fr is not None:
                return fr
        except Exception:  # noqa: BLE001
            pass
        return None

    def _live_reader(self):
        """惰性创建 1Hz 独立读数器 (等级/经验条/经验值 + 经验速度测量)"""
        lr = getattr(self, "_lr", None)
        if lr is not None:
            return lr
        try:
            from stats.live import LiveReader
            self._lr = LiveReader(self._live_frame_src, cfg=self.cfg)
            self._lr.start()
            return self._lr
        except Exception as e:  # noqa: BLE001
            try:
                self._append(f"[stats] 实时读数器启动失败: {e!r}\n", "err")
            except Exception:  # noqa: BLE001
                pass
            return None

    def _append(self, s, tag=None):
        self.log.configure(state="normal")
        if tag is None:
            tag = ("head" if s.startswith(("[farm]", "[pot]", "[cfg]", "[ui]", "[mob]", "[feat]",
                                          "[预览]", "[自检]", "stats:"))
                   else "err" if s.startswith(("FAIL", "ABORT")) else None)
        if tag:
            self.log.insert("end", s, tag)
        else:
            self.log.insert("end", s)
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > self.MAX_LOG_LINES:
            self.log.delete("1.0", f"{lines - self.MAX_LOG_LINES}.0")
        # 2026-11-23: 日志页的「自动滚动到底部」勾选之前完全没接 (死控件),
        # 这里尊重它: 取消勾选 -> 停在当前位置, 方便往上翻日志
        try:
            _auto = getattr(self, "v_log_autoscroll", None)
            if _auto is None or bool(_auto.get()):
                self.log.see("end")
        except Exception:  # noqa: BLE001
            self.log.see("end")
        self.log.configure(state="disabled")

    def _pump_log(self):
        for _ in range(500):
            try:
                s = self.q.get_nowait()
            except queue.Empty:
                break
            if isinstance(s, tuple):        # 后台线程 -> 主线程回调 (UI 刷新)
                _cb = getattr(self, s[0], None)
                if callable(_cb):
                    try:
                        _cb(*s[1:])
                    except Exception:  # noqa: BLE001
                        pass
                continue
            self._append(s)
        self._pump_after = self.root.after(80, self._pump_log)

    def _lic_sync(self):
        """把授权状态刷到控制中心/设置页（只读本地缓存，不发网络）"""
        try:
            from core.license import state as _st, status_line as _line
            st = _st()
            if hasattr(self, "v_lic"):
                self.v_lic.set(_line(st))
            lbl = getattr(self, "lbl_lic_state", None)
            if lbl is not None:
                try:
                    from ui import theme as _T
                    lbl.configure(text=f"授权: {_line(st)}\n{st.get('msg', '')}",
                                  fg=(_T.OK if st.get("ok") else _T.DANGER))
                except Exception:              # noqa: BLE001
                    pass
        except Exception:                      # noqa: BLE001
            pass

    def _poll_status(self):
        if getattr(self, "_closing", False):   # 收尾中不再排新回调 (destroy 后重排会报 TclError)
            return
        try:
            self._poll_status_body()
        except Exception as e:  # noqa: BLE001 — 状态栏挂了也不能让轮询链断掉
            print(f"[ui] 状态刷新异常(已忽略): {e!r}")
        finally:
            try:
                self._poll_after = self.root.after(500, self._poll_status)
            except Exception:  # noqa: BLE001
                pass

    def _poll_status_body(self):
        s = self.session
        live = self._session_live()
        if live and s.loop is not None:
            st, d, cap = s.loop.st, s.loop.stats, s.cap
            hp = f"{st['hp']:.2f}" if st.get("hp") is not None else "-"
            mp = f"{st['mp']:.2f}" if st.get("mp") is not None else "-"
            fps = cap.fps_ema if cap is not None else 0.0
            self.v_state.set(st.get("state", ""))
            _sh = getattr(self, "shell", None)
            if _sh is not None:
                _sh.set_state(str(st.get("state") or "挂机中"))
            ns = s.loop.combat.anchor_snapshot()["score"]
            self.v_stat.set(f"conf={st.get('conf', 0):.2f}  HP={hp}  MP={mp}  fps={fps:.1f}"
                            + (f"  name={ns:.2f}" if ns is not None else ""))
            self.v_cnt.set("  ".join(f"{k}={d.get(k, 0)}" for k in COUNTER_KEYS))
            self.v_anchor.set(f"锚点: conf={st.get('conf', 0):.3f}  state={st.get('state')}")
            if "map" in st and self.map_gate is not None:
                self.v_map_state.set(
                    f"score={st['map']:.3f}  thr={self.map_gate.thr} "
                    + ("✓" if st["map"] >= self.map_gate.thr else "✗ 不匹配->暂停"))
            lk = getattr(s.inj, "last", None) if s.inj else None
            if lk:
                self.v_lastkey.set(f"{lk[0]}  ({time.time() - lk[1]:.1f}s 前)")
        elif self.preview_on and self.preview_dec is not None and self._pv_st:
            st = self._pv_st
            hp = "-" if st.get("hp") is None else f"{st['hp']:.2f}"
            self.v_state.set(f"预览中 {st.get('state', '')}")
            self.v_stat.set(f"conf={st.get('conf', 0):.2f}  HP={hp}")
            self.v_anchor.set(f"锚点: conf={st.get('conf', 0):.3f}  state={st.get('state')}")
            if self._pv_map is not None and self.map_gate is not None:
                self.v_map_state.set(
                    f"score={self._pv_map:.3f}  thr={self.map_gate.thr} "
                    + ("✓" if self._pv_map >= self.map_gate.thr else "✗"))
        if s is not None and s.done.is_set() and not self._done_ack:
            self._done_ack = True
            self._set_running(False)
            if s.error is not None:
                self.v_state.set(f"启动失败: {s.error}")
            elif s.stop.is_set():
                self.v_state.set("已停止")
            elif s.rc == 0:
                self.v_state.set("已结束")
            else:
                self.v_state.set(f"异常结束 (rc={s.rc})")
            # 会话看护: 异常结束 -> 按策略自动重启 (用户手动停止不重启)
            if s.stop.is_set():
                self.supervisor.reset()
            else:
                _ran = time.monotonic() - getattr(self, "_session_t0", 0.0)
                _ok, _delay, _why = self.supervisor.should_restart(
                    time.monotonic(), _ran, s.rc, s.error)
                if _ok:
                    self._append(f"[看护] {_why}\n", "err")
                    self.v_state.set(f"{_delay:.0f}s 后自动重启 ({_why.split('->')[0].strip()})")
                    try:
                        self.root.after(int(_delay * 1000), self._restart_session)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    self._append(f"[看护] {_why}\n", "head")
        # 三个新页面的状态同步 (运行/停止/预览都要刷, 否则停止后界面停在"OPEN")
        for _fn in ("_lic_sync", "_center_sync", "_monitor_sync",
                    "_mobtpl_sync", "_mini_sync_guard"):
            try:
                getattr(self, _fn)()
            except Exception:  # noqa: BLE001
                pass

        # 自检按钮状态 (运行/预览时 livecheck 需独占采集卡 -> 禁用)
        if self.tool_busy is None:
            want_lc = "disabled" if (live or self.preview_on) else "normal"
            _bl = getattr(self, "btn_lc", None)
            if _bl is not None and str(_bl.cget("state")) != want_lc:
                _bl.configure(state=want_lc)
            _bp = getattr(self, "btn_pf", None)
            if _bp is not None and str(_bp.cget("state")) == "disabled":
                _bp.configure(state="normal")

    # ---------------- 关窗 ----------------
    def _release_hud_ref(self):
        try:
            if getattr(self, "_hud_cap_ref", False):
                from core.capture import shared as _sh
                _sh().release("hud")
                self._hud_cap_ref = False
        except Exception:                          # noqa: BLE001
            pass
        try:
            lr = getattr(self, "_lr", None)
            if lr is not None:
                lr.stop()
        except Exception:                          # noqa: BLE001
            pass

    def _on_close(self):
        # 收尾中忽略后续点击: 以前每点一下 X 都会重新弹一次确认框
        # (预览启动即自动开启 -> preview_on 常为真), 看起来"要点很多下才关得掉"
        if getattr(self, "_closing", False):
            return
        self._closing = True
        running = self._session_live()
        # 只有挂机在跑才需要确认; 单纯预览关闭是无害的, 不再弹框
        if running:
            if not messagebox.askyesno(APP_TITLE, "挂机正在运行, 退出将先优雅停止。\n确定退出?"):
                self._closing = False
                return
        # 0) 先还掉"开机读数"占的采集引用(不还的话设备会一直被占着)
        self._release_hud_ref()
        # 0) 先取消所有定时器: destroy 时它们指向的 Tcl 命令可能已被删 ->
        #    TclError("can't delete Tcl command"), 窗口隐身后进程却还在 (像卡死/关不掉)
        # 取消各页定时器：任何一个钩子出错都不能阻断关闭（曾因旧诊断页方法被删，
        # _mv_cancel 抛 AttributeError -> 窗口隐身后不关、且 _closing 卡在 True）
        for _hook in ("_mv_cancel", "_pv_cancel_tick"):
            try:
                _fn = getattr(self, _hook, None)
                if callable(_fn):
                    _fn()
            except Exception as _e:                    # noqa: BLE001
                print(f"[ui] 关闭时取消 {_hook} 失败(忽略): {_e!r}")
        try:
            _lr = getattr(self, "_lr", None)
            if _lr is not None:
                _lr.stop()
                self._lr = None
        except Exception:  # noqa: BLE001
            pass
        for _aid in (self._pv_after, self._pump_after, self._poll_after):
            if _aid:
                try:
                    self.root.after_cancel(_aid)
                except Exception:  # noqa: BLE001
                    pass
        self._pv_after = self._pump_after = self._poll_after = None
        # 1) 立即隐藏窗口: 视觉上"已经关掉", 不会再有点得到的 X
        try:
            self.root.withdraw()
        except Exception:  # noqa: BLE001
            pass
        # 2) 预览收尾 (非阻塞: 内部已把采集线程停止丢到后台)
        if self.preview_on:
            try:
                self._pv_close()
            except Exception:  # noqa: BLE001
                pass
        # 3) 挂机收尾放后台线程: 以前在 UI 线程 worker.join(timeout=8) 会冻结窗口
        #    最长 8 秒, 期间用户反复点 X -> 事件排队 -> "关不掉";
        #    所有工作线程都是 daemon, 兜底 4 秒强退, 不留后台幽灵进程
        if running:
            self.session.stop.set()
            # 立刻抬键: 不等 FarmLoop.close() 慢慢 join。方向键/拾取键还按着时强退
            # = 游戏里角色一直朝一个方向跑 (实测事故); 抬键是毫秒级操作。
            try:
                _lp = getattr(self.session, "loop", None)
                if _lp is not None:
                    _lp.prim.walk_stop()
                    _lp.prim.pickup_hold(False)
            except Exception:  # noqa: BLE001
                pass
            self._shutdown_done = False

            def _shutdown():
                # close() 最坏 ~4.7s (pot/dot/atk/combat 各种 join) -> 给 8s
                self.worker.join(timeout=8)
                self._shutdown_done = True     # 只置标志, 由主线程销毁窗口

            threading.Thread(target=_shutdown, daemon=True, name="shutdown").start()
            self.root.after(500, self._watch_shutdown)
            self.root.after(9000, lambda: os._exit(0))
        else:
            self._destroy_root()
            # 兜底: destroy 万一失败 (Tcl 命令已被删), 1.5s 后强制退出, 不留幽灵进程
            _t = threading.Timer(1.5, lambda: os._exit(0))
            _t.daemon = True          # 非 daemon 会让进程在关窗后还赖着 1.5 秒
            _t.start()

    def _watch_shutdown(self):
        """主线程轮询收尾线程是否完成 (Tk 只能在主线程操作)"""
        if getattr(self, "_closing_destroyed", False):
            return
        _w = getattr(self, "worker", None)
        if getattr(self, "_shutdown_done", False) or _w is None or not _w.is_alive():
            self._closing_destroyed = True
            self._destroy_root()
            return
        try:
            self.root.after(200, self._watch_shutdown)
        except Exception:  # noqa: BLE001
            pass

    def _destroy_root(self):
        """关窗收尾: 先停 mainloop 再销毁; TclError 吞掉, 保证进程一定能退。"""
        try:
            self.root.quit()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        except Exception:  # noqa: BLE001
            pass


def launch() -> None:
    q = queue.Queue()
    # 同时把全部日志写到 logs/farm.log (便于事后排查: 直接读文件)
    mirror = getattr(sys, "stdout", None)
    try:
        os.makedirs("logs", exist_ok=True)
        mirror = open("logs/farm.log", "w", encoding="utf-8", buffering=1)
    except Exception:  # noqa: BLE001
        pass
    sys.stdout = _QueueWriter(q, mirror)
    sys.stderr = _QueueWriter(q, mirror)

    def _thread_hook(args):
        q.put(f"FAIL: 线程异常 {args.exc_value}\n")

    threading.excepthook = _thread_hook
    app = KingsmanUI(q)
    # ---- 首次启动引导 (P1.5): 未激活就弹模态激活窗, 用户选择退出则直接结束 ----
    try:
        if not app._license_bootstrap():
            print("[lic] 未激活且用户选择退出 -> 关闭程序")
            try:
                app.root.destroy()
            except Exception:               # noqa: BLE001
                pass
            return
    except Exception as _e:                 # noqa: BLE001
        print(f"[lic] 引导页异常(放行): {_e!r}")
    # ---- 授权 (P1): 打印状态 + 心跳线程（DRY/NO_LICENSE 自动 bypass） ----
    try:
        from core.license import LIC, status_line
        st = LIC.state()
        print(f"[lic] 授权状态: {status_line(st)} — {st.get('msg', '')}")
        if not str(st.get("status")) == "bypass":
            LIC.ensure_heartbeat()
    except Exception as _e:                 # noqa: BLE001
        print(f"[lic] 授权初始化失败(不阻塞启动): {_e!r}")
    app._count_templates()
    app._pump_log()
    app._poll_status()
    app.root.mainloop()
