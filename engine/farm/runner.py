"""共享挂机会话: CLI(tools/run_farm.py) 与 UI(ui/app.py) 走同一条构建路径

- 失败 -> rc=2 并打印 FAIL; 正常结束打印 stats
- stop=Event 供 UI 优雅停机 (倒计时与主循环都会响应)
"""
import os
import threading
import time

import yaml

from core.capture import CaptureThread
from core.capture import shared as _shared_capture
from farm.decision import Decision
from core.injector import Injector
from farm.loop import FarmLoop
from vision.anchor import WindowAnchor
from vision.extractor import Extractor

# pickup/teleport 是主循环与导航会直接注入的键 (缺了会在运行时 KeyError)
REQUIRED_KEYS = ("hp_pot", "mp_pot", "attack", "jump", "left", "right",
                 "up", "down", "pickup", "teleport")


_CFG_CACHE = {}          # abspath -> (sha1(文件字节), dict)
_CFG_LOCK = threading.Lock()


def invalidate_config(path: str = None) -> None:
    """配置保存后清缓存 (path=None 全清)"""
    with _CFG_LOCK:
        if path is None:
            _CFG_CACHE.clear()
        else:
            _CFG_CACHE.pop(os.path.abspath(path), None)


def load_config(path: str = "config/farm.yaml") -> dict:
    """读配置: 坏 YAML / 空文件给**明确异常**(带原因), 不再静默返回 None (P1-8)

    带缓存: 启动路径上 UI/预览/参数页各读一次 (实测 6 次 x 33ms = 200ms)。
    用**文件字节的 sha1** 判等而不是 mtime —— 回滚/还原工具(如 _guard)
    会用 copy2 保留 mtime, 用 mtime 判等会拿上一次的脏数据。
    """
    import hashlib
    from core.configio import load_yaml_safe
    key = os.path.abspath(path)
    try:
        with open(key, "rb") as f:
            raw = f.read()
        sig = hashlib.sha1(raw).hexdigest()
    except OSError:
        sig = None
    if sig is not None:
        with _CFG_LOCK:
            hit = _CFG_CACHE.get(key)
        if hit and hit[0] == sig:
            # 必须深拷贝: 调用方(测试/参数页)会就地改这个 dict,
            # 直接返回缓存对象等于把全局配置改脏了
            import copy
            return copy.deepcopy(hit[1])
    data, err = load_yaml_safe(path)
    if err:
        raise RuntimeError(err)
    # 新路线：地图名以 world.map_id 为准，把 route.file / mob.map 两个镜像就地修正。
    # 否则 UI 的"当前图"和按图选怪会沿用旧图的 route.file（实测 101030103 仍显示
    # 勇士部落东部入口 -> 加载了错图的怪模板）。
    try:
        _rt0 = data.setdefault("route", {})
        if str(_rt0.get("source") or "").strip().lower() == "newmap":
            from vision.mapmobs import map_name_by_id
            _nm0 = map_name_by_id((data.get("world") or {}).get("map_id"))
            if _nm0:
                _rt0["file"] = _nm0
                data.setdefault("mob", {})["map"] = _nm0
    except Exception:  # noqa: BLE001
        pass
    if sig is not None:
        with _CFG_LOCK:
            _CFG_CACHE[key] = (sig, data)
    # 缓存里存的是母本, 对外一律给副本: 调用方会就地改这个 dict
    import copy
    return copy.deepcopy(data)




# ============================================================================
# 配置静态校验 (照 GameAuto 的 validate_config 思路)
# 目的: 保存/启动时就把"填错/越界/类型不对/键位缺失"一次说清楚,
#       而不是等挂起来才在某处抛 ValueError。
# ============================================================================

# 数值区间: (段, 键) -> (最小值, 最大值, 是否允许等于边界)
_RANGES = {
    ("potion", "hp_threshold"): (0.05, 0.99),
    ("potion", "mp_threshold"): (0.05, 0.99),
    ("potion", "cooldown_ms"): (100, 60000),
    ("potion", "rearm_hp"): (0.0, 1.0),
    ("potion", "rearm_mp"): (0.0, 1.0),
    ("potion", "hp_retry_ms"): (200, 30000),
    ("potion", "mp_retry_ms"): (200, 30000),
    ("potion", "warmup_reads"): (0, 200),
    ("mob", "detect_conf"): (0.10, 0.99),
    ("mob", "scan_hz"): (1, 60),
    ("mob", "color_dist"): (0, 255),
    ("mob", "edge_min"): (0.0, 0.99),
    ("mob", "confirm_frames"): (0, 10),
    ("mob", "engage_range"): (40, 2000),
    ("mob", "engage_band_y"): (20, 800),
    ("mob", "attack_min_mobs"): (1, 20),
    ("mob", "aoe_min_mobs"): (2, 20),
    ("mob", "aoe_cooldown_s"): (0.1, 60),
    ("mob", "min_color_spread"): (0, 256),
    ("mob", "yolo_conf"): (0.05, 0.95),
    ("mob", "yolo_imgsz"): (160, 1280),
    ("macro", "attack_interval_ms"): (50, 5000),
    ("macro", "attack_jitter"): (0.0, 0.9),
    ("player", "conf"): (0.30, 0.99),
    ("player", "offset_y"): (-400, 400),
    ("safety", "max_run_minutes"): (0, 100000),
}

_ENUMS = {
    ("mob", "engine"): ("mimi",),
    ("pickup", "mode"): ("tap", "hold", "auto", "off"),
}

# 运行期必填的键位 (缺了会 KeyError, 见 farm/runner.REQUIRED_KEYS)
_KEYS_REQUIRED = ("hp_pot", "mp_pot", "attack", "jump", "left", "right",
                  "up", "down", "pickup", "teleport")


def validate_config(cfg: dict) -> list:
    """静态校验配置 -> 人类可读的问题列表 (空列表 = 没问题)"""
    out = []
    if not isinstance(cfg, dict):
        return ["配置不是字典 (读取失败?)"]

    def _get(sec, key):
        s = cfg.get(sec)
        return (s or {}).get(key) if isinstance(s, dict) else None

    # 1) 数值区间
    for (sec, key), (lo, hi) in _RANGES.items():
        v = _get(sec, key)
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(f"[{sec}.{key}] 不是数字: {v!r}")
            continue
        if not (lo <= f <= hi):
            out.append(f"[{sec}.{key}] = {f:g} 越界 ({lo:g}~{hi:g})")

    # 2) 枚举
    for (sec, key), allowed in _ENUMS.items():
        v = _get(sec, key)
        if v is None:
            continue
        if str(v).strip().lower() not in allowed:
            out.append(f"[{sec}.{key}] = {v!r} 不在 {allowed}")

    # 3) 键位: 在 config/keybinds.yaml (不是 farm.yaml)
    try:
        import yaml as _y
        _raw = None
        for _enc in ("utf-8", "gbk"):
            try:
                with open("config/keybinds.yaml", encoding=_enc) as _f:
                    _raw = _y.safe_load(_f) or {}
                break
            except UnicodeDecodeError:
                continue
        if not isinstance(_raw, dict):
            _raw = {}
        # 兼容两种写法: 顶层直接列键位, 或包一层 keys:
        keys = _raw.get("keys") if isinstance(_raw.get("keys"), dict) else _raw
        missing = [k for k in _KEYS_REQUIRED if not str(keys.get(k) or "").strip()]
        if missing:
            out.append("键位缺失: " + ", ".join(missing) + " (config/keybinds.yaml)")
    except FileNotFoundError:
        out.append("找不到 config/keybinds.yaml (键位表)")
    except Exception as _e:  # noqa: BLE001
        out.append(f"config/keybinds.yaml 读不出来: {_e!r}")

    # 4) 区间型列表 (jump_every_s 这类 [min,max])
    for sec, key in (("macro", "jump_every_s"), ("macro", "walk_every_s"),
                     ("macro", "break_every_s"), ("macro", "break_s")):
        v = _get(sec, key)
        if v is None:
            continue
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            out.append(f"[{sec}.{key}] 应为 [最小, 最大] 两个数, 实际 {v!r}")
            continue
        try:
            a, b = float(v[0]), float(v[1])
        except (TypeError, ValueError):
            out.append(f"[{sec}.{key}] 里有非数字: {v!r}")
            continue
        if a > b:
            out.append(f"[{sec}.{key}] 最小值 {a:g} 大于最大值 {b:g}")

    # 5) 阈值交叉检查
    hp_t, rearm_hp = _get("potion", "hp_threshold"), _get("potion", "rearm_hp")
    try:
        if hp_t is not None and rearm_hp and float(rearm_hp) < float(hp_t):
            out.append(f"[potion] rearm_hp({rearm_hp}) 低于 hp_threshold({hp_t}) "
                       f"-> 闩永远解不开, 会一直等到 retry 超时")
    except (TypeError, ValueError):
        pass

    # 6) AOE 配了数量却没配键
    if _get("mob", "aoe_key") in (None, "") and float(_get("mob", "aoe_min_mobs") or 0) > 0:
        pass        # 默认就是关的, 不算错误

    # 7) 模板文件在不在
    for sec, key in (("player", "name_template"), ("player", "bulb_template")):
        p = _get(sec, key)
        if p and not os.path.exists(str(p)):
            out.append(f"[{sec}.{key}] 文件不存在: {p}")

    # 8) 路线文件在不在（newmap 生效时 route.file 是官方图名镜像，不再查 legacy routes/）
    rp = _get("route", "file")
    _src = str(_get("route", "source") or "auto").strip().lower()
    _newmap_on = False
    if _src != "legacy":
        _nm = str(_get("route", "newmap_file") or
                  _get("world", "map_id") or "")
        if _nm and os.path.exists(os.path.join("config", "routes_new",
                                               f"{_nm}.json")):
            _newmap_on = True
    if _newmap_on:
        pass        # 新路线文件由 app 预检/route 加载负责；legacy route.file 不参与
    elif rp and not os.path.exists(os.path.join("routes", f"{rp}.json")):
        out.append(f"[route.file] 路线文件不存在: routes/{rp}.json")

    return out

class Session:
    """一次挂机会话: build -> countdown -> FarmLoop.run -> cleanup"""

    def __init__(self, cfg: dict, minutes: float = None, stop: threading.Event = None):
        self.cfg = cfg
        self.minutes = minutes
        self.stop = stop if stop is not None else threading.Event()
        self.loop = None
        self.cap = None
        self.inj = None
        self.error = None
        self.rc = 0
        self.done = threading.Event()

    def _license_gate(self) -> bool:
        """授权硬门 (P1)：UI / CLI / tools 任何入口起挂机都要过这里

        只读模式（未激活/到期/封禁/时间异常）时**不打开采集卡**、不注入，
        直接带明确原因退出 —— 剩下的预览/标定/统计功能照常可用。
        模块自身异常则放行（不能因为授权模块的 bug 把用户挡在门外）。
        """
        try:
            from core.license import allow_farm, status_line
            ok, st = allow_farm()
        except Exception as e:                     # noqa: BLE001
            print(f"[lic] 授权模块异常(放行): {e!r}")
            return True
        print(f"[lic] 授权状态: {status_line(st)} — {st.get('msg', '')}")
        if ok:
            return True
        self.error = RuntimeError(
            f"授权不足（{status_line(st)}）：{st.get('msg', '')}")
        self.rc = 3
        print(f"FAIL: {self.error}")
        return False

    def run(self) -> int:
        if not self._license_gate():
            try:
                self.done.set()
            except Exception:                      # noqa: BLE001
                pass
            return self.rc
        try:
            self._run_inner()
        except Exception as e:                     # noqa: BLE001 - 顶层兜底
            self.error = e
            self.rc = 2
            import traceback
            traceback.print_exc()
            print(f"FAIL: {e}")
            self._cleanup()
        finally:
            self.done.set()
        return self.rc

    # ---- 内部 ----
    def _auto_map(self, cap, dec) -> None:
        """抓几帧 -> 识别当前地图 -> 就地改 route.file / mob.map

        "刷图不是固定的": 人在哪张图, 路线和本图怪物清单就跟着换 —— 不用手改配置。
        认不出 (该图没存底图) 就沿用配置, 并提示怎么补底图。
        """
        try:
            from vision.mapid import MapIdentifier
        except Exception as e:  # noqa: BLE001
            print(f"[mapid] 地图识别不可用: {e!r}")
            return
        mi = MapIdentifier(verbose=True)
        cur = str(((self.cfg.get("route") or {}).get("file")) or "")
        if not mi.ready:
            print("[mapid] 没有可识别的地图底图 (routes/*_base.png) — 跳过自动识别")
            return
        best = None
        t0 = time.monotonic()
        while time.monotonic() - t0 < 6.0 and not self.stop.is_set():
            frame, _seq, _t = cap.latest()
            if frame is None:
                time.sleep(0.1)
                continue
            dec.update(frame)
            r = mi.identify_frame(frame, dec)
            if r["name"]:
                best = r
                break
            time.sleep(0.2)
        if best is None:
            print(f"[mapid] 没认出当前地图 — 沿用配置 {cur}"
                  f" (想自动识别: 到路线页为该图「保存(含底图)」一次)")
            return
        name = best["name"]
        if name == cur:
            print(f"[mapid] 当前地图 {name} (好匹配 {best['good']}) — 与配置一致")
            return
        print(f"[mapid] 当前地图 {name} (好匹配 {best['good']}, 次名 {best['second']}) "
              f"≠ 配置 {cur} — 自动切换路线与怪物清单")
        self._apply_map(name)

    def _apply_map(self, name: str) -> None:
        """换图: 改内存配置 + 回写 farm.yaml (ruamel 保留注释)"""
        self.cfg.setdefault("route", {})["file"] = name
        self.cfg.setdefault("mob", {})["map"] = name
        try:
            from ruamel.yaml import YAML
            y = YAML()
            y.width = 4096
            y.preserve_quotes = True
            with open("config/farm.yaml", encoding="utf-8") as f:
                data = y.load(f)
            data.setdefault("route", {})["file"] = name
            data.setdefault("mob", {})["map"] = name
            from core.configio import dump_yaml_atomic
            dump_yaml_atomic("config/farm.yaml", data, y)
        except Exception as e:  # noqa: BLE001
            print(f"[mapid] 回写 farm.yaml 失败 (本次运行仍生效): {e!r}")

    @staticmethod
    def _limit_cv_threads(cfg) -> None:
        """把 OpenCV 内部线程池压到 2 (默认是 CPU 核数)

        为什么: cv2 的 resize/cvtColor/Canny/matchTemplate 每次调用都会 fan out 到
        默认线程池, 这些线程**不归 Python 的 perfprobe 记账**, 却真吃 CPU ——
        用户机 [farm] cpu=560~620% 而分线程只有 ~150% 就是这个原因。
        """
        try:
            import cv2
            n = int((cfg.get("mob") or {}).get("cv_threads", 2) or 2)
            cv2.setNumThreads(max(1, min(8, n)))
            cv2.setUseOptimized(True)
            print(f"[perf] OpenCV 线程池限制为 {cv2.getNumThreads()} "
                  f"(mob.cv_threads; 0=默认)")
        except Exception as e:  # noqa: BLE001
            print(f"[perf] 限制 OpenCV 线程失败: {e!r}")

    def _run_inner(self) -> None:
        self._limit_cv_threads(self.cfg)
        # 共享采集实例: 预览和挂机读**同一条流**, 谁都不会抢设备。
        # (以前挂机自己 new 一个 CaptureThread -> 预览那边在跑时, 第二个 open 失败)
        cap = _shared_capture()
        self.cap = cap
        if not cap.acquire("farm"):
            raise RuntimeError("采集卡打开/暖机失败")
        # 挂机要满速: 预览的 10fps 限速只是"没人看时省 CPU", 不能把挂机也拖慢
        # (慢到 min_fps 以下 -> 门禁 fps_ok=False -> hold=gate -> 人物原地不动)
        try:
            cap.set_fps(None, "farm")
        except Exception:                          # noqa: BLE001
            pass

        # 输入后端: 按 input.backend 选 (kmbox 默认 / interception / auto)。
        # 原来直接 new Injector -> core/input_interception.py 从没被调用过,
        # farm.yaml 的 input.backend 配了也没用(死配置+死模块)。
        inj = None
        try:
            import yaml as _yaml
            from kmbox_universal import HidKey as _HidKey
            with open("config/keybinds.yaml", encoding="utf-8") as _f:
                _raw = _yaml.safe_load(_f) or {}
            _kb = {n: getattr(_HidKey, c) for n, c in _raw.items()
                   if isinstance(c, str)}
        except Exception as _e:  # noqa: BLE001
            print(f"[run] 读键位表失败(用默认后端): {_e!r}")
            _kb = {}
        try:
            from core.input_interception import make_input_backend
            inj, _bname, _bdetail = make_input_backend(self.cfg, _kb, verbose=True)
            print(f"[run] 输入后端: {_bname} ({_bdetail})")
        except Exception as _e:  # noqa: BLE001
            print(f"[run] 输入后端初始化失败, 回退 kmbox: {_e!r}")
            inj = None
        if inj is None:
            inj = Injector()
        if not inj.connect():
            # 只注销挂机消费方: 预览还在看就不关设备
            try:
                cap.release("farm")
            except Exception:                       # noqa: BLE001
                pass
            self.cap = None
            raise RuntimeError("kmbox 连接失败")
        self.inj = inj
        missing = [k for k in REQUIRED_KEYS if k not in inj.keys]
        if missing:
            raise RuntimeError(f"keybinds 缺少 {missing}")

        dec = Decision(WindowAnchor(), Extractor(), self.cfg)
        # 启动前先认地图: 人在哪张图就用哪张图的路线/怪物
        if bool((self.cfg.get("route") or {}).get("auto_map", True)):
            self._auto_map(cap, dec)
        m = self.cfg["macro"]
        print("config:", f"hp_t={self.cfg['potion']['hp_threshold']}",
              f"mp_t={self.cfg['potion']['mp_threshold']}",
              f"atk={m['attack_interval_ms']}ms±{m['attack_jitter']}",
              f"walk={'on' if m.get('walk_every_s') else 'off'}",
              f"minutes={self.minutes or '∞'}")
        print("3s 倒计时后开始 (停止=Ctrl+C 或 UI 停止按钮) ...")
        try:
            t_end = (time.monotonic() + self.minutes * 60.0
                     if self.minutes else None)
            first = True
            while not self.stop.is_set():
                if first:
                    for i in (3, 2, 1):
                        if self.stop.is_set():
                            break
                        print(f"  {i}...")
                        time.sleep(1)
                    first = False
                if self.stop.is_set():
                    break
                left = None
                if t_end is not None:
                    left = max(0.0, (t_end - time.monotonic()) / 60.0)
                    if left <= 0.0:
                        print("[farm] 到达设定时长, 停止")
                        break
                self.loop = FarmLoop(inj, cap, dec, self.cfg, stop=self.stop)
                ok = self.loop.run(minutes=left)
                self.rc = 0 if ok else 1
                changed = getattr(self.loop, "map_changed", None)
                try:
                    self.loop.close()
                except Exception:  # noqa: BLE001
                    pass
                self.loop = None
                if not changed or self.stop.is_set():
                    break
                # 运行中换图: 按新图重建 (路线 + 怪物清单 + 导航)
                print(f"[mapid] 按新地图重建: {changed}")
                self._apply_map(changed)
        except KeyboardInterrupt:
            print("\nABORT: 用户中止")
            self.rc = 3
        finally:
            print("stats:", self.loop.summary if self.loop is not None else "(已重载)")
        try:
            if self.loop is not None:
                _p = self.loop.stats_save()
                if _p:
                    print(f"[stats] 本次统计已落盘: {_p}")
        except Exception as _e:  # noqa: BLE001
            print(f"[stats] 落盘失败(忽略): {_e!r}")
            self._cleanup()

    def _cleanup(self) -> None:
        if self.loop is not None:
            try:
                self.loop.close()       # 关掉攻击/扫描线程 (否则每次会话都泄漏一个)
            except Exception:  # noqa: BLE001
                pass
        if self.inj is not None:
            try:
                self.inj.close()
            except Exception:
                pass
            self.inj = None
        if self.cap is not None:
            # 只注销挂机消费方 (预览仍可继续看); 没人用了才会真关设备
            try:
                self.cap.release("farm")
            except Exception:
                pass
            self.cap = None
