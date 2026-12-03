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
    print("④ TRACKING 延迟撞角 / 死区 / 结束判定")
    sm, st, ptr, trig, ck = make({"end_grace_ms": 500, "aim_deadband_px": 3})
    to_prepare(sm, st, ck)
    st["dets"] = [{"cx": 500, "cy": 400, "conf": 0.9, "true": True}]
    ck.t += 0.05
    sm.step()
    chk(sm.state == TRACKING, "进入 TRACKING")
    chk(ptr.homes == 0, "进 TRACKING 当帧还没撞角（下一步才做）")

    tick(sm, ck, 0.04)
    chk(ptr.homes == 1, f"首帧撞角 1 次（homes={ptr.homes}）")
    chk(ptr.moves and ptr.moves[-1] == (500, 400), f"输出目标 {ptr.moves[-1:]}")

    n0 = len(ptr.moves)
    tick(sm, ck, 0.04)
    chk(len(ptr.moves) == n0, "同一目标死区内不重复发")

    st["dets"] = [{"cx": 700, "cy": 400, "conf": 0.9, "true": True}]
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


def main():
    for fn in (t1_idle_trigger, t2_prepare_timeout, t3_prepare_to_tracking,
               t4_tracking, t5_exception_guard, t6_hard_timeout,
               t7_recover_cooldown):
        fn()
    print()
    if fail:
        print(f"状态机验收 FAIL ({len(fail)} 项)")
        return 1
    print("状态机验收 PASS（触发防抖/让渡/延迟撞角/死区/结束判定/异常兜底/硬超时/冷却）")
    return 0


if __name__ == "__main__":
    sys.exit(main())