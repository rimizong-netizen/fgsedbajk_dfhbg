# -*- coding: utf-8 -*-
"""G3-3 离线沙盘：用假 Primitives + 文档物理，验证 OfficialNav 状态机能不能真的跑完一条计划

物理（canvas 尺度）：走路 125 世界 px/s ÷16 = 7.8 canvas px/s；平跳 4.3 canvas px；下跳落到下方最近平台。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from world.navcore import Router, nearest_platform, prepare_canvas   # noqa: E402
from world.official_nav import OfficialNav                          # noqa: E402

WALK_CPS = 125.0 / 16.0        # canvas px / s（走路）
JUMP_CPS = 202.0 / 16.0        # canvas px / s（跳跃水平，G4 标定值）
DT = 0.05


class FakePrim:
    def __init__(self, body, graph=None):
        self.body = body
        self.graph = graph
        self.actions = []

    def walk_start(self, d):
        self.body["dirn"] = d
        return True

    def walk_stop(self):
        self.body["dirn"] = None

    def _land(self, x, dy_min=-3.0, dy_max=40.0, ref_y=None):
        """把 body 落到 x 处、相对 ref_y（默认当前高度）最近的平台。"""
        b = self.body
        if not self.graph:
            return
        base = b["y"] if ref_y is None else ref_y
        best = None
        for p in self.graph.get("platforms") or []:
            if not (float(p["cx_min"]) - 1.0 <= x <= float(p["cx_max"]) + 1.0):
                continue
            dy = float(p["cy"]) - base
            if not (dy_min <= dy <= dy_max):
                continue
            if best is None or abs(dy) < abs(best[0]):
                best = (dy, p)
        if best is not None:
            b["x"] = min(max(x, float(best[1]["cx_min"])), float(best[1]["cx_max"]))
            b["y"] = float(best[1]["cy"])

    def jump_move(self, d, air_ms=360.0):
        b = self.body
        from_y = b["y"]
        b["x"] += (1 if d == "right" else -1) * JUMP_CPS * (air_ms / 1000.0)
        self.actions.append(("jump_move", d, round(b["x"], 1)))
        # 落点：x 覆盖且高度在 [起跳-4.8, 起跳+40] 之间、离起跳高度最近的平台
        self._land(b["x"], dy_min=-4.8, dy_max=40.0, ref_y=from_y)

    def jump(self, ms=0.0):
        self.actions.append(("jump", None, round(self.body["x"], 1)))

    def down_jump(self, down_ms=60.0, jump_ms=90.0):
        b = self.body
        self.actions.append(("down_jump", None, round(b["x"], 1)))
        self._land(b["x"], dy_min=2.0, dy_max=40.0)

    def climb_start(self, d):
        b = self.body
        self.actions.append(("climb", d, round(b["x"], 1)))
        # 按官方绑定把人送到梯子的另一端平台
        if not self.graph:
            return
        lad = None
        best = 1e9
        for ld in self.graph.get("ladders") or []:
            try:
                c = (float(ld["x"]) + float(self.graph["miniMap"]["centerX"])) \
                    * float(self.graph["_canvas_w"]) / float(self.graph["miniMap"]["width"])
            except Exception:                      # noqa: BLE001
                continue
            d0 = abs(c - b["x"])
            if d0 < best and d0 <= 3.0:
                best, lad = d0, ld
        if lad is None:
            return
        pid = lad["top_platform_id"] if d == "up" else lad["bottom_platform_id"]
        if pid is None:
            return
        for p in self.graph.get("platforms") or []:
            if int(p["id"]) == int(pid):
                mid = (float(p["cx_min"]) + float(p["cx_max"])) / 2.0
                b["x"] = mid
                b["y"] = float(p["cy"])
                break

    def climb_stop(self):
        self.body["climb"] = None

    def key_tap(self, name, ms=90.0):
        return True


def run(map_id="101040000", goal_xy=(90.0, 39.0), start_xy=(70.0, 72.0),
        max_s=60.0, verbose=True):
    DATA = os.path.join(ROOT, "data", "world")
    graph = json.load(open(os.path.join(DATA, "graph", f"{map_id}.graph.json"),
                           encoding="utf-8"))
    edges = json.load(open(os.path.join(DATA, "graph", f"{map_id}.edges.json"),
                           encoding="utf-8"))
    prepare_canvas(graph, 250.0, 99.0)

    def plat_at(x, y):
        best = None
        for p in graph["platforms"]:
            if not (float(p["cx_min"]) - 1.0 <= x <= float(p["cx_max"]) + 1.0):
                continue
            dy = abs(float(p["cy"]) - y)
            if dy > 2.2:
                continue
            if best is None or dy < best[0]:
                best = (dy, int(p["id"]))
        return best[1] if best else None

    body = {"x": start_xy[0], "y": start_xy[1], "dirn": None, "climb": None}
    prim = FakePrim(body, graph)
    nav = OfficialNav(graph, edges, prim, log=(print if verbose else (lambda *a: None)))
    if not nav.set_goal(goal_xy[0], goal_xy[1]):
        print("  [sim] 目标点没找到平台")
        return False

    t = 0.0
    last_status = ""
    while t < max_s:
        # 走路推进
        if body["dirn"]:
            body["x"] += (WALK_CPS if body["dirn"] == "right" else -WALK_CPS) * DT
            body["x"] = max(0.0, min(249.0, body["x"]))
        pid = plat_at(body["x"], body["y"])
        st = nav.tick(t, body["x"], body["y"], pid)
        if st != last_status:
            if verbose:
                print(f"  t={t:5.2f}s  x={body['x']:6.1f} y={body['y']:5.1f} p={pid}  {st}")
            last_status = st
        if st.startswith("DONE"):
            print(f"  [sim] 到达: t={t:.2f}s  动作={prim.actions}")
            return True
        if st.startswith("NOPATH"):
            print(f"  [sim] 无路可走 (t={t:.2f}s)")
            return False
        t += DT
    print(f"  [sim] 超时 {max_s}s；最后状态 {last_status}；动作={prim.actions[:8]}")
    return False


if __name__ == "__main__":
    print("=== 沙盘 1: 底部(p2 附近 70,72) -> 上层(p12 附近 90,39) ===")
    ok1 = run(goal_xy=(90.0, 39.0), start_xy=(70.0, 72.0))
    print("\n=== 沙盘 2: 上层 -> 底部（走下跳）===")
    ok2 = run(goal_xy=(70.0, 72.0), start_xy=(90.0, 39.0))
    print(f"\n结果: 沙盘1={'OK' if ok1 else 'FAIL'}  沙盘2={'OK' if ok2 else 'FAIL'}")

def run_patrol(map_id="101040000", max_s_per_leg=40.0, verbose=True):
    """把 world.patrol 生成的闭环整条跑一遍（沙盘），返回 (ok, 每段时间)."""
    import json as _json
    from world.patrol import build_patrol

    DATA = os.path.join(ROOT, "data", "world")
    graph = _json.load(open(os.path.join(DATA, "graph", f"{map_id}.graph.json"),
                            encoding="utf-8"))
    edges = _json.load(open(os.path.join(DATA, "graph", f"{map_id}.edges.json"),
                            encoding="utf-8"))
    prepare_canvas(graph, 250.0, 99.0)
    tour = build_patrol(graph, edges, count=8)["pids"]
    if len(tour) < 2:
        print("  [sim] 巡航点不足")
        return False, []

    def plat_at(x, y):
        best = None
        for p in graph["platforms"]:
            if not (float(p["cx_min"]) - 1.0 <= x <= float(p["cx_max"]) + 1.0):
                continue
            dy = abs(float(p["cy"]) - y)
            if dy > 2.2:
                continue
            if best is None or dy < best[0]:
                best = (dy, int(p["id"]))
        return best[1] if best else None

    # 起点 = tour[0] 平台中心
    p0 = next(p for p in graph["platforms"] if int(p["id"]) == tour[0])
    body = {"x": (float(p0["cx_min"]) + float(p0["cx_max"])) / 2.0,
            "y": float(p0["cy"]), "dirn": None, "climb": None}
    prim = FakePrim(body, graph)
    nav = OfficialNav(graph, edges, prim, log=(lambda *a: None))

    times = []
    t = 0.0
    ok_all = True
    for k in list(range(1, len(tour))) + [0]:    # 最后回到起点（闭环）
        goal = tour[k] if k < len(tour) else tour[0]
        nav.set_goal_pid(goal)
        leg_start = t
        done = False
        while t - leg_start < max_s_per_leg:
            if body["dirn"]:
                body["x"] += (WALK_CPS if body["dirn"] == "right" else -WALK_CPS) * DT
                body["x"] = max(0.0, min(249.0, body["x"]))
            pid = plat_at(body["x"], body["y"])
            st = nav.tick(t, body["x"], body["y"], pid)
            if st.startswith("DONE"):
                done = True
                break
            if st.startswith("NOPATH"):
                break
            t += DT
        times.append(round(t - leg_start, 2))
        if verbose:
            print(f"  leg -> p{goal}: {'OK' if done else 'TIMEOUT'}  "
                  f"{t - leg_start:.2f}s  pos=({body['x']:.1f},{body['y']:.1f})")
        if not done:
            ok_all = False
            break
    print(f"  [sim] 巡航 {len(tour)} 点：{'全部完成' if ok_all else '有段超时'}；"
          f"每段时间 {times}  合计 {sum(times):.2f}s")
    return ok_all, times
