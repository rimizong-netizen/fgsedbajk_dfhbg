# -*- coding: utf-8 -*-
"""M6a 怪物感知: 每个可调项"输入 -> 保存 -> 重新读盘" 全量回归 (V088)

用户: "检查 M6a 怪物感知里是否所有可调节的选项输入值以后能够正常保存"

做法: 真建 UI -> 逐项改值 -> _collect() -> 走 SAVE_KEYS 写到临时 yaml -> 重新读盘
      比对; 同时检查 _p_mob() 产出的每个键都在 SAVE_KEYS["mob"] 里 (漏写会在这里报)。
"""
import copy
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import queue
import tkinter as tk  # noqa: E402

from farm.runner import load_config  # noqa: E402
from ui.app import KingsmanUI  # noqa: E402
from ui.common import SAVE_KEYS  # noqa: E402

# 面板上的可调项 -> (StringVar 名, 新值, 期望保存值, 中文名)
FIELDS = [
    ("v_map", "测试地图A", "测试地图A", "地图别名"),
    ("v_det_conf", "0.73", 0.73, "相似度阈值"),
    ("v_scan_hz", "17", 17.0, "扫描频率"),
    ("v_engage", "333", 333.0, "射程"),
    ("v_band", "155", 155.0, "高度带"),
    ("v_color", "45", 45.0, "颜色复核"),
    ("v_min_mobs", "3", 3, "最低攻击怪物数"),
    ("v_travel_keys", "二段跳,瞬移", "二段跳,瞬移", "无怪赶路技能键"),
    ("v_travel_gap", "1.4", 1.4, "无怪赶路间隔"),
]


def _roundtrip(app, cfg):
    """按 SAVE_KEYS 写一份临时 yaml, 再读回来 (等同"点保存")"""
    from ruamel.yaml import YAML
    from core.configio import dump_yaml_atomic
    y = YAML()
    y.width = 4096
    with open("config/farm.yaml", encoding="utf-8") as f:
        data = y.load(f)
    for sec, keys in SAVE_KEYS.items():
        data.setdefault(sec, {})
        for k in keys:
            if k in cfg.get(sec, {}):
                data[sec][k] = cfg[sec][k]
    # 本测试只验证 UI 字段能落盘读回；newmap 下 route.file/mob.map 会被
    # world.map_id 的官方名归一（新契约），临时副本切 legacy 免得把归一当失败。
    if str((data.get("route") or {}).get("source") or "") == "newmap":
        data["route"]["source"] = "legacy"
    tmpd = tempfile.mkdtemp(prefix="mobsave_")
    try:
        dst = os.path.join(tmpd, "farm.yaml")
        dump_yaml_atomic(dst, data, y)
        return load_config(dst), tmpd
    except Exception:
        shutil.rmtree(tmpd, ignore_errors=True)
        raise


def main():
    root = tk.Tk()
    root.withdraw()
    app = KingsmanUI(queue.Queue())
    root = app.root
    ok = []

    # ---- 1) 逐项改值 -> collect -> 保存 -> 重新读盘 ----
    for var, new, want, cn in FIELDS:
        v = getattr(app, var)
        v.set(new)
    cfg = app._collect()
    mo = cfg["mob"]
    for var, new, want, cn in FIELDS:
        key = {"v_map": "map", "v_det_conf": "detect_conf",
               "v_scan_hz": "scan_hz", "v_engage": "engage_range",
               "v_band": "engage_band_y", "v_color": "color_dist",
               "v_min_mobs": "attack_min_mobs",
               "v_travel_keys": "travel_skill_keys",
               "v_travel_gap": "travel_skill_gap_s"}[var]
        got = mo.get(key)
        assert got == want, f"{cn}({key}): collect 得到 {got!r}, 期望 {want!r}"
        ok.append(cn)
    print(f"[1] _collect 读表单 PASS ({len(ok)} 项)")

    # ---- 2) 保存到 yaml 再读回 ----
    reloaded, tmpd = _roundtrip(app, cfg)
    try:
        rmo = reloaded.get("mob") or {}
        bad = []
        for var, new, want, cn in FIELDS:
            key = {"v_map": "map", "v_det_conf": "detect_conf",
                   "v_scan_hz": "scan_hz", "v_engage": "engage_range",
                   "v_band": "engage_band_y", "v_color": "color_dist",
                   "v_min_mobs": "attack_min_mobs",
                   "v_travel_keys": "travel_skill_keys",
                   "v_travel_gap": "travel_skill_gap_s"}[var]
            if rmo.get(key) != want:
                bad.append(f"{cn}({key}): 存盘后 {rmo.get(key)!r} != {want!r}")
        assert not bad, "保存后读回不一致:\n  " + "\n  ".join(bad)
        print(f"[2] 保存->读盘 全部一致 PASS ({len(FIELDS)} 项)")
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    # ---- 3) 勾选项 (enabled / flip) ----
    app.v_mob_en.set(False)
    app.v_flip.set(False)
    mo2 = app._collect()["mob"]
    assert mo2["enabled"] is False and mo2["flip"] is False
    app.v_mob_en.set(True)
    app.v_flip.set(True)
    mo3 = app._collect()["mob"]
    assert mo3["enabled"] is True and mo3["flip"] is True
    print("[3] 勾选项 启用/镜像 保存 PASS")

    # ---- 4) 界面上写出的每个键都必须能存盘 (漏写 SAVE_KEYS 会在这里暴露) ----
    # 这些是 _p_mob() 显式产出的 (界面可调项); 其余键是文件里原有的高级项, 保存时原样保留
    _ui_keys = ["enabled", "map", "detect_conf", "mimi_threshold", "scan_hz",
                "engage_range", "engage_band_y", "range_explicit", "color_dist",
                "flip", "preset", "edge_min",
                "reverse_max_distance", "reverse_hold_ms", "reverse_cooldown_s",
                "combat_nav_hold_s", "attack_min_mobs",
                "travel_skill_keys", "travel_skill_gap_s"]
    miss = [k for k in _ui_keys if k not in SAVE_KEYS["mob"]]
    assert not miss, f"界面写出的键没进 SAVE_KEYS['mob'] -> 存不进文件: {miss}"
    print(f"[4] SAVE_KEYS 覆盖界面全部可调键 PASS ({len(_ui_keys)} 键)")

    # ---- 5) 非法输入必须报错, 不能静默变成默认值 ----
    app.v_det_conf.set("abc")
    try:
        app._collect()
    except ValueError as e:
        print(f"[5] 非法阈值被拦下 PASS ({str(e)[:28]}…)")
    else:
        raise AssertionError("非法阈值没有报错 (会被静默保存)")

    root.destroy()
    print("MOB SAVE TEST PASS")


if __name__ == "__main__":
    main()
