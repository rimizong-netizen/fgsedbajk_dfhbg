"""M3 动作原语: 走/跳/攻 — 每次注入前过锚点门, 高斯抖动拟人

- 抖动模型: 时长/间隔 ~ N(mu, 0.15*mu), 有下限保护 (跳/攻抖动更大)
- 门禁: gate_fn() -> (ok, conf); conf < 阈值 = 窗口丢失/遮挡 -> 跳过注入
- 统计: ops_ok / ops_skipped 供测试脚本判定 PASS
"""
import functools
import random
import threading
import time


def _serialized(fn):
    """把一次注入序列串行化 (2026-10-24 审查修 P1-1)。

    攻击线程(20Hz)和主循环/导航线程共用同一个 Primitives: 两个线程交替
    key_down/key_up 会让"账本"和真实按键失步 (方向键漏抬/漏按), 攻击键和
    跳跃键也可能同时按住。这里用 RLock 把每个公开序列整体串起来;
    嵌套调用 (walk_start -> _release_walk) 由 RLock 兜住。
    """
    @functools.wraps(fn)
    def _w(self, *a, **k):
        with self._lk:
            try:
                return fn(self, *a, **k)
            except Exception as e:                 # noqa: BLE001
                # KMBOX 应答错位/超时不该让整场挂机 FAIL：自救一次，本次动作作废
                name = getattr(fn, "__name__", "?")
                try:
                    inj = getattr(self, "inj", None)
                    if inj is not None and hasattr(inj, "resync"):
                        inj.resync(f"{name}: {type(e).__name__}")
                except Exception:                  # noqa: BLE001
                    pass
                print(f"[prim] {name} 注入异常（已跳过）: {type(e).__name__}: {e}")
                return False
    return _w


class Primitives:
    def __init__(self, injector, gate_fn):
        self.inj = injector
        self.gate = gate_fn
        self.rng = random.Random()
        self.ops_ok = 0
        self.ops_skipped = 0
        self._lk = threading.RLock()   # 注入序列串行化 (P1-1)
        self._held_dir = None
        self._held_climb = None
        self.up_guard = None          # 禁↑区回调（挂机主循环注入）
        self._up_block_log_t = 0.0      # 爬梯键 (up/down) 独立跟踪: 可与方向键同时按住
        self._held_pickup = False    # 自动拾取: 拾取键是否按着 (长按式)
        self.last_conf = 1.0
        self.direction_guard = None  # 返回 True 时暂时禁止导航方向注入
        self.last_direction_blocked = False

    def _jitter(self, ms: float, rel: float = 0.15, lo: float = 40.0) -> float:
        return max(lo, self.rng.gauss(ms, ms * rel))

    def _pass(self) -> bool:
        ok, conf = self.gate()
        self.last_conf = conf
        if not ok:
            self.ops_skipped += 1
            print(f"[gate] conf={conf:.3f} 门禁失败 -> 本次跳过")
        return ok

    def _direction_allowed(self, force: bool = False) -> bool:
        """方向注入守卫: 战斗转身保护窗内拒绝导航抢回方向键。"""
        self.last_direction_blocked = False
        if force or self.direction_guard is None:
            return True
        try:
            blocked = bool(self.direction_guard())
        except Exception:  # noqa: BLE001
            blocked = True
        if blocked:
            self.last_direction_blocked = True
            self.ops_skipped += 1
            return False
        return True

    @_serialized
    def release_direction(self) -> bool:
        """公开的方向键释放入口；爬梯键独立，不受影响。"""
        if not self._held_dir:
            return True
        try:
            return bool(self.inj.key_up(self._held_dir))
        finally:
            self._held_dir = None

    @_serialized
    def walk(self, direction: str, ms: float, force: bool = False) -> bool:
        if not self._direction_allowed(force):
            return False
        if not self._pass():
            return False
        d = self._jitter(ms)
        print(f"[walk] {direction} hold={d:.0f}ms")
        ok = self.inj.hold(direction, d)
        self.ops_ok += int(ok)
        return ok

    @_serialized
    def walk_tap(self, direction: str, ms: float, force: bool = False) -> bool:
        """有界方向轻触: 松开当前长按方向, 点按后把按键状态交还导航。"""
        if not self._direction_allowed(force):
            return False
        self.release_direction()
        if not self._pass():
            return False
        d = self._jitter(ms)
        print(f"[walk] {direction} tap={d:.0f}ms")
        ok = self.inj.hold(direction, d)
        self._held_dir = None
        self.ops_ok += int(ok)
        return ok

    @_serialized
    def jump(self, ms: float = 0.0) -> bool:
        """跳: ms>0 时用指定按住时长 (游戏: 跳键按得越久跳得越高越远;
        路线起跳要够高够远, 95ms 的小跳上不了高台阶 -> 落回原平台)"""
        if not self._pass():
            return False
        h = self._jitter(ms, 0.12, 40) if ms and ms > 0 else self._jitter(95, 0.25, 60)
        print(f"[jump] tap={h:.0f}ms")
        ok = self.inj.tap("jump", h)
        self.ops_ok += int(ok)
        return ok

    # ---- M7a 路线原语 ----
    @_serialized
    def down_jump(self, down_ms: float = 60.0, jump_ms: float = 90.0,
                  tail_ms: float = 40.0, *,
                  pre_neutral_ms: float = 0.0,
                  retry_enabled: bool = False,
                  retry_jump_hold_ms: float = 0.0,
                  post_neutral_ms: float = 0.0,
                  wait_land_ms: float = 0.0,
                  raw_y_fn=None, baseline_y=None,
                  drop_px: float = 3.0) -> bool:
        """下跳六阶段（V4/05）：
        1 pre-neutral → 2 ↓ 预压 → 3 ↓+Jump 首跳 → 4 raw Y 未下降>drop_px 时补跳
        → 5 保持 ↓ 后松 → 6 post-neutral / 等待着陆。

        兼容旧调用: down_ms/jump_ms/tail_ms 仍是 3 个主要时长；05 阶段参数
        由 route 配置传入。raw_y_fn/baseline_y 只有调用方给出时才启用补跳。
        """
        if not self._pass():
            return False
        ok1 = ok2 = False
        _jump_times = 0
        try:
            if pre_neutral_ms and pre_neutral_ms > 0:
                time.sleep(float(pre_neutral_ms) / 1000.0)
            ok1 = self.inj.key_down("down")
            time.sleep(max(0.0, float(down_ms)) / 1000.0)
            if ok1:                       # ↓ 没按下去就别按跳 (会变成普通跳)
                ok2 = self.inj.key_down("jump")
                _jump_times += 1
                time.sleep(max(0.0, float(jump_ms)) / 1000.0)
                self.inj.key_up("jump")
                # 阶段 4: raw 世界 Y 还没往下掉够 -> 保持 ↓ 再补按一次 Jump
                if (retry_enabled and raw_y_fn is not None
                        and baseline_y is not None):
                    _y = None
                    try:
                        _y = float(raw_y_fn())
                    except Exception:      # noqa: BLE001
                        _y = None
                    if _y is None or (_y - float(baseline_y)) < float(drop_px):
                        _ok3 = self.inj.key_down("jump")
                        ok2 = bool(ok2 and _ok3)
                        _jump_times += 1
                        time.sleep(max(0.0, float(retry_jump_hold_ms)) / 1000.0)
                        self.inj.key_up("jump")
                time.sleep(max(0.0, tail_ms) / 1000.0)
        finally:
            # 任何异常/超时都必须把 ↓ 抬起来, 否则角色会一直往下掉
            try:
                self.inj.key_up("jump")
            except Exception:  # noqa: BLE001
                pass
            try:
                self.inj.key_up("down")
            except Exception:  # noqa: BLE001
                pass
        ok = bool(ok1 and ok2)
        self.ops_ok += int(ok)
        if post_neutral_ms and post_neutral_ms > 0:
            time.sleep(float(post_neutral_ms) / 1000.0)
        if wait_land_ms and wait_land_ms > 0:
            time.sleep(float(wait_land_ms) / 1000.0)
        print(f"[drop] 下跳 ↓+跳 (down={bool(ok1)}, jump={bool(ok2)}, "
              f"runs={_jump_times}, wait={wait_land_ms:.0f}ms)")
        return ok

    @_serialized
    def climb(self, direction: str, ms: float) -> bool:
        """爬梯段式爆发 (仅离线回退路径使用; 实机走 climb_start 按住式)"""
        if not self._pass():
            return False
        d = self._jitter(ms, 0.12, 40)
        print(f"[climb] {direction} hold={d:.0f}ms")
        ok = self.inj.hold(direction, d)
        self.ops_ok += int(ok)
        return ok

    # ---------------- 禁↑区（隐藏传送门）底层拦截 ----------------
    # up_guard: 可选回调，返回 True 表示"当前不允许按 ↑"（由挂机主循环按黄点坐标判定）
    def _up_blocked(self, _why: str = "") -> bool:
        g = getattr(self, "up_guard", None)
        if not callable(g):
            return False
        try:
            blocked = bool(g())
        except Exception:                              # noqa: BLE001
            blocked = False
        if blocked:
            try:
                if getattr(self, "_held_climb", None):
                    self.inj.key_up(self._held_climb)
                    self._held_climb = None
            except Exception:                          # noqa: BLE001
                pass
            try:
                import time as _t
                now = _t.monotonic()
                if now - float(getattr(self, "_up_block_log_t", 0.0) or 0.0) > 5.0:
                    self._up_block_log_t = now
                    print(f"[guard] 禁↑区拦截：不按 ↑（{_why}）")
            except Exception:                          # noqa: BLE001
                pass
        return blocked

    @_serialized
    def climb_start(self, direction: str) -> bool:
        """按住 up/down **不放** (爬梯键独立跟踪: 可与方向键同时按住)。

        游戏(怀旧服)实测: 站着按住 ↑ 不会抓梯 (见 climb_mount); 挂上梯子后
        按住 ↑/↓ 才持续升降, 到目标高度才松 (对齐麦嘟嘟 _execute_climb)。
        """
        if str(direction).lower() == "up" and self._up_blocked("climb_start"):
            return False
        if self._held_climb == direction:
            return True
        if self._held_climb:
            self.inj.key_up(self._held_climb)
            self._held_climb = None
        if not self._pass():
            return False
        ok = self.inj.key_down(direction)
        self._held_climb = direction if ok else None
        if ok:
            print(f"[climb] {direction} 按住(持续, 到目标高度才松)")
        return bool(ok)

    @_serialized
    def climb_stop(self) -> None:
        """松开爬梯键 (到达/受击/超时/重抓/停止 任一退出路径都要调)"""
        if self._held_climb:
            self.inj.key_up(self._held_climb)
            self._held_climb = None

    @_serialized
    def climb_mount(self, direction: str, air_ms: float, climb_key: str = "up",
                    force: bool = False, hold_ms: float = None,
                    jitter: float = None) -> bool:
        """**跳抓**挂梯 (实测正确姿势): 朝梯子方向按住 + ↑/↓ 按住 + 起跳,
        空中保持方向; 段末只松方向, 爬梯键保持 (挂上后继续升降)。

        为什么不是站着按 ↑: 游戏(怀旧服)里站在梯子上/下方按 ↑ 不抓梯,
        必须在梯子下方左侧/右侧"朝梯子跳"的同时按 ↑ 才挂得上。
        """
        if str(climb_key or "up").lower() == "up" and self._up_blocked("climb_mount"):
            return False
        if not self._direction_allowed(force):
            return False
        # ⚠ 2026-10-25 关键 bug 修复: 这里原来写成 `if self._pass(): return False`
        # —— `_pass()` 返回 True 表示"门禁正常、可以注入"，于是**门禁正常时反而直接
        # 返回、一次都不跳**，门禁失败时才去跳。实机表现就是"跳抓只打日志，人既没跳
        # 也没抓"(日志里只有 [nav] 爬梯跳抓 #n，没有 [climb-mount])。
        if not self._pass():
            return False
        self.climb_start(climb_key)
        # 朝梯子方向按住 (与 climb_key 独立, 可同时按); direction=None = 原地跳
        if direction:
            if self._held_dir and self._held_dir != direction:
                self.inj.key_up(self._held_dir)
                self._held_dir = None
            if self._held_dir != direction:
                if not self.inj.key_down(direction):
                    # 2026-10-24 审查修: 早退时 climb_start 已按住爬梯键,
                    # 不松的话角色会一直挂在梯上(上/下不来)
                    self.climb_stop()
                    return False
                self._held_dir = direction
        elif self._held_dir:
            self.inj.key_up(self._held_dir)
            self._held_dir = None
        ok = False
        try:
            # hold_ms: 跳键按住时长 (越长跳越高)。梯子底比脚下高时需要长按,
            # 95ms 的短跳只上升 ~1 个路线 px, 够不到绳梯 (实机日志 y 只动 1px)
            # jitter=0: 抓梯用**固定**跳高 —— 原来 ±15%(±60ms) 随机,
            # 同一个梯子有时一次挂上、有时连跳 6 次都不挂 (高度不对就碰不到绳子)
            h = (self._jitter(float(hold_ms or 95.0), 0.15, 60)
                 if jitter is None else max(10.0, float(hold_ms or 95.0)))
            print(f"[climb-mount] {direction or '原地'}+{climb_key} jump tap={h:.0f}ms "
                  f"air={air_ms:.0f}ms")
            ok = self.inj.tap("jump", h)
            if ok:
                _air = (self._jitter(air_ms, 0.15, 50) if jitter is None
                        else float(air_ms))
                time.sleep(max(0.0, _air) / 1000.0)
        finally:
            # 只松方向, 爬梯键保持 (挂上后由 climb_start 的保持语义继续升降)
            # direction=None (原地跳) 时不能 key_up(None)
            if direction and self._held_dir == direction:
                self.inj.key_up(direction)
                self._held_dir = None
        self.ops_ok += int(ok)
        return ok

    @property
    def held_climb(self):
        """当前按住的爬梯键 (门禁暂停会松开, 导航据此重按)"""
        return self._held_climb

    @_serialized
    def jump_move(self, direction: str, air_ms: float,
                  force: bool = False) -> bool:
        """组合跳 (朝目标平台起跳): 方向按住 + 跳 tap + 空中保持 air_ms

        Game 起跳到另一平台必须方向+跳同按 (原地跳不位移); 方向保持时长
        决定跳跃弧远近。两键重叠仅此一段, try/finally 双键保底抬键 —
        串行不变式: 无跨迭代并行长按 (方向在此段内按住, 段完即抬)。
        """
        if not self._direction_allowed(force):
            return False
        if not self._pass():
            return False
        # 与 walk_start 一致的按键跟踪: 避免 _held_dir 与真实按键失同步
        if self._held_dir and self._held_dir != direction:
            self.inj.key_up(self._held_dir)
            self._held_dir = None
        if self._held_dir != direction:
            if not self.inj.key_down(direction):
                return False
            self._held_dir = direction
        ok = False
        try:
            h = self._jitter(95, 0.25, 60)
            print(f"[jump+{direction}] tap={h:.0f}ms air={air_ms:.0f}ms")
            ok = self.inj.tap("jump", h)
            if ok:
                # 空中保持方向 (延长弧线); 段后回闭环 -> 有界松手
                time.sleep(max(0.0, self._jitter(air_ms, 0.15, 50)) / 1000.0)
        finally:
            self.inj.key_up(direction)
            self._held_dir = None
        self.ops_ok += int(ok)
        return ok

    @_serialized
    def hold_key(self, name: str, ms: float = 1000.0) -> bool:
        """固定长按: 按下 -> 保持 ms -> 抬起 (buff 技能用)

        与 key_tap 的区别: key_tap 是短按 (手感抖动), 这里是**固定**长按,
        时长不抖动 —— buff 技能要按住 1 秒才生效, 抖动了可能读条不足。
        inj.hold() 内部 sleep 时**不持锁**, 期间攻击线程照常发 tap;
        抬起放在 finally 里, 中途异常也不会卡住一个物理键。
        """
        if not self._pass():
            return False
        h = max(50.0, min(5000.0, float(ms)))
        print(f"[buff] {name} 长按 {h:.0f}ms")
        ok = bool(self.inj.hold(name, h))
        if ok:
            self.ops_ok += 1
        else:
            print(f"[buff] {name} 长按失败 (后端拒绝/抬起失败)")
        return ok

    @_serialized
    def key_tap(self, name: str, ms: float = 90.0) -> bool:
        """通用单键短按 (传送门按上键 / 瞬移技能键)"""
        if str(name).lower() in ("up", "8") and self._up_blocked("key_tap"):
            return False
        if not self._pass():
            return False
        h = self._jitter(ms, 0.2, 50)
        print(f"[key] {name} tap={h:.0f}ms")
        ok = self.inj.tap(name, h)
        self.ops_ok += int(ok)
        return ok

    @_serialized
    def attack(self, n: int = 1, interval_ms: float = 450) -> bool:
        all_ok = True
        for i in range(n):
            if not self._pass():
                return False
            h = self._jitter(85, 0.3, 55)
            # 2026-11-23: 攻击日志降噪 —— 打怪时每次 tap 都打印会每秒刷十来条,
            # Tk 日志面板被拖慢。改为每 20 次或每 2 秒汇总一条。
            _now = time.monotonic()
            _st = getattr(self, "_atk_log", None)
            if _st is None:
                _st = self._atk_log = {"n": 0, "ms": 0.0, "t": _now}
            _st["n"] += 1
            _st["ms"] += float(h)
            if _st["n"] >= 20 or _now - _st["t"] >= 2.0:
                print(f"[attack] {_st['n']} 次 tap 均 {_st['ms'] / _st['n']:.0f}ms "
                      f"(本次 {i + 1}/{n})")
                _st.update({"n": 0, "ms": 0.0, "t": _now})
            ok = self.inj.tap("attack", h)
            self.ops_ok += int(ok)
            all_ok = all_ok and ok
            if i < n - 1:
                gap = self._jitter(interval_ms, 0.18, 150)
                print(f"          gap={gap:.0f}ms")
                time.sleep(gap / 1000.0)
        return all_ok

    # ---- 连续走 (按住方向键, 不松开; 每 tick 视觉闭环) ----
    @_serialized
    def walk_start(self, direction: str, force: bool = False) -> bool:
        if not self._direction_allowed(force):
            return False
        if self._held_dir == direction:
            return True
        self.release_direction()
        if not self._pass():
            return False
        ok = self.inj.key_down(direction)
        self._held_dir = direction if ok else None
        return bool(ok)

    @_serialized
    def walk_repress(self, direction: str, force: bool = False) -> bool:
        """强制重发方向键: 卡死时游戏侧按键可能已丢失, 而 walk_start 对同向
        不重发 (麦嘟嘟 WALK_STUCK_REPRESS)"""
        if not self._direction_allowed(force):
            return False
        self.release_direction()
        if not self._pass():
            return False
        ok = self.inj.key_down(direction)
        self._held_dir = direction if ok else None
        return bool(ok)

    @_serialized
    def walk_stop(self) -> None:
        self.release_direction()
        self.climb_stop()            # 爬梯键一并松开 (门禁暂停/停止路径不会漏键)

    @property
    def held_dir(self):
        """当前按住的方向键 (供导航判断"是否还按着", 门禁暂停会松手)"""
        return self._held_dir

    # ---- 自动拾取 (对齐 KING _tick_auto_pickup: 长按拾取键, 由游戏自己连捡) ----
    @_serialized
    def pickup_hold(self, on: bool) -> bool:
        """长按/松开拾取键 (键位 = keybinds.yaml 的 pickup, 你的 Z)。

        为什么长按而不是点按: 游戏里**按住**拾取键会持续捡, 一路走过去就一路捡,
        不用识别物品(模板法没有 item 类 -> 关了 YOLO 就等于不工作)。KING 就是
        这么做的(反汇编 _tick_auto_pickup: 怪不在攻击范围内就 key_down 长按)。
        按键是逐个上报的, 长按拾取键**不会**挡住方向键/攻击键(可同时按住)。
        门禁/暂停时一律松开 (窗口丢失还按着键没意义)。
        """
        if on:
            if self._held_pickup:
                return True
            if not self._pass():
                self.pickup_hold(False)
                return False
            ok = self.inj.key_down("pickup")
            self._held_pickup = bool(ok)
            return bool(ok)
        if not self._held_pickup:
            return True
        self.inj.key_up("pickup")
        self._held_pickup = False
        return True
