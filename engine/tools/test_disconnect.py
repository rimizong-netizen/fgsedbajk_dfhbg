# -*- coding: utf-8 -*-
"""掉线自动检测 (第1步: 检测 + 点【确定】) 的离线测试

三层: HP/MP/EXP 冻住 -> 疑似(零成本) -> 限流模板确认 -> 点【确定】(回车优先,
不行再点鼠标) -> 停机让人手动登录。本测试不碰采集卡/kmbox/真实数据。
用法: python tools/test_disconnect.py
"""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from farm.loop import FarmLoop  # noqa: E402
from vision.disconnect import DisconnectDetector  # noqa: E402


def _dialog(h=260, w=420):
    """合成一张"掉线对话框"模板 (木牌底 + 文本条 + 下方确定按钮)"""
    img = np.full((h, w), 205, np.uint8)
    img[30:60, 40:w - 40] = 60                     # 文本
    img[h - 60:h - 20, int(w * 0.32):int(w * 0.68)] = 150   # 按钮条
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def test_detector():
    tpl = _dialog()
    tmp = tempfile.mkdtemp()
    tp = os.path.join(tmp, "disconnect.png")
    cv2.imwrite(tp, tpl)

    frame = np.full((1080, 1920, 3), 40, np.uint8)
    frame[400:660, 900:1320] = tpl                  # 对话框在 (900,400)
    dd = DisconnectDetector({"conf": 0.7}, template_path=tp)
    assert dd.exists, "模板应加载"
    hit = dd.locate(frame)
    assert hit is not None, "应认出对话框"
    assert abs(hit["x"] - 900) <= 4 and abs(hit["y"] - 400) <= 4, hit
    noise = np.full((1080, 1920, 3), 40, np.uint8)
    assert dd.locate(noise) is None, "噪声帧不该认出对话框"
    # best(): 不套阈值 -> 噪声帧也要给出分数 (自检/诊断用, 判断模板截得对不对)
    nb = dd.best(noise)
    assert nb is not None and nb["conf"] < 0.7, nb
    hb = dd.best(frame)
    assert hb is not None and hb["conf"] >= 0.7 and abs(hb["x"] - 900) <= 4, hb
    dd_hi = DisconnectDetector({"conf": 0.999}, template_path=tp)
    assert dd_hi.locate(noise) is None, "噪声帧不该过阈值"
    assert dd_hi.best(noise) is not None, "best() 不受阈值影响 (诊断要能看到真实分)"
    dd2 = DisconnectDetector({}, template_path=os.path.join(tmp, "nope.png"))
    assert not dd2.exists and dd2.locate(frame) is None, "无模板应安全返回 None"
    print(f"[1] 检测器 PASS  conf={hit['conf']:.2f} @({hit['x']},{hit['y']})  "
          f"best() 诊断可用")


class FakeInj:
    def __init__(self):
        self.ops = []
        self.mouse_settle = 0.0          # _click_precise 会等这个
        self._pos = (0, 0)

    def press_enter(self, ms=90):
        self.ops.append(("enter",))
        return True

    def press_tab(self, ms=60):
        self.ops.append(("tab",))
        return True

    def press_dir(self, dirn, ms=60):
        self.ops.append(("dir", dirn))
        return True

    def type_text(self, text, delay_ms=80):
        self.ops.append(("type", text))
        return True

    def click_at(self, x, y, button="left", ms=60):
        self.ops.append(("click", round(x), round(y)))
        return True

    # ---- 闭环点击三件套 (模拟"撞角->相对移动->原地点击"的坐标账本) ----
    def abs_move_to(self, x, y):
        """慢撞角 + 小步到位 (真机实现); 测试里只记位置"""
        self._pos = (int(x), int(y))
        self.ops.append(("abs_move", int(x), int(y)))
        return True

    def home_cursor(self):
        self._pos = (0, 0)
        self.ops.append(("home",))
        return True

    def move_rel(self, dx, dy):
        self._pos = (self._pos[0] + int(dx), self._pos[1] + int(dy))
        self.ops.append(("move_rel", int(dx), int(dy)))
        return True

    def click_here(self, button="left", ms=60):
        self.ops.append(("click", self._pos[0], self._pos[1]))
        return True

    def tap(self, name, ms=95.0):
        self.ops.append(("tap", name))
        return True

    def key_down(self, name):
        self.ops.append(("down", name))
        return True

    def key_up(self, name):
        self.ops.append(("up", name))
        return True

    def hold(self, name, ms):
        return True


class StubCap:
    def latest(self):
        return None, 0, 0.0

    def stop(self):
        pass


def _loop(with_tpl=True, auto_login=False):
    tmp = tempfile.mkdtemp()
    tp = os.path.join(tmp, "disconnect.png")
    if with_tpl:
        cv2.imwrite(tp, _dialog())
    cfg = {
        "potion": {"hp_threshold": 0.5, "mp_threshold": 0.3, "cooldown_ms": 1000},
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18,
                  "jump_every_s": [2, 4], "walk_ms": 300,
                  "break_every_s": [600, 900], "break_s": [1, 2]},
        "safety": {}, "mob": {}, "route": {}, "watchdog": {}, "features": {},
        "reconnect": {"enabled": True, "template": tp, "conf": 0.7,
                      "freeze_s": 2.0, "check_gap_s": 1.0,
                      "auto_login": auto_login, "pwd_delay_s": 0.1,
                      "login_timeout_s": 1.0},
    }
    lp = FarmLoop(FakeInj(), StubCap(), None, cfg)
    lp.st = {"conf": 1.0, "gate": True, "state": "OPEN",
             "hp": 0.70, "mp": 0.50, "exp": 0.10}
    lp.holds.resume_all()          # 初始化时挂上的 gate 等来源 -> 清干净,
                                   # 免得和本测试的 disconnect 来源混在一起
    return lp


def _frame_with_dialog():
    f = np.full((1080, 1920, 3), 40, np.uint8)
    f[400:660, 900:1320] = _dialog()
    return f


def test_freeze_gate():
    """层1: 数值在变 -> 一次都不查; 冻住够久 -> 疑似 -> 模板确认 -> 回车"""
    lp = _loop()
    assert getattr(lp, "_recon_on", False), "有模板应启用掉线检测"
    fr = _frame_with_dialog()
    t = 1000.0
    # 数值在变 -> 一次都不该有动作
    for i in range(6):
        lp.st["hp"] = 0.70 - i * 0.01
        lp._tick_disconnect(fr, t)
        t += 1.0
    assert lp.inj.ops == [], f"数值在变不该有任何动作: {lp.inj.ops}"
    # 冻住够久 -> 单次 tick 应回车并进入复查阶段, 同时**暂停注入**(不停机)
    lp.st["hp"] = 0.70
    lp._recon_last = (0.70, 0.50, 0.10)
    lp._recon_t = 1000.0
    lp._recon_next = 0.0
    r = lp._tick_disconnect(fr, 1000.0 + 2.5)   # 冻了 2.5s > freeze_s 2.0
    assert r is None
    assert ("enter",) in lp.inj.ops, f"确认掉线后应回车: {lp.inj.ops}"
    assert lp._recon_stage == "verify_confirm", lp._recon_stage
    assert lp.holds.is_paused(), "确认掉线应暂停注入 (而不是停机)"
    print("[2] 层1 冻结门槛 PASS  (变->不查; 冻住->回车+暂停)")


def test_click_fallback():
    """回车没关掉对话框 -> 点对话框下半部的【确定】; 自动登录关 -> 交还给人并恢复注入"""
    lp = _loop()
    fr = _frame_with_dialog()
    lp._recon_last, lp._recon_t = (0.70, 0.5, 0.1), 1000.0
    lp._recon_stage = "verify_confirm"
    lp._recon_until = 2000.0
    lp.holds.pause("disconnect")
    r = lp._tick_disconnect(fr, 2000.0)
    assert r is None and lp._recon_stage == "verify_confirm2", (r, lp._recon_stage)
    clicks = [o for o in lp.inj.ops if o[0] == "click"]
    assert clicks, f"回车没生效应改点鼠标: {lp.inj.ops}"
    x, y = clicks[0][1], clicks[0][2]
    assert 900 < x < 1320 and 400 < y < 660, f"点击位置应在对话框内: {clicks}"
    assert y > 400 + 260 * 0.7, f"应点对话框下半部的【确定】按钮: {y}"
    # 复查: 自动登录关着 -> 交还给人 + 恢复注入 (不停机, 让人能手动登录)
    lp._recon_until = 3000.0
    assert lp._tick_disconnect(np.full((1080, 1920, 3), 40, np.uint8), 3000.0) is None
    assert lp._recon_stage is None and not lp.holds.is_paused(), "应交还并恢复注入"
    print(f"[3] 点鼠标兜底 PASS  click=({x},{y}) -> 交还给人 + 恢复注入")


def test_auto_reconnect_flow():
    """自动重连: 确定 -> 等登录界面(**不打字**) -> 大区/频道/角色 -> 游戏回来 -> 恢复挂机

    账号密码交给游戏内「自动登录」; 本工具一个字符都不打。
    """
    lp = _loop(auto_login=True)
    lp._rl_server = lp._rl_channel = lp._rl_char = 0        # 不选 -> 直接等游戏回来
    fr = _frame_with_dialog()
    lp._recon_last, lp._recon_t = (0.70, 0.5, 0.1), 1000.0
    lp._recon_stage = "verify_confirm"
    lp._recon_until = 2000.0           # 复查时对话框已消失 -> 进入"等登录界面"
    lp.holds.pause("disconnect")
    lp.inj.ops.clear()
    empty = np.full((1080, 1920, 3), 40, np.uint8)
    lp._tick_disconnect(empty, 2000.0)
    assert lp._recon_stage == "typing", lp._recon_stage
    lp._tick_disconnect(empty, 2000.0 + 0.5)      # pwd_delay 0.1s 已过
    assert lp._recon_stage == "waiting_in", lp._recon_stage
    assert not any(o[0] == "type" for o in lp.inj.ops), \
        f"不该打任何字 (账号密码由游戏内自动登录负责): {lp.inj.ops}"
    # 游戏回来了 (HP 连续 3 帧有效) -> 恢复挂机
    for k in range(4):
        lp._tick_disconnect(empty, 2000.0 + 1.0 + k * 0.3)
    assert lp._recon_stage is None, lp._recon_stage
    assert not lp.holds.is_paused(), "游戏回来后应恢复挂机"
    print("[4] 自动重连链路 PASS  确定->等界面(不打字)->选大区/频道/角色->HP恢复->恢复挂机")


def test_login_timeout_hands_over():
    """选完大区/频道/角色游戏还没回来 -> 超时交还给人 (恢复注入, 不死等)"""
    lp = _loop(auto_login=True)
    lp._recon_stage = "waiting_in"
    lp._recon_until = 2000.0
    lp.holds.pause("disconnect")
    lp.st["hp"] = None                   # 画面里读不到血条(登录界面)
    r = lp._tick_disconnect(np.full((1080, 1920, 3), 40, np.uint8), 2000.5)
    assert r is None and lp._recon_stage is None, (r, lp._recon_stage)
    assert not lp.holds.is_paused(), "超时应恢复注入交还给人"
    print("[5] 登录超时交还 PASS")


def test_no_template_is_quiet():
    """没模板: 不启用, 也不误报 (层1 门槛照走但层2 直接跳过)"""
    lp = _loop(with_tpl=False)
    assert not getattr(lp, "_recon_on", False), "没模板不该启用"
    assert lp._tick_disconnect(_frame_with_dialog(), 1000.0) is None
    assert lp.inj.ops == []
    print("[6] 无模板静默跳过 PASS")


def test_login_picks():
    """大区/频道/角色 三步: 每步 = 方向键×(序号-1) + 回车; 0=跳过该步; 全程不打字"""
    lp = _loop(auto_login=True)
    lp._rl_server, lp._rl_channel, lp._rl_char = 2, 3, 1
    lp._rl_keys = {"大区": "down", "频道": "down", "角色": "down"}
    lp._rl_chan_cols = 0        # 本测试用"线性↓×n"的老写法 (网格写法见 [16])
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "typing", 0.0
    lp.inj.ops.clear()
    t = 2000.0
    lp._login_advance(None, t)                      # 等登录界面 -> 生成三步
    assert not any(o[0] == "type" for o in lp.inj.ops), f"不该打字: {lp.inj.ops}"
    assert lp._recon_stage == "pick" and len(lp._login_seq) == 3, lp._recon_stage
    for _want, _tag in (([("dir", "down"), ("enter",)], "大区=2"),
                        ([("dir", "down"), ("dir", "down"), ("enter",)], "频道=3"),
                        ([("enter",)], "角色=1")):
        lp.inj.ops.clear()
        t += 1.0
        lp._login_advance(None, t)
        assert lp.inj.ops == _want, f"{_tag} 按键序列错: {lp.inj.ops}"
    assert lp._recon_stage == "waiting_in", lp._recon_stage
    # 全 0 = 不选, 直接等游戏回来
    lp2 = _loop(auto_login=True)
    lp2._recon_stage, lp2._recon_until, lp2._rl_pwd_delay = "typing", 0.0, 0.0
    lp2._login_advance(None, 3000.0)
    assert lp2._recon_stage == "waiting_in" and lp2._login_seq == []
    print("[7] 大区/频道/角色 选择 PASS  方向键×(序号-1)+回车; 0=跳过; 不打字")


def test_connect_click_stage():
    """登录界面: 点【连接】(有模板/坐标); 点完按钮还在 -> 重试; 都没定位 -> 跳过不点"""
    # (a) 只有坐标(没模板) -> 盲点 connect_tries 次后放行
    lp = _loop(auto_login=True)
    lp._rl_conn_xy, lp._rl_conn_tpl, lp._rl_conn_thr = (1138, 558), None, 0.8
    lp._rl_conn_tries = 2
    lp._conn_plan = ["click", "click"]                # 明确测"盲重试两次鼠标点击"
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "click_connect", 0.0
    lp._conn_tries = 0
    lp.inj.ops.clear()
    lp._login_advance(None, 2000.0)                   # 第 1 次点
    clicks = [o for o in lp.inj.ops if o[0] == "click"]
    assert clicks and clicks[0][1] == 1138 and clicks[0][2] == 558, \
        f"应点【连接】@(1138,558): {lp.inj.ops}"
    assert lp._recon_stage == "click_connect", "点完还没确认前应留在该步(可能没点动)"
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2002.0)                   # 第 2 次点 (没模板 -> 盲重试)
    assert [o for o in lp.inj.ops if o[0] == "click"], "没模板应盲重试"
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2004.0)                   # 到上限 -> 放行
    assert lp._recon_stage == "typing", lp._recon_stage
    assert not [o for o in lp.inj.ops if o[0] == "click"], "到上限不该再点"
    # (b) 都没定位 -> 跳过不点
    lp2 = _loop(auto_login=True)
    lp2._rl_conn_xy, lp2._rl_conn_tpl = None, None
    lp2._recon_stage, lp2._recon_until, lp2._rl_step_wait = "click_connect", 0.0, 0.0
    lp2._rl_pwd_delay = 0.0             # 别让登录就绪等待挡住第一拍
    lp2._conn_plan = ["enter"]          # 默认计划 3 步; 这里只放 1 步, 拍完就该放行
    lp2.inj.ops.clear()
    lp2._login_advance(None, 2000.0)    # 第 1 拍: 没定位 -> 不许乱点
    assert not [o for o in lp2.inj.ops if o[0] == "click"], "没定位到不该乱点"
    lp2._login_advance(None, 2001.6)    # 过了反应等待 -> 试到上限 -> 放行
    assert lp2._recon_stage == "typing", lp2._recon_stage
    print("[8] 点【连接】 PASS  坐标/模板 -> 点击(可重试); 都没定位 -> 跳过")


def test_connect_click_verify_by_template():
    """有【连接】模板: 点完按钮**还在** -> 再点; 按钮**消失** -> 立刻放行 (不必点满次数)"""
    tpl = np.full((54, 108, 3), 30, np.uint8)
    tpl[10:44, 20:88] = 220
    lp = _loop(auto_login=True)
    lp._rl_conn_xy = (1138, 558)
    lp._rl_conn_tpl = tpl.copy()
    lp._rl_conn_thr = 0.8
    lp._rl_conn_tries = 3
    lp._conn_plan = ["click", "click", "click"]       # 每次都试鼠标点击 (验证"按钮消失即放行")
    lp._rl_pwd_delay = lp._rl_step_wait = 0.0
    lp._recon_stage, lp._recon_until = "click_connect", 0.0
    lp._conn_tries, lp._conn_deadline = 0, 0.0
    fr_on = np.full((1080, 1920, 3), 40, np.uint8)
    fr_on[500:554, 1084:1192] = tpl                  # 【连接】按钮在
    fr_off = np.full((1080, 1920, 3), 40, np.uint8)  # 按钮没了 (进下一屏)
    lp.inj.ops.clear()
    lp._login_advance(fr_on, 2000.0)                 # 第 1 次点
    assert [o for o in lp.inj.ops if o[0] == "click"], lp.inj.ops
    assert lp._recon_stage == "click_connect", lp._recon_stage
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(fr_on, 2002.0)                 # 按钮还在 -> 再点一次
    assert [o for o in lp.inj.ops if o[0] == "click"], "按钮还在应重试"
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(fr_off, 2004.0)                # 按钮消失 -> 立刻放行
    assert lp._recon_stage == "typing", lp._recon_stage
    assert not [o for o in lp.inj.ops if o[0] == "click"], "按钮已消失不该再点"
    print("[12] 【连接】模板验证 PASS  还在->重试; 消失->立刻放行")


def test_game_back_needs_real_hp():
    """『游戏已回来』必须 HP **真读到数**: 登录/选区界面三条都是 0.00 (不是 None) ->
    不能当"回来了" (实测踩过: 刚点完【连接】就宣布成功, 人还卡在登录界面)"""
    lp = _loop(auto_login=True)
    lp._recon_stage = "waiting_in"
    lp._recon_until = 2100.0
    lp.holds.pause("disconnect")
    empty = np.full((1080, 1920, 3), 40, np.uint8)
    lp.st["hp"], lp.st["mp"], lp.st["exp"] = 0.0, 0.0, 0.0
    lp._ok_cnt = 0
    for k in range(6):
        lp._tick_disconnect(empty, 2000.0 + k * 0.3)
    assert lp._recon_stage == "waiting_in", "HP=0.00 不该当成游戏已回来"
    assert lp.holds.is_paused(), "还没回来不该恢复注入"
    lp.st["hp"], lp.st["mp"], lp.st["exp"] = 0.72, 0.51, 0.10   # 真回来
    for k in range(3):
        lp._tick_disconnect(empty, 2010.0 + k * 0.3)
    assert lp._recon_stage is None and not lp.holds.is_paused(), \
        f"HP>0 连续3帧应恢复挂机: {lp._recon_stage}"
    print("[13] 游戏回来判定 PASS  HP=0.00 不算; HP>0 连续3帧才算")


def test_at_login_screen_starts_flow():
    """人**已经在登录界面**(【连接】按钮可见 + HP 读不到) -> 不等掉线对话框, 直接开跑登录流程

    场景: 启动挂机时人就已经掉线/退到登录界面 -> 没有对话框可等, 层1/层2 永远不触发。
    """
    tpl = np.full((54, 108, 3), 30, np.uint8)
    tpl[10:44, 20:88] = 220
    fr = np.full((1080, 1920, 3), 40, np.uint8)
    fr[500:554, 1084:1192] = tpl                  # 登录界面: 【连接】按钮在
    lp = _loop(auto_login=True)
    lp._rl_conn_xy, lp._rl_conn_tpl, lp._rl_conn_thr = (1138, 558), tpl.copy(), 0.8
    lp._rl_at_login = True
    lp._login_auto_next = 0.0
    lp._rl_pwd_delay = lp._rl_step_wait = 0.0
    lp.st["hp"], lp.st["mp"], lp.st["exp"] = 0.0, 0.0, 0.0
    t = 3000.0
    for k in range(3):
        lp._tick_disconnect(fr, t + k * 0.1)
    assert lp._recon_stage == "click_connect", f"应直接进入登录流程: {lp._recon_stage}"
    assert lp.holds.is_paused(), "登录期间应暂停注入 (别乱打)"
    assert lp._login_auto_next > t, "应上冷却, 免得登录失败后疯狂重复触发"
    # 守卫1: 开关关掉 -> 不触发
    lp2 = _loop(auto_login=True)
    lp2._rl_conn_xy, lp2._rl_conn_tpl = (1138, 558), tpl.copy()
    lp2._rl_at_login = False
    lp2.st["hp"] = 0.0
    for k in range(4):
        lp2._tick_disconnect(fr, t + k * 0.1)
    assert lp2._recon_stage is None, "关掉开关不该自动触发"
    # 守卫2: 人在游戏里(HP 有读数) -> 就算按钮误命中也不触发
    lp3 = _loop(auto_login=True)
    lp3._rl_conn_xy, lp3._rl_conn_tpl = (1138, 558), tpl.copy()
    lp3._rl_at_login = True
    lp3.st["hp"] = 0.80
    for k in range(4):
        lp3._tick_disconnect(fr, t + k * 0.1)
    assert lp3._recon_stage is None, "在游戏里不该触发登录流程"
    print("[14] 已在登录界面 -> 直接开跑登录流程 PASS  (冷却/开关/HP 三重守卫)")


def test_connect_keyboard_fallback():
    """鼠标点不动【连接】-> 自动退回键盘: 回车 -> Tab+回车 (键盘不受坐标缩放影响)"""
    lp = _loop(auto_login=True)
    lp._rl_conn_xy, lp._rl_conn_tpl = (1138, 558), None
    lp._conn_plan = ["click", "enter", "tab_enter"]
    lp._rl_pwd_delay = lp._rl_step_wait = 0.0
    lp._recon_stage, lp._recon_until = "click_connect", 0.0
    lp._conn_tries = 0
    lp.inj.ops.clear()
    t = 2000.0
    lp._login_advance(None, t)                     # 第1种: 鼠标点击
    assert [o for o in lp.inj.ops if o[0] == "click"], lp.inj.ops
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, t + 2.0)               # 第2种: 回车
    assert ("enter",) in lp.inj.ops, lp.inj.ops
    assert not [o for o in lp.inj.ops if o[0] == "click"], "第2种不该再点鼠标"
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, t + 4.0)               # 第3种: Tab + 回车
    assert ("tab",) in lp.inj.ops and ("enter",) in lp.inj.ops, lp.inj.ops
    lp._recon_until = 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, t + 6.0)               # 试完 -> 放行
    assert lp._recon_stage == "typing", lp._recon_stage
    assert not lp.inj.ops, f"试完不该再按: {lp.inj.ops}"
    # login_input=keyboard -> 完全不用鼠标, 直接从回车开始
    lp2 = _loop(auto_login=True)
    lp2._rl_conn_xy, lp2._rl_conn_tpl = (1138, 558), None
    lp2._rl_input, lp2._conn_plan = "keyboard", ["enter", "tab_enter", "enter"]
    lp2._rl_pwd_delay = lp2._rl_step_wait = 0.0
    lp2._recon_stage, lp2._recon_until, lp2._conn_tries = "click_connect", 0.0, 0
    lp2.inj.ops.clear()
    lp2._login_advance(None, 3000.0)
    assert not [o for o in lp2.inj.ops if o[0] == "click"], "keyboard 模式不该点鼠标"
    assert ("enter",) in lp2.inj.ops, lp2.inj.ops
    print("[15] 【连接】键盘兜底 PASS  点击->回车->Tab+回车; keyboard 模式不用鼠标")


def test_keyboard_channel_grid():
    """键盘选频道: 4 列网格 -> →×(列) + ↓×(行) + 回车 (频道15 = 行3列2)"""
    lp = _loop(auto_login=True)
    lp._rl_input = "keyboard"
    lp._rl_chan_cols = 4
    lp._rl_clicks = {"大区": [], "频道": [], "角色": []}
    lp._rl_keys = {"大区": "down", "频道": "down", "角色": "down"}
    lp._rl_server, lp._rl_channel, lp._rl_char = 0, 15, 0
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "typing", 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2000.0)                 # -> pick (只频道一步)
    assert lp._recon_stage == "pick", lp._recon_stage
    lp.inj.ops.clear()
    lp._login_advance(None, 2100.0)
    dirs = [o[1] for o in lp.inj.ops if o[0] == "dir"]
    assert dirs == ["right"] * 2 + ["down"] * 3, f"频道15 应 →×2 + ↓×3: {lp.inj.ops}"
    assert ("enter",) in lp.inj.ops, lp.inj.ops
    print("[16] 键盘选频道(4列网格) PASS  频道15 -> →×2 + ↓×3 + 回车")


def test_cursor_locate():
    """闭环定位用的光标查找: 两帧差异 + 光标尺寸 + **形状(白箭头+黑描边)** + 排除旧位置"""
    from vision.cursor import cursor_at
    a = np.full((1080, 1920, 3), 40, np.uint8)
    b = a.copy()
    # "光标" = 白块 + 黑描边 (真实光标是白箭头带黑边)
    b[300:328, 500:524] = 235          # 新位置: 白箭头
    b[300:302, 500:524] = 10           # 黑描边
    b[100:128, 200:224] = 235          # 旧位置 (上一帧的光标)
    a2 = a.copy()
    a2[100:128, 200:224] = 235         # 上一帧: 光标在 (200,100)
    p = cursor_at(a2, b, last=(200, 100))
    assert p == (500, 300), f"应定位到新位置 (500,300): {p}"
    # 场景动画块干扰: 一块**彩色**动画(不是白箭头) 比光标更靠近期望 -> 必须被形状筛掉
    c = b.copy()
    c[700:728, 1500:1524] = (60, 180, 60)   # 绿色动画块 (离旧位置最远)
    c[300:328, 500:524] = 40                # 挪走 b 里的光标
    c[380:408, 480:504] = 235               # 真正的新光标 (靠近期望 500,400)
    c[380:382, 480:504] = 10
    p2 = cursor_at(b, c, last=(500, 300), expect=(500, 400))
    assert p2 == (480, 380), f"应挑白箭头, 而不是更近的彩色动画块: {p2}"
    # 画面没变化 -> None (游戏隐藏光标/静止)
    assert cursor_at(a2, a2, last=(0, 0)) is None, "无变化应返回 None"
    # 尺寸过滤: 一大块变化不是光标
    d = a2.copy()
    d[600:800, 600:900] = 235
    assert cursor_at(a2, d, last=(0, 0)) is None, "大块变化不该当成光标"
    print("[17] 闭环光标查找 PASS  白箭头命中 / 抗彩色动画块 / 无变化=None / 大块不算")


def test_closedloop_click_uses_cursor():
    """闭环点击: **净零探测**出光标位置 -> 按误差修正 -> 到位再点"""
    lp = _loop(auto_login=True)
    lp._rl_cursor_tol, lp._rl_cursor_tries = 6, 4
    lp._rl_cursor_fix = True                 # 开"按实测误差修正"来验修正逻辑
    # 造帧: 撞角+小步到位后光标在 (700,300); 目标 (846,241) -> 应修正 (+146,-59)
    # 闭环靠**两帧差异**找光标: 必须先给一帧"移动前"、再给"移动后"。
    before = np.full((1080, 1920, 3), 40, np.uint8)
    after = before.copy()
    after[300:328, 700:724] = 235                    # 白箭头
    after[300:302, 700:724] = 10                     # 黑描边
    conv = before.copy()                             # 修正后: 光标到目标 -> 差异干净 -> 收敛
    conv[241:269, 846:870] = 235
    conv[241:243, 846:870] = 10
    frames = [before, after, conv, conv]
    lp._grab_frame_fresh = lambda timeout=1.2: frames.pop(0) if frames else conv
    lp.inj.ops.clear()
    lp._click_precise(846, 241)
    mv = [o for o in lp.inj.ops if o[0] == "move_rel"]
    # 默认 home_each_click=True -> 每次点前先撞角定原点 (绝对可靠), 再小步到位
    assert lp.inj.ops[0] == ("home",), lp.inj.ops[:3]
    assert lp.inj.ops[1] == ("abs_move", 846, 241), lp.inj.ops[:3]
    assert mv and mv[0] == ("move_rel", 146, -59), mv               # 按实测误差修正
    assert [o for o in lp.inj.ops if o[0] == "click"], lp.inj.ops
    print("[18] 闭环点击 PASS  撞角+小步到位 -> 按画面修正 (+146,-59) -> 点击")


def test_capture_static_screen_not_reopened():
    """静态画面(登录/菜单)不该被反复当"冻帧"重开采集设备 —— 否则闭环拿不到新帧"""
    from core.capture import CaptureThread
    c = CaptureThread()
    assert c._freeze_reopen_ok() is True, "第一次(可能是真冻帧)应允许重开"
    assert c._freeze_reopen_ok() is False, "重开后画面仍一样 -> 认定本来就静态, 不再重开"
    assert c._freeze_reopen_ok() is False
    c._static_after_open = False          # 画面动了 -> 重新武装
    assert c._freeze_reopen_ok() is True
    print("[19] 静态画面不反复重开采集 PASS")


def test_grab_frame_fresh_waits_for_new_seq():
    """闭环前提: 必须拿到**新**帧 (两次拿到同一帧 -> 差异为空 -> 找不到光标)"""
    import threading as _th
    lp = _loop(auto_login=True)
    seq = [10]

    class _Cap:
        def latest(self):
            return (f"frame{seq[0]}", seq[0], 0.0)
    lp.cap = _Cap()
    _th.Thread(target=lambda: (time.sleep(0.1), seq.__setitem__(0, 11)),
               daemon=True).start()
    f = lp._grab_frame_fresh(timeout=1.0)
    assert f == "frame11", f"应等到新帧: {f}"
    assert lp._grab_frame_fresh(timeout=0.15) is None, "一直不更新应超时返回 None"
    print("[20] 闭环取新帧 PASS  等到 seq 变化; 卡住则超时 None")


def test_pick_by_click_then_keyboard():
    """大区: 有标定坐标 -> 直接点; 频道/角色: 没标定 -> 退回键盘方向键"""
    lp = _loop(auto_login=True)
    lp._rl_clicks = {"大区": [(688, 241), (846, 241)], "频道": [], "角色": []}
    lp._rl_keys = {"大区": "down", "频道": "down", "角色": "down"}
    lp._rl_chan_cols = 0        # 本测试验"没标定就退回键盘"的老写法 (网格见 [16])
    lp._rl_server, lp._rl_channel, lp._rl_char = 2, 2, 1
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "typing", 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2000.0)                    # -> pick (三步)
    assert lp._recon_stage == "pick" and len(lp._login_seq) == 3, lp._recon_stage
    lp.inj.ops.clear()
    lp._login_advance(None, 2100.0)                    # 大区第2个 -> 点 (846,241)
    # _click_precise 连点两次用于"聚焦/激活"; 没有可验证帧时不再盲目偏移重试
    assert [o for o in lp.inj.ops if o[0] == "click"] == \
        [("click", 846, 241), ("click", 846, 241)], lp.inj.ops
    lp.inj.ops.clear()
    lp._login_advance(None, 2200.0)                    # 频道第2个 -> 键盘 down×1+回车
    assert lp.inj.ops == [("dir", "down"), ("enter",)], lp.inj.ops
    lp.inj.ops.clear()
    lp._login_advance(None, 2300.0)                    # 角色第1个 -> 键盘: 直接回车
    assert lp.inj.ops == [("enter",)], lp.inj.ops
    assert lp._recon_stage == "waiting_in", lp._recon_stage
    print("[9] 大区按坐标点击 / 频道·角色键盘兜底 PASS")


def test_channel_click_and_confirm():
    """频道: 点频道格 -> 再点「到选择的世界去」"""
    lp = _loop(auto_login=True)
    lp._rl_clicks = {"大区": [], "频道": [(786, 550), (916, 550)], "角色": []}
    lp._rl_confirms = {"大区": None, "频道": (1182, 469), "角色": None}
    lp._rl_keys = {"大区": "down", "频道": "down", "角色": "down"}
    lp._rl_server, lp._rl_channel, lp._rl_char = 0, 2, 0
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "typing", 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2000.0)                    # -> pick (只有频道一步)
    assert lp._recon_stage == "pick" and len(lp._login_seq) == 1, lp._recon_stage
    lp.inj.ops.clear()
    lp._login_advance(None, 2100.0)
    clicks = [o for o in lp.inj.ops if o[0] == "click"]
    assert clicks == [("click", 916, 550), ("click", 916, 550),
                      ("click", 1182, 469), ("click", 1182, 469)], \
        f"应先点频道格(916,550) 再点进入(1182,469): {lp.inj.ops}"
    assert lp._recon_stage == "waiting_in", lp._recon_stage
    print("[10] 频道点击 + 「到选择的世界去」 PASS")


def test_char_click_and_start_game():
    """角色: 点角色位 -> 再点「开始游戏」"""
    lp = _loop(auto_login=True)
    lp._rl_clicks = {"大区": [], "频道": [], "角色": [(815, 615), (980, 615)]}
    lp._rl_confirms = {"大区": None, "频道": None, "角色": (1434, 388)}
    lp._rl_keys = {"大区": "down", "频道": "down", "角色": "down"}
    lp._rl_server, lp._rl_channel, lp._rl_char = 0, 0, 1
    lp._rl_step_wait, lp._rl_pwd_delay = 0.0, 0.0
    lp._recon_stage, lp._recon_until = "typing", 0.0
    lp.inj.ops.clear()
    lp._login_advance(None, 2000.0)                    # -> pick (只有角色一步)
    assert lp._recon_stage == "pick" and len(lp._login_seq) == 1, lp._recon_stage
    lp.inj.ops.clear()
    lp._login_advance(None, 2100.0)
    clicks = [o for o in lp.inj.ops if o[0] == "click"]
    assert clicks == [("click", 815, 615), ("click", 815, 615),
                      ("click", 1434, 388), ("click", 1434, 388)], \
        f"应先点角色位(815,615) 再点开始游戏(1434,388): {lp.inj.ops}"
    assert lp._recon_stage == "waiting_in", lp._recon_stage
    print("[11] 角色点击 + 「开始游戏」 PASS")


if __name__ == "__main__":
    test_detector()
    test_freeze_gate()
    test_click_fallback()
    test_auto_reconnect_flow()
    test_login_timeout_hands_over()
    test_no_template_is_quiet()
    test_login_picks()
    test_connect_click_stage()
    test_connect_click_verify_by_template()
    test_connect_keyboard_fallback()
    test_keyboard_channel_grid()
    test_cursor_locate()
    test_closedloop_click_uses_cursor()
    test_capture_static_screen_not_reopened()
    test_grab_frame_fresh_waits_for_new_seq()
    test_game_back_needs_real_hp()
    test_at_login_screen_starts_flow()
    test_pick_by_click_then_keyboard()
    test_channel_click_and_confirm()
    test_char_click_and_start_game()
    print("DISCONNECT TEST PASS")
