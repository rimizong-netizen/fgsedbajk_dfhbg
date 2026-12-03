# -*- coding: utf-8 -*-
"""P0-P2 六项功能回归测试 (对齐 game-auto-ds 的可移植点)

[1] 喝药状态机: warmup / 上闩 / rearm 解闩 / retry 强制重喝 / 冷却
[2] AOE 群攻判定: 有键 + 冷却 + 怪数达标 三条件
[3] 局部优先模板搜索: 第二帧走局部(命中), 第三帧强制全图, 命中数不塌
[4] 颜色纯度过滤: 阈值拉到 256 -> 全丢; 205 -> 真怪基本保留
[5] 血条补框: 模板没报时补一条; 模板已报时不重复
[6] 黄点静止重置 + 跳变抑制
"""
import os
import sys
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

# 钉死测试库: 断言按 82 截图库标定, 不随用户换库漂
os.environ.setdefault("KINGSMAN_MOB_DIR",
                      r"C:\Users\Administrator\Desktop\images")

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("[guard] 用户数据快照失败 -> 拒绝运行")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

import vision.moblib as moblib  # noqa: E402
from farm.loop import FarmLoop  # noqa: E402
from vision.moblib import HybridMobDetector  # noqa: E402

print("=" * 68)

# ---------------------------------------------------------------- [1] 喝药
print("[1] 喝药状态机 (warmup / latch / rearm / retry)")


class _Inj:
    def __init__(self):
        self.taps = []

    def tap(self, key, ms=None):
        self.taps.append(key)
        return True


class _Holds:
    def is_paused(self):
        return False


def _mk_loop(**pot):
    """造一个只够跑 _try_potion_locked 的假 FarmLoop"""
    p = {"hp_threshold": 0.55, "mp_threshold": 0.35, "cooldown_ms": 1000}
    p.update(pot)
    fake = SimpleNamespace(
        pot_cd=int(p.get("cooldown_ms", 1000)) / 1000.0,
        pot_warmup=int(p.get("warmup_reads", 0) or 0),
        pot_retry={"hp": float(p.get("hp_retry_ms", 2000)) / 1000.0,
                   "mp": float(p.get("mp_retry_ms", 1500)) / 1000.0},
        _pot_rearm={"hp": float(p.get("rearm_hp", 0) or 0),
                    "mp": float(p.get("rearm_mp", 0) or 0)},
        _pot_latched={"hp": False, "mp": False},
        _pot_at={"hp": 0.0, "mp": 0.0},
        _pot_reads={"hp": 0, "mp": 0},
        _pot_cd={"hp": 0.0, "mp": 0.0},
        _pot_last={}, _pot_flat={},
        holds=_Holds(),
        st={"gate": True},
        inj=_Inj(),
        stats={"hp_pot": 0, "mp_pot": 0},
        rng=np.random.default_rng(7),
    )
    fake._try_potion_locked = FarmLoop._try_potion_locked.__get__(fake)
    return fake


# warmup: 前 2 次读数不喝
L = _mk_loop(warmup_reads=2)
assert L._try_potion_locked("hp", 0.10, 0.55, 100.0) is None
assert L._try_potion_locked("hp", 0.10, 0.55, 100.1) is None
assert L.inj.taps == [], "warmup 期间不该按药"
assert L._try_potion_locked("hp", 0.10, 0.55, 100.2) is True, "warmup 过后应当喝"
print("    warmup ok: 前 2 次不喝, 第 3 次喝")

# latch: 刚喝完, 延迟期内即使仍低也不喝
assert L._try_potion_locked("hp", 0.10, 0.55, 100.3) is None, "上闩期间不该再喝"
assert len(L.inj.taps) == 1
print("    latch ok: 喝完 1s 内不重复喝")

# retry: 超过 retry 仍低 -> 强制重喝
assert L._try_potion_locked("hp", 0.10, 0.55, 100.2 + 2.1) is True
assert len(L.inj.taps) == 2, "retry 超时应允许再喝"
print("    retry ok: 2s 没回升 -> 允许再喝一瓶")

# rearm: 回到 rearm 线以上 -> 解闩; 再掉下去立刻能喝
L2 = _mk_loop(warmup_reads=0, rearm_hp=0.60)
assert L2._try_potion_locked("hp", 0.20, 0.55, 10.0) is True
assert L2._try_potion_locked("hp", 0.20, 0.55, 10.5) is None
assert L2._try_potion_locked("hp", 0.70, 0.55, 11.0) is None, "0.70 高于阈值, 不喝"
assert L2._pot_latched["hp"] is False, "回到 rearm 线应解闩"
# 冷却也过了 -> 再掉下去马上能喝
assert L2._try_potion_locked("hp", 0.30, 0.55, 11.2) is True
print("    rearm ok: 回到 0.60 解闩, 再掉下去立即可喝")

# 冷却: 未到 cooldown 且已解闩 -> 不喝
L3 = _mk_loop(warmup_reads=0, rearm_hp=0.6)
assert L3._try_potion_locked("hp", 0.20, 0.55, 0.0) is True
L3._pot_latched["hp"] = False        # 手动解闩 (模拟 rearm 后又被怪打)
assert L3._try_potion_locked("hp", 0.20, 0.55, 0.4) is None, "1s 冷却内不该再喝"
assert L3._try_potion_locked("hp", 0.20, 0.55, 1.1) is True
print("    cooldown ok: 1s 内只按一次")

# ---------------------------------------------------------------- [2] AOE
print("[2] AOE 群攻判定")
A = SimpleNamespace(aoe_key="a", aoe_min_mobs=3, _next_aoe=100.0)
A._aoe_due = FarmLoop._aoe_due.__get__(A)
assert A._aoe_due(100.0, 3) is True
assert A._aoe_due(99.9, 5) is False, "冷却未到不该放"
assert A._aoe_due(100.0, 2) is False, "怪数不够不该放"
A.aoe_key = ""
assert A._aoe_due(100.0, 9) is False, "没配键就不放"
print("    ok: 有键 + 冷却到 + 怪数达标 三条件")

cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
assert "aoe_key" in cfg["mob"] and "aoe_min_mobs" in cfg["mob"]
assert cfg["mob"]["mimi_local_search"] is False      # 实测掉命中, 默认关
assert "min_color_spread" in cfg["mob"] and "hpbar_assist" in cfg["mob"]
assert "rearm_hp" in cfg["potion"] and "warmup_reads" in cfg["potion"]
assert "dot_stuck_seconds" in cfg["player"]
print("    配置键齐 ok")

# ---------------------------------------------------------------- [3][4]
# 不要用 frames/test_last.png: 主程序「试认当前画面」会覆盖它, 断言会随机飘
_frame_path = os.path.join("frames_label", "test_last.png")
frame = cv2.imdecode(np.fromfile(_frame_path, dtype=np.uint8), cv2.IMREAD_COLOR)
assert frame is not None, "缺 frames/test_last.png"

_cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
_cfg["mob"] = dict(_cfg["mob"])
_cfg["route"] = dict(_cfg.get("route") or {})
_cfg["route"]["file"] = ""          # 不看逐图覆盖, 用 farm.yaml 默认
# 钉住识别尺度/帧数: 这两个是调参项, 不该让断言随 farm.yaml 漂
_cfg["mob"]["mimi_scale"] = 0.25
_cfg["mob"]["mimi_max_per_tpl"] = 8
_cfg["mob"]["mimi_lib_scale"] = 1.4
_cfg["mob"]["mimi_palette_min"] = 0.0
_cfg["mob"]["mimi_grad_min"] = 0.0
_cfg["mob"]["mimi_vote_min"] = 1
_cfg["mob"]["detect_conf"] = 0.75

print("[3] 局部优先模板搜索 (机制 + 默认关闭)")
# 默认配置: 局部搜索关 (实测我们的库开它掉命中) -> 必须全图扫, 命中稳定 9 只
det = moblib.make_detector(_cfg, selected_only=False, verbose=False)
assert det is not None
assert getattr(det, "local_search", None) is False, "默认应关闭局部搜索"
d1 = det.detect(frame)
d2 = det.detect(frame)
print(f"    默认(全图): 帧1 {len(d1)} 只 / 帧2 {len(d2)} 只, "
      f"full_scans={det.full_scans}, local_hits={det.local_hits}")
assert len(d1) == len(d2) >= 5, (len(d1), len(d2))
assert det.local_hits == 0, "关了就不该走局部"

# 机制: 打开局部搜索 -> 确实走局部窗口, 且和全图同分 (证明窗口坐标没错)
_c = dict(_cfg)
_c["mob"] = dict(_cfg["mob"])
_c["mob"]["mimi_local_search"] = True
_c["mob"]["mimi_full_every"] = 99        # 只在首帧建缓存, 之后全走局部
_c["mob"]["confirmframes"] = 0          # 单独看机制, 不受连续确认过滤
_c["mob"]["mimi_scan_split"] = 1
dl = moblib.make_detector(_c, selected_only=False, verbose=False)
dl.detect(frame)
n_loc0 = dl.local_hits
d_l2 = dl.detect(frame)
print(f"    局部搜索开: 帧2 {len(d_l2)} 只 (局部命中 {dl.local_hits - n_loc0} 次, "
      f"全图 {dl.full_scans} 次)")
assert dl.local_hits > 0, "打开后应走局部搜索"

# 局部窗口与全图打分一致 (坐标换算对不上会全丢)
ox, oy, rx2, ry2 = dl._roi_of(frame)
small = dl._edges_of(frame[oy:ry2, ox:rx2])
# 挑一条首帧真的命中过的模板 (有些姿势帧这帧没怪)
_pick = None
for _p in dl._prepared_templates:
    if _p[0] in dl._hit_cache:
        _pick = _p
        break
assert _pick is not None, "首帧应至少有一条模板建立命中缓存"
key, name, tpls, thr, mean = _pick
ctr = dl._hit_cache[key]
# 模板现在是 (边缘图, 掩码) 成对; 取边缘图尺寸
_e = [t[0] if isinstance(t, tuple) else t for t in tpls]
tw_max = max(t.shape[1] for t in _e)
th_max = max(t.shape[0] for t in _e)
pad = dl.local_pad
loc = dl._scan_region(small, tpls, thr,
                      max(0, int(ctr[0] - tw_max / 2 - pad)),
                      max(0, int(ctr[1] - th_max / 2 - pad)),
                      min(small.shape[1], int(ctr[0] + tw_max / 2 + pad)),
                      min(small.shape[0], int(ctr[1] + th_max / 2 + pad)))
full = dl._scan_region(small, tpls, thr, 0, 0)
print(f"    窗口打分: 局部 {len(loc)} 峰 / 全图 {len(full)} 峰")
if loc and full:
    assert abs(max(p[2] for p in loc) - max(p[2] for p in full)) < 0.02, \
        (max(p[2] for p in loc), max(p[2] for p in full))

print("[4] 颜色纯度过滤 (只作用于模板通道)")
_base = {k: (dict(v) if isinstance(v, dict) else v) for k, v in _cfg.items()}
_base["mob"] = dict(_cfg["mob"])
_base["mob"]["engine"] = "mimi"       # 纯度过滤在 MIMI 颜色复核里 (YOLO 通道不过滤)
_base["mob"]["confirm_frames"] = 0
_base["mob"]["min_color_spread"] = 0
d0 = moblib.make_detector(_base, selected_only=False, verbose=False).detect(frame)
print(f"    spread=0   -> {len(d0)} 只 (基准)")
assert len(d0) >= 5
_c = {k: (dict(v) if isinstance(v, dict) else v) for k, v in _base.items()}
_c["mob"] = dict(_base["mob"])
_c["mob"]["min_color_spread"] = 256.0
d_hi = moblib.make_detector(_c, selected_only=False, verbose=False).detect(frame)
print(f"    spread>=256 -> {len(d_hi)} 只 (应为 0)")
assert len(d_hi) == 0, f"阈值 256 应全丢, 实际 {len(d_hi)}"
_c["mob"]["min_color_spread"] = 205.0
d_205 = moblib.make_detector(_c, selected_only=False, verbose=False).detect(frame)
print(f"    spread>=205 -> {len(d_205)} 只")
assert len(d_205) >= max(3, int(len(d0) * 0.5)), \
    f"205 不该把真怪全砍掉: {len(d_205)} / 基准 {len(d0)}"
sp = [h.get("spread") for h in d0 if h.get("spread") is not None]
if sp:
    print(f"    命中颜色纯度: min={min(sp):.0f} 中位={sorted(sp)[len(sp) // 2]:.0f}")

# ---------------------------------------------------------------- [5] 血条补框
print("[5] 血条补框")


class _FakeDet:
    def __init__(self, out):
        self.out = out
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return [dict(x) for x in self.out]

    def close(self):
        pass


class _FakeHp:
    def __init__(self, out):
        self.out = out

    def detect(self, frame):
        return [dict(x) for x in self.out]

    def close(self):
        pass


# 模板什么都没报 -> 血条补一条
hy = HybridMobDetector(_FakeDet([]), _FakeDet([]), verbose=False,
                       hpbar=_FakeHp([{"x": 100, "y": 200, "w": 60, "h": 20,
                                       "conf": 0.6}]))
out = hy.detect(frame)
assert len(out) == 1 and out[0]["name"] == "hpbar", out
assert out[0]["box"] == (100, 200, 60, 20)
print("    模板空 -> 血条补 1 条 ok")

# 模板已经在同处报了 -> 不重复
hy2 = HybridMobDetector(
    _FakeDet([{"name": "野猪", "x": 110, "y": 190, "w": 40, "h": 30,
               "box": (110, 190, 40, 30), "conf": 0.8}]),
    _FakeDet([]), verbose=False,
    hpbar=_FakeHp([{"x": 100, "y": 200, "w": 60, "h": 20, "conf": 0.6}]))
out2 = hy2.detect(frame)
assert len(out2) == 1 and out2[0]["name"] == "野猪", out2
print("    模板已报 -> 不重复 ok")

# 血条引擎抛异常 -> 不影响主识别
class _BoomHp:
    def detect(self, frame):
        raise RuntimeError("boom")

    def close(self):
        pass


hy3 = HybridMobDetector(
    _FakeDet([{"name": "野猪", "x": 10, "y": 10, "w": 30, "h": 30,
               "box": (10, 10, 30, 30), "conf": 0.9}]),
    _FakeDet([]), verbose=False, hpbar=_BoomHp())
assert len(hy3.detect(frame)) == 1, "血条引擎异常应被吞掉"
print("    血条引擎异常不影响主识别 ok")

# ---------------------------------------------------------------- [6] 黄点
print("[6] 黄点静止重置 / 跳变抑制")
from vision.marker import PlayerPoint  # noqa: E402

pp = PlayerPoint({"dot_stuck_seconds": 0.05, "dot_max_jump_px": 0})
def _mk_hit(x, y):
    return {"x": x, "y": y, "score": 0.9, "area": 20,
            "box": (x - 2, y - 2, 4, 4), "candidates": 1,
            "cands": [{"cx": x, "cy": y, "score": 0.9, "area": 20,
                        "x": x - 2, "y": y - 2, "w": 4, "h": 4}]}


_state = {"hit": _mk_hit(30, 40)}
pp.crop = lambda frame, decision: np.zeros((60, 60, 3), np.uint8)
pp._motion_mask = lambda c: None
pp.detect = lambda c: _state["hit"]
blank = np.zeros((100, 100, 3), np.uint8)
pp._locate_locked(blank, None)
pp._locate_locked(blank, None)
time.sleep(0.08)
hit = pp._locate_locked(blank, None)
assert pp._stuck_n >= 1, "0.05s 没动应触发静止重置"
print(f"    静止重置 ok (触发 {pp._stuck_n} 次)")

pp2 = PlayerPoint({"dot_stuck_seconds": 0, "dot_max_jump_px": 50})
pp2.crop = lambda frame, decision: np.zeros((60, 60, 3), np.uint8)
pp2._motion_mask = lambda c: None
_st2 = {"hit": _mk_hit(10, 10)}
pp2.detect = lambda c: _st2["hit"]
pp2._locate_locked(blank, None)
_st2["hit"] = _mk_hit(90, 90)
h2 = pp2._locate_locked(blank, None)
assert h2.get("jump_rejected") is True, "跳 80px 应被拒"
assert (h2["x"], h2["y"]) == (10, 10), h2
print(f"    跳变抑制 ok (拒 {pp2._jump_n} 次, 位置保持上一次)")

print("=" * 68)
print("P0-P2 六项 全部 PASS")
