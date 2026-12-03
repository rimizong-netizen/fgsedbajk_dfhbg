# -*- coding: utf-8 -*-
"""固定帧回归 —— 记**命中列表**(不只数量), 分开报 漏怪/新增/漂移, 并验证换路径仍一致。

为什么要有它 (交接文档待办 #1, 对齐 MIMI 的 diagnostics/regression_check.py):
  · 只记命中**数量** -> A 怪跑位、B 怪补上, 数量一样但结论已经错了, 看不出来。
  · 只测"当前工作目录" -> 打包/移动后帧库解析不到, 会**静默变成零模板**, 也看不出来。
所以: 固定截图 + 逐条记 (名字,x,y,w,h,分数); 再单独跑一遍"换工作目录 + 环境变量"。

用法:
    python tools/regression_check.py            # 跟基线比, 任何不一致 -> 退出码 1
    python tools/regression_check.py --update   # 用当前结果写/更新基线 (先人工看命中清单)

规矩 (交接文档 §5): ① 一次只改一个变量 ② 误报/漏怪分开统计 ③ 结果不一致先回退再叠加
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

import cv2
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.imgio import imread_u  # noqa: E402
from vision import moblib  # noqa: E402
from vision.mimi_mob import MOB_LIB_ENV  # noqa: E402

# 固定基准帧 (待办 #2: 覆盖不同地形/怪 + 一张"干净负样本")
#   test_last.png = 用户最近一次试认画面; 基线须与 MIMI 原版同帧同模板核对后更新
#   now.png       = 2 处野猪 + 2 处幼魔精灵 (用户「保存当前画面」)
#   calib_0.png   = 干净场景, 期望 0 命中 (抓误报回归)
FRAMES = ["frames/test_last.png", "frames/now.png", "frames/calib_0.png"]
BASELINE = os.path.join(ROOT, "tools", "regression_baseline.json")

TOL_PX = 8.0        # 同一只怪: 中心距 <= 8px 视为"同一处"
TOL_CONF = 0.05     # 同一处: 分数漂移超过它才算"变了"


def load_cfg():
    try:
        with open(os.path.join(ROOT, "config", "farm.yaml"), encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def hits_of(frame, det):
    """检测 -> 规范化的命中列表 (确定性排序, 便于逐条比对)"""
    out = []
    for d in (det.detect(frame) or []):
        out.append({
            "name": str(d["name"]),
            "x": int(d["x"]), "y": int(d["y"]),
            "w": int(d["w"]), "h": int(d["h"]),
            "conf": round(float(d["conf"]), 4),
        })
    out.sort(key=lambda z: (z["name"], z["y"], z["x"]))
    return out


def _center(h):
    return h["x"] + h["w"] / 2.0, h["y"] + h["h"] / 2.0


def match_hits(base, now, tol_px=TOL_PX):
    """同怪 + 中心距 <= tol_px 的贪心最近配对。
    返回 (paired, missing, added, drift):
      paired  = [(基线命中, 现在命中, 距离), ...]
      missing = 基线里有、现在没有的 (漏怪)
      added   = 现在多出来的 (新增命中 / 可能误报)
      drift   = 配对成功但分数漂移超过 TOL_CONF 的 [(基, 现, 分差), ...]
    """
    cand = []
    for i, b in enumerate(base):
        bx, by = _center(b)
        for j, n in enumerate(now):
            if b["name"] != n["name"]:
                continue
            nx, ny = _center(n)
            dist = ((bx - nx) ** 2 + (by - ny) ** 2) ** 0.5
            if dist <= tol_px:
                cand.append((dist, i, j))
    cand.sort(key=lambda z: z[0])
    used_b, used_n = set(), set()
    paired = []
    for dist, i, j in cand:
        if i in used_b or j in used_n:
            continue
        used_b.add(i)
        used_n.add(j)
        paired.append((base[i], now[j], dist))
    missing = [b for i, b in enumerate(base) if i not in used_b]
    added = [n for j, n in enumerate(now) if j not in used_n]
    drift = [(b, n, n["conf"] - b["conf"]) for b, n, _d in paired
             if abs(n["conf"] - b["conf"]) > TOL_CONF]
    return paired, missing, added, drift


def _same_path(a, b):
    return os.path.normcase(os.path.abspath(a or "")) == \
        os.path.normcase(os.path.abspath(b or ""))


def check_paths(cfg, lib):
    """换工作目录 + 环境变量后, 帧库仍应解析到同一处 (打包/移动防呆)。"""
    ok = True
    got = moblib.lib_dir(cfg)
    if not _same_path(got, lib):
        print(f"  [!!] 同目录重算不一致: {got} != {lib}")
        ok = False
    else:
        print(f"  [OK] 同目录重算: {got}")
    old_cwd = os.getcwd()
    old_env = os.environ.get(MOB_LIB_ENV)
    try:
        os.environ[MOB_LIB_ENV] = lib
        os.chdir(tempfile.gettempdir())
        moved = moblib.lib_dir(cfg)
    finally:
        os.chdir(old_cwd)
        if old_env is None:
            os.environ.pop(MOB_LIB_ENV, None)
        else:
            os.environ[MOB_LIB_ENV] = old_env
    if not _same_path(moved, lib):
        print(f"  [!!] 换 cwd+{MOB_LIB_ENV} 后解析不一致: {moved} != {lib}")
        ok = False
    else:
        print(f"  [OK] 换 cwd+{MOB_LIB_ENV} 后仍解析到: {moved}")
    return ok


def main():
    update = "--update" in sys.argv[1:]
    cfg = load_cfg()
    lib = moblib.lib_dir(cfg)
    if not lib or not os.path.isdir(lib):
        print("FAIL: 找不到怪物帧库 (mob/_frames); 可用 KINGSMAN_MOB_DIR 指定")
        return 1
    print(f"帧库: {lib}")
    det = moblib.make_detector(cfg, selected_only=True, verbose=False)
    if det is None or not det.count:
        print("FAIL: 没有可用模板 (本图怪清单为空 / 都加载失败) "
              "-> 先怀疑路径或模板为零, 不是算法退化")
        return 1
    print(f"模板: {det.count} 张 / {len(det.loaded_dirs)} 种")
    baseline = {}
    if os.path.isfile(BASELINE):
        try:
            baseline = json.load(open(BASELINE, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            baseline = {}

    fails = []
    new_base = dict(baseline)
    for rel in FRAMES:
        fp = os.path.join(ROOT, rel)
        frame = imread_u(fp, cv2.IMREAD_COLOR)
        if frame is None:
            print(f"\n[!!] 读不到帧 {rel} (先把它放进 frames/)")
            fails.append(f"{rel}:no-frame")
            continue
        now = hits_of(frame, det)
        again = hits_of(frame, det)
        print(f"\n=== {rel}  {frame.shape[1]}x{frame.shape[0]}  命中 {len(now)} ===")
        for h in now:
            print(f"  {h['name']:>16s}  ({h['x']:4d},{h['y']:4d}) "
                  f"{h['w']}x{h['h']}  {h['conf']:.3f}")
        if now != again:
            print("  [!!] 同帧连跑两次结果不一致 -> 检测器不确定 (查排序/随机)")
            fails.append(f"{rel}:nondeterministic")

        if update:
            new_base[rel] = now
            continue
        b = baseline.get(rel)
        if b is None:
            print(f"  [--] 基线里没有 {rel} -> 先跑 `--update` 录一次")
            fails.append(f"{rel}:no-baseline")
            continue
        _paired, missing, added, drift = match_hits(b, now)
        if not missing and not added and not drift:
            print("  [OK] 与基线一致")
            continue
        if missing:
            print(f"  [!!] 漏怪 {len(missing)} 处 (基线有、现在没有):")
            for h in missing:
                print(f"        {h['name']} ({h['x']},{h['y']}) {h['conf']:.3f}")
            fails.append(f"{rel}:missing={len(missing)}")
        if added:
            print(f"  [!!] 新增命中 {len(added)} 处 (现在多出来的, 可能是误报):")
            for h in added:
                print(f"        {h['name']} ({h['x']},{h['y']}) {h['conf']:.3f}")
            fails.append(f"{rel}:added={len(added)}")
        if drift:
            print(f"  [!!] 分数漂移 {len(drift)} 处 (|Δ| > {TOL_CONF}):")
            for b_h, n_h, d in drift:
                print(f"        {b_h['name']} ({b_h['x']},{b_h['y']}) "
                      f"{b_h['conf']:.3f} -> {n_h['conf']:.3f}  ({d:+.3f})")
            fails.append(f"{rel}:drift={len(drift)}")

    if update:
        try:
            with open(BASELINE, "w", encoding="utf-8") as f:
                json.dump(new_base, f, ensure_ascii=False, indent=1)
            print(f"\n基线已写入 {BASELINE}")
        except Exception as e:  # noqa: BLE001
            print(f"\n[!!] 基线写入失败: {e}")
            fails.append("baseline-write")
    else:
        print("\n--- 路径解析 (打包/移动防呆) ---")
        if not check_paths(cfg, lib):
            fails.append("paths")

    print()
    if fails:
        print("FAIL: " + ", ".join(fails))
        return 1
    print("regression: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
