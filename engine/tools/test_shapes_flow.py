"""测谎状态机验收（无真机 / 无窗口 / 无模型）

用假时钟推进：状态机内部有 idle/track 节拍门禁，必须让时间走起来。

覆盖：
 1) IDLE：单帧命中不触发，连续 2 帧命中才 PREPARE
 2) PREPARE：立即让渡算力；超时 -> CONFIRM+RECOVER
 3) PREPARE：首次检出真图形 -> TRACKING
 4) TRACKING：首帧撞角只一次 / 死区 / 无图形超过 grace -> CONFIRM+RECOVER
 5) 异常：detect 抛异常 -> 强制 RECOVER 且恢复挂机
 6) 全局硬超时 -> RECOVER
 7) RECOVER 冷却结束才回 IDLE
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.minigame.shapes_flow import (IDLE, PREPARE, TRACKING, RECOVER,  # noqa: E402
                                       ShapesStateMachine)

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class FakeTrigger:
    def __init__(self):
        self.hit_frames = 0
        self.cool = False
        self.want_hits = 2
        self.last_score = 0.9

    def update(self, fr):
        if self.cool:
            return False
        self.hit_frames = self.hit_frames + 1 if fr.get("trigger") else 0
        return self.hit_frames >= self.want_hits

    def cool_down(self):
        self.cool = True
        self.hit_frames = 0


class FakePointer:
    def __init__(self):
        self.moves = []
        self.homes = 0
        self.releases = 0

    def absolute_frame(self, x, y, fast=True):
        self.moves.append((x, y))

    def resync(self):
        self.homes += 1
        return True

    def release_all(self):
        self.releases += 1


def make(cfg=None):
    ck = Clock()
    ptr = FakePointer()
    trig = FakeTrigger()
    sm = ShapesStateMachine(cfg or {}, log=lambda m: None, now=ck.now, sleep=ck.sleep)
    st = {"pause": 0, "resume": 0, "confirm": 0, "confirm_ok": True,
          "frame": {"trigger": False}, "dets": []}
    sm.bind(
        frame_fn=lambda: st["frame"],
        detect_fn=lambda f: st["dets"],
        pointer=ptr,
        trigger=trig,
        host_pause=lambda why: st.__setitem__("pause", st["pause"] + 1),
        host_resume=lambda why: st.__setitem__("resume", st["resume"] + 1),
        confirm_fn=lambda: (st.__setitem__("confirm", st["confirm"] + 1)
                            or st["confirm_ok"]),
    )
    return sm, st, ptr, trig, ck


def tick(sm, ck, dt=0.2):
    ck.t += dt
    return sm.step()


def to_prepare(sm, st, ck):
    st["frame"] = {"trigger": True}
    tick(sm, ck, 0.2)
    tick(sm, ck, 0.2)


def t1_idle_trigger():
    print("① IDLE 触发防抖")
    sm, st, ptr, trig, ck = make()
    to_prepare(sm, st, ck)
    chk(sm.state == PREPARE, f"连续 2 帧命中 -> {sm.state}")
    chk(st["pause"] == 1, "进入 PREPARE 立刻让渡算力")


def t2_prepare_timeout():
    print("② PREPARE 超时 -> CONFIRM -> RECOVER")
    sm, st, ptr, trig, ck = make({"prepare_timeout_sec": 2})
    to_prepare(sm, st, ck)
    chk(sm.state == PREPARE, "在 PREPARE")
    ck.t += 2.05
    sm.step()
    chk(sm.state == RECOVER, f"超时后 -> {sm.state}")
    chk(st["confirm"] == 1, f"确认兜底调用 {st['confirm']} 次")
    chk(st["resume"] == 1, "恢复挂机 1 次")
    chk(ptr.releases >= 1, f"释放按键 {ptr.releases} 次")


def t3_prepare_to_tracking():
    print("③ PREPARE 首次检出 -> TRACKING")
    sm, st, ptr, trig, ck = make()
    to_prepare(sm, st, ck)
    st["dets"] = [{"cx": 500, "cy": 400, "conf": 0.9, "true": True}]
    ck.t += 0.05
    sm.step()
    chk(sm.state == TRACKING, f"检出后 -> {sm.state}")


def t4_tracking():
    print("④ TRACKING：真动验证→撞角→死区→结束判定")
    sm, st, ptr, trig, ck = make({"end_grace_ms": 500, "aim_deadband_px": 3,
                                  "home_after_move_px": 15, "home_delay_ms": 0,
                                  "stuck_ms": 5000})
    st["frame"] = {"trigger": True}
    st["dets"] = [{"cx": 500, "cy": 400, "conf": 0.9, "true": True}]
    to_prepare(sm, st, ck)
    sm.step()
    chk(sm.state == TRACKING, "进入 TRACKING")

    tick(sm, ck, 0.04)
    chk(ptr.homes == 0, f"静态首帧不撞角（homes={ptr.homes}）")
    chk(not ptr.moves, "静态首帧不发 move")

    # 喂 3 个位移点，累计 >= 15px -> 撞角 1 次并开始跟随
    for cx in (510, 522, 535):
        st["dets"] = [{"cx": cx, "cy": 400, "conf": 0.9, "true": True}]
        tick(sm, ck, 0.04)
    chk(ptr.homes == 1, f"真动后撞角 1 次（{ptr.homes}）")
    chk(len(ptr.moves) >= 1, f"开始跟随（{len(ptr.moves)} 条）")

    n0 = len(ptr.moves)
    tick(sm, ck, 0.04)
    chk(len(ptr.moves) == n0, "同一目标死区内不重复发")

    st["dets"] = [{"cx": 600, "cy": 430, "conf": 0.9, "true": True}]
    tick(sm, ck, 0.04)
    chk(len(ptr.moves) == n0 + 1, f"目标变化后继续跟随（{len(ptr.moves)} 条）")

    st["dets"] = []
    ck.t += 0.6
    sm.step()
    chk(sm.state == RECOVER, f"无图形超 grace -> {sm.state}")


def t5_exception_guard():
    print("⑤ 异常兜底 -> RECOVER")
    sm, st, ptr, trig, ck = make()

    def boom(_f):
        raise RuntimeError("模型炸了")
    sm.detect_fn = boom
    to_prepare(sm, st, ck)
    chk(sm.state == PREPARE, f"进入 PREPARE（{sm.state}）")
    ck.t += 0.05
    sm.step()
    chk(sm.state == RECOVER, f"detect 抛异常 -> {sm.state}")
    chk(st["resume"] == 1, "仍恢复挂机")
    chk("模型炸了" in (sm.last_error or ""), f"记录错误: {sm.last_error[:40]}")


def t6_hard_timeout():
    print("⑥ 全局硬超时")
    sm, st, ptr, trig, ck = make({"max_takeover_sec": 1.0, "prepare_timeout_sec": 999})
    to_prepare(sm, st, ck)
    chk(sm.state == PREPARE, "在 PREPARE")
    ck.t += 1.2
    sm.step()
    chk(sm.state == RECOVER, f"硬超时 -> {sm.state}")
    chk(sm.stats["timeouts"] >= 1, f"timeout 计数 {sm.stats['timeouts']}")
    chk(st["resume"] == 1, "恢复挂机")


def t7_recover_cooldown():
    print("⑦ RECOVER 冷却后才回 IDLE")
    sm, st, ptr, trig, ck = make({"cooldown_s": 2.0, "prepare_timeout_sec": 2})
    to_prepare(sm, st, ck)
    ck.t += 2.1
    sm.step()
    chk(sm.state == RECOVER, f"在 RECOVER（{sm.state}）")
    chk(trig.cool, "冷却已武装")
    st["frame"] = {"trigger": False}
    ck.t += 0.5
    sm.step()
    chk(sm.state == RECOVER, "冷却中不回 IDLE")
    ck.t += 2.0
    sm.step()
    chk(sm.state == IDLE, f"冷却结束 -> {sm.state}")



def t8_deferred_home():
    print("⑧ 撞角后置：静态目标不撞角；真动才撞角")
    sm, st, ptr, trig, ck = make({"home_after_move_px": 15, "home_delay_ms": 200,
                                  "stuck_ms": 1200, "prepare_timeout_sec": 999})
    st["frame"] = {"trigger": True}
    st["dets"] = [{"cx": 1270, "cy": 123, "conf": 0.9, "true": True}]
    to_prepare(sm, st, ck)
    sm.step()   # PREPARE -> TRACKING
    for _ in range(30):
        tick(sm, ck, 0.1)
        if sm.state != TRACKING:
            break
    chk(sm.state == RECOVER, f"静态目标最终 {sm.state}（不是 CONFIRM）")
    chk(ptr.homes == 0, f"一次都没撞角（homes={ptr.homes}）")
    chk(not ptr.moves, f"一条 move 都没发（moves={len(ptr.moves)}）")
    chk(st["confirm"] == 0, f"没进 CONFIRM（confirm={st['confirm']}）")
    chk(sm.cooldown_s >= 10.0, f"退避冷却 {sm.cooldown_s:.0f}s")

    # 真动目标：累计 >=15px 后撞角
    sm2, st2, ptr2, trig2, ck2 = make({"home_after_move_px": 15, "home_delay_ms": 100,
                                       "stuck_ms": 5000})
    seq = [(1200, 500), (1210, 500), (1220, 500), (1235, 500), (1250, 500)]
    idx = {"i": 0}

    def det2(_f):
        i = min(idx["i"], len(seq) - 1); idx["i"] += 1
        x, y = seq[i]
        return [{"cx": x, "cy": y, "conf": 0.9, "true": True}]
    st2["frame"] = {"trigger": True}
    sm2.detect_fn = det2
    to_prepare(sm2, st2, ck2)
    sm2.step()
    for _ in range(12):
        tick(sm2, ck2, 0.1)
    chk(ptr2.homes == 1, f"真动后撞角 1 次（{ptr2.homes}）")
    chk(len(ptr2.moves) >= 1, f"开始跟随（{len(ptr2.moves)} 条）")


def t9_backoff_and_suppress():
    print("⑨ 假阳性退避 10/20/30s + 静态点抑制")
    cools = []
    last = None
    for n in range(3):
        sm, st, ptr, trig, ck = make({"backoff_base_s": 10, "backoff_max_s": 30,
                                      "backoff_factor": 2, "stuck_ms": 600,
                                      "home_after_move_px": 15, "cooldown_s": 0.0})
        sm._false_streak = n                       # 模拟此前已发生 n 次假阳性
        st["frame"] = {"trigger": True}
        st["dets"] = [{"cx": 1270, "cy": 123, "conf": 0.9, "true": True}]
        to_prepare(sm, st, ck)
        sm.step()                                  # PREPARE -> TRACKING
        for _ in range(30):
            tick(sm, ck, 0.1)
            if sm.state != TRACKING:
                break
        chk(sm.state == RECOVER, f"第 {n + 1} 档：静态目标 -> {sm.state}")
        chk(ptr.homes == 0 and not ptr.moves, "没撞角、没发 move")
        cools.append(sm.cooldown_s)
        last = sm

    chk(cools[0] >= 10, f"① 退避 {cools[0]:.0f}s >= 10")
    chk(cools[1] >= 20, f"② 退避 {cools[1]:.0f}s >= 20（翻倍）")
    chk(cools[2] >= 30, f"③ 退避 {cools[2]:.0f}s >= 30（封顶）")
    chk(cools[2] <= 30.0001, f"不超过封顶（{cools[2]:.0f}s）")

    chk(last._suppress_pos is not None, f"记住了静态点 {last._suppress_pos}")
    before = int(last.stats.get("suppress_hits", 0))
    last._pick([{"cx": last._suppress_pos[0] + 3, "cy": last._suppress_pos[1] + 2,
                 "conf": 0.99, "true": True}])
    chk(int(last.stats.get("suppress_hits", 0)) > before,
        f"抑制命中计数 {last.stats.get('suppress_hits')}")

    print("⑩ 有效跟随后清零退避")
    sm2, st2, ptr2, trig2, ck2 = make({"backoff_base_s": 10, "success_moves": 3,
                                       "stuck_ms": 9000, "home_after_move_px": 5,
                                       "home_delay_ms": 0})
    sm2._false_streak = 2
    sm2._suppress_pos = (1270.0, 123.0)
    sm2._suppress_until = ck2.t + 99
    coords = [(1200 + i * 8, 500) for i in range(12)]
    idx = {"i": 0}

    def det(_f):
        k = min(idx["i"], len(coords) - 1)
        idx["i"] += 1
        x, y = coords[k]
        return [{"cx": x, "cy": y, "conf": 0.9, "true": True}]
    st2["frame"] = {"trigger": True}
    sm2.detect_fn = det
    to_prepare(sm2, st2, ck2)
    sm2.step()
    for _ in range(14):
        tick(sm2, ck2, 0.1)
    chk(sm2._false_streak == 0, f"退避已清零（streak={sm2._false_streak}）")
    chk(sm2._suppress_pos is None, "抑制点已清空")



def t11_jitter_no_home():
    print("⑪ 原地 ±3px 抖动不撞角（净位移判定）")
    sm, st, ptr, trig, ck = make({"home_after_move_px": 15, "home_delay_ms": 50,
                                  "stuck_ms": 60000})
    seq = [0, 3, -3, 3, -3, 2, -2, 3, -3]
    idx = {"i": 0}

    def det(_f):
        dx = seq[idx["i"] % len(seq)]; idx["i"] += 1
        return [{"cx": 1270 + dx, "cy": 123 + dx, "conf": 0.9, "true": True}]
    st["frame"] = {"trigger": True}
    sm.detect_fn = det
    to_prepare(sm, st, ck)
    sm.step()
    for _ in range(40):
        tick(sm, ck, 0.033)
        if sm.state != TRACKING:
            break
    chk(sm.state == TRACKING, f"仍在 TRACKING（{sm.state}）")
    chk(ptr.homes == 0, f"抖动 40 帧不撞角（homes={ptr.homes}）")
    chk(not ptr.moves, f"也不下发 move（{len(ptr.moves)}）")
    chk(sm._cum_move < 15, f"净位移 {sm._cum_move:.1f}px < 15")

def main():
    for fn in (t1_idle_trigger, t2_prepare_timeout, t3_prepare_to_tracking,
               t4_tracking, t5_exception_guard, t6_hard_timeout,
               t7_recover_cooldown, t8_deferred_home, t9_backoff_and_suppress, t11_jitter_no_home):
        fn()
    print()
    if fail:
        print(f"状态机验收 FAIL ({len(fail)} 项)")
        return 1
    print("状态机验收 PASS（触发防抖/让渡/延迟撞角/死区/结束判定/异常兜底/硬超时/冷却）")
    return 0


if __name__ == "__main__":
    sys.exit(main())