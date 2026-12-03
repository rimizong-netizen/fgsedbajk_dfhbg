# -*- coding: utf-8 -*-
"""P0-P2 四项(启动提速/配置校验/看护/预检)回归测试

[1] 配置静态校验: 真实配置 0 问题; 故意弄坏 -> 逐条命中 (区间/枚举/列表/交叉/文件)
[2] 启动预检: 返回列表且不抛; 键位/KMBox 字段名不再误报
[3] 会话看护 RestartPolicy: 退避/次数上限/窗口/稳定清零/正常结束不重启
[4] UI 接线: 异常结束 -> 排定自动重启; 手动停止 -> 不重启; F1/F5 已绑定
[5] 页面懒构建: 启动只建当前页, 其余页面点开才建
"""
import os
import queue
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("guard 失败")

from farm.runner import load_config, validate_config  # noqa: E402
from farm.supervisor import RestartPolicy  # noqa: E402

print("=" * 66)
cfg = load_config("config/farm.yaml")

# ---------------------------------------------------------------- [1]
print("[1] 配置静态校验")
probs = validate_config(cfg)
assert probs == [], f"真实配置不该有问题: {probs}"
print("    真实配置 0 问题")

bad = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cfg.items()}
bad["potion"] = dict(cfg["potion"], hp_threshold=1.5, rearm_hp=0.1)
bad["mob"] = dict(cfg["mob"], engine="xxx", detect_conf="abc",
                  aoe_min_mobs=99)
bad["macro"] = dict(cfg["macro"], jump_every_s=[60, 30])
bad["player"] = dict(cfg["player"], name_template="no/such/name.png")
bad["route"] = dict(cfg.get("route") or {}, file="不存在的图")
bp = validate_config(bad)
joined = "\n".join(bp)
for want in ("potion.hp_threshold", "mob.detect_conf", "mob.engine",
             "macro.jump_every_s", "rearm_hp", "player.name_template",
             "route.file"):
    assert want in joined, f"漏报 {want}:\n{joined}"
print(f"    弄坏配置 -> {len(bp)} 条, 区间/枚举/类型/列表/交叉/文件 全覆盖")

# ---------------------------------------------------------------- [2]
print("[2] 启动预检")
from ui.app import KingsmanUI  # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.update()
_pf = app._preflight(app._collect())
assert isinstance(_pf, list)
assert not any("kmbox.uuid" in p for p in _pf), f"KMBox 字段名误报: {_pf}"
print(f"    预检返回 {len(_pf)} 条 (本机 {_pf or '全部通过'})")

# ---------------------------------------------------------------- [3]
print("[3] 会话看护 RestartPolicy")
rp = RestartPolicy(enabled=True, max_attempts=2, window_s=600,
                   delays=(5, 15, 30), stable_s=100)
now = 1000.0
ok, delay, why = rp.should_restart(now, ran_for=10, rc=1)
assert ok and delay == 5 and "第 1 次" in why, (ok, delay, why)
ok, delay, _ = rp.should_restart(now + 10, ran_for=5, rc=0, error="boom")
assert ok and delay == 15, (ok, delay)
ok, _, why = rp.should_restart(now + 20, ran_for=5, rc=1)
assert not ok and "上限" in why, why
ok, delay, _ = rp.should_restart(now + 30, ran_for=999, rc=1)   # 稳定跑够 -> 清零
assert ok, "稳定运行够久后应重新允许重启"
ok, _, why = rp.should_restart(now + 40, ran_for=5, rc=0)
assert not ok and why == "正常结束", why
off = RestartPolicy(enabled=False)
assert off.should_restart(1.0, 1.0, 1)[0] is False
print("    退避 5/15 / 上限 / 稳定清零 / 正常结束不重启 / 可关 全部 OK")

# ---------------------------------------------------------------- [4]
print("[4] UI 接线 (异常结束自动重启 / 手动停止不重启 / 热键)")


class _FakeSession:
    def __init__(self, rc, err=None, stopped=False):
        self.rc = rc
        self.error = err
        self.stop = type("E", (), {"is_set": lambda self: stopped})()
        self.done = type("E", (), {"is_set": lambda self: True})()


def _run_poll(fake, supervisor):
    app.session = fake
    app.supervisor = supervisor
    app._done_ack = False
    app._session_t0 = time.monotonic() - 10
    app._poll_status_body()


sched = []
app.root.after = lambda ms, fn=None: sched.append((ms, fn))
_run_poll(_FakeSession(rc=3), RestartPolicy(max_attempts=3, delays=(5,)))
assert sched and sched[-1][1] == app._restart_session, sched
print(f"    异常结束 -> 排定 {sched[-1][0]}ms 后自动重启")

sched.clear()
_run_poll(_FakeSession(rc=0, stopped=True), RestartPolicy(max_attempts=3))
assert not sched, "手动停止不该自动重启"
print("    手动停止 -> 不重启")

assert app.root.bind("<F1>"), "F1 未绑定"
assert app.root.bind("<F5>"), "F5 未绑定"
print("    F1/F5 已绑定")

# ---------------------------------------------------------------- [5]
print("[5] 页面懒构建")
# 先关掉第一个 app: 同进程两个 Tk root 会让 PhotoImage 抢 _default_root
try:
    app.root.destroy()
except Exception:  # noqa: BLE001
    pass
app2 = KingsmanUI(queue.Queue())
app2.root.update()
_pending0 = len(app2._pending_pages)
_built0 = len(app2.nb._items) - _pending0
assert _pending0 >= 7, f"启动应只建 1~2 页, 实际待建 {_pending0}"
app2._goto_page("设置")
app2.root.update()
_pending1 = len(app2._pending_pages)
assert _pending1 < _pending0, f"点开设置页应把它建出来 (待建 {_pending0} -> {_pending1})"
print(f"    启动只建 {_built0} 页 / 待建 {_pending0} 页 -> 点开后待建 {_pending1} 页")

for a in (app, app2):
    try:
        a.root.destroy()
    except Exception:  # noqa: BLE001
        pass

print("=" * 66)
print("P0-P2 四项 全部 PASS")
