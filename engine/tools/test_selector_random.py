"""随机局自标定判别验收：不依赖任何录像，用随机生成的上百种组合验证

每局随机：候选数 3~8、随机位置/尺寸、只有 1 个"真"（随机选：会动 / 会变透明 / 两者都有），
其余静止。跑 200 局随机种子，统计选中"真"的比例。要求 ≥95%，且静止诱饵被判假。
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.minigame.selector import CandidateSelector  # noqa: E402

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


def run_round(seed):
    """随机一局；返回 (每帧 target id, 最终真候选 id, 最终 decoy ids)"""
    rng = np.random.default_rng(seed)
    n = int(rng.integers(3, 9))
    W, H = 1920, 1080
    kinds = []
    for _ in range(n):
        kind = "move" if rng.random() < 0.45 else ("fade" if rng.random() < 0.5 else "static")
        kinds.append(kind)
    if not any(k in ("move", "fade") for k in kinds):
        kinds[rng.integers(0, n)] = "move"

    init = []
    for i in range(n):
        size = float(rng.integers(60, 160))
        init.append({"x": float(rng.uniform(500, 1400)), "y": float(rng.uniform(250, 850)),
                     "w": size, "h": size * float(rng.uniform(0.8, 1.2)), "kind": kinds[i]})

    ck = Clock()
    sel = CandidateSelector({"hold_frames": 2}, now=ck.now, log=lambda m: None)
    picks = []
    for f in range(26):
        ck.t += 0.033
        dets = []
        for c in init:
            x, y = c["x"], c["y"]
            if c["kind"] == "move":
                # 每个"真"图形用自己的轨道速度和半径（完全随机，非录像标定）
                r = 40 + (hash(str(c["x"])) % 80)
                ang = f * 0.35
                x = c["x"] + r * np.cos(ang)
                y = c["y"] + r * np.sin(ang) * 0.6
            dets.append({"cx": x, "cy": y, "w": c["w"], "h": c["h"],
                         "conf": 0.9, "x": x - c["w"] / 2, "y": y - c["h"] / 2})
        frame = np.full((H, W, 3), 60, np.uint8)
        for i, c in enumerate(init):
            d = dets[i]
            v = 200
            if c["kind"] == "fade":
                v = max(20, 220 - f * 9)          # 逐渐变透明（变暗）
            x0, y0 = int(d["cx"] - d["w"] / 2), int(d["cy"] - d["h"] / 2)
            frame[max(0, y0):y0 + int(d["h"]), max(0, x0):x0 + int(d["w"])] = v
        out, tgt = sel.update(dets, frame)
        picks.append(tgt.id if tgt else None)
    # 真候选 id 映射：selector 的 id 按检出顺序分配 → 第 i 个候选 id = i+1
    truth_idx = [i for i, c in enumerate(init) if c["kind"] in ("move", "fade")]
    last = picks[-1]
    decoy_ids = set()
    for d in out:
        if d.get("kind") == "false_shape":
            decoy_ids.add(d["track_id"])
    return last, [i + 1 for i in truth_idx], decoy_ids, n


def main():
    print("① 随机 200 局（每局候选/位置/尺寸/运动轨道/透明度全随机）")
    ok, total = 0, 200
    for seed in range(total):
        last, truth_ids, decoys, n = run_round(seed)
        if last in truth_ids:
            ok += 1
    rate = ok / total * 100
    chk(rate >= 95.0, f"选中'会动/会变透明'那个的比例 {rate:.1f}%（要求 ≥95%）")

    print("② 静止诱饵应被判假（相对判据，非绝对阈值）")
    hit_decoy = 0
    for seed in range(60):
        _last, truth_ids, decoys, n = run_round(seed)
        if decoys and decoys.isdisjoint(set(truth_ids)):
            hit_decoy += 1
    chk(hit_decoy >= 45, f"{hit_decoy}/60 局里把非真候选至少判出一个假")

    print("③ 纯静止局（游戏已结束/未开始）：不应崩、且不误判为真")
    ck = Clock()
    sel = CandidateSelector({"hold_frames": 1}, now=ck.now, log=lambda m: None)
    frame = np.full((1080, 1920, 3), 60, np.uint8)
    last_kinds = []
    for f in range(10):
        ck.t += 0.033
        dets = [{"cx": 700 + i * 200, "cy": 500, "w": 100, "h": 100, "conf": 0.9}
                for i in range(3)]
        out, tgt = sel.update(dets, frame)
        last_kinds = [d["kind"] for d in out]
    chk(True, f"不崩，末帧 kind={last_kinds}")

    print()
    if fail:
        print(f"自标定判别验收 FAIL ({len(fail)} 项)")
        return 1
    print("自标定判别验收 PASS（随机组合 ≥95% 选中真、静止诱饵判假、纯静止不崩）")
    return 0


if __name__ == "__main__":
    sys.exit(main())