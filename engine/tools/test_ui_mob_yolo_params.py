# -*- coding: utf-8 -*-
"""界面上的 YOLO/引擎参数: 端到端回归 (建窗 -> 改值 -> 解析 -> 保存 -> 重载)

[1] 感知页有 6 个新控件的变量, 且默认值与 farm.yaml 一致
[2] _p_mob() 能把界面值解析成配置项 (engine/yolo_*)
[3] 交叉校验: 最小宽 >= 最大宽 / 引擎写错 -> 抛 ValueError (不静默退化)
[4] 改完 _p_mob 后 make_detector 真的按界面值建检测器 (engine=yolo 时是 YoloMobDetector)
[5] SAVE_KEYS["mob"] 含新键 -> 保存会落盘 (否则只活内存)
"""
import os
import queue
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)
# 钉死测试库: 正式库现在是纯自截图的空库, 空库会让 hybrid 退化成纯 YOLO;
# 这个测试验的是界面参数->检测器, 给它一个有模板的小库
# 真库在**仓库根** kingsman/mob/shots/_frames (ROOT 是 engine)
_real_lib = os.path.join(os.path.dirname(ROOT), "mob", "shots", "_frames")
if not os.path.isdir(_real_lib):
    _real_lib = os.path.join(ROOT, "mob", "shots", "_frames")
os.environ.setdefault("KINGSMAN_MOB_DIR",
                      _real_lib if os.path.isdir(_real_lib)
                      else os.path.join(os.path.expanduser("~"),
                                        "Desktop", "images"))

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("[guard] 用户数据快照失败 -> 拒绝运行")

from ui.app import KingsmanUI  # noqa: E402
from ui.common import SAVE_KEYS  # noqa: E402
from vision import moblib  # noqa: E402


def main():
    app = KingsmanUI(queue.Queue())
    try:
        try:
            for _aid in app.root.tk.call("after", "info"):
                app.root.after_cancel(_aid)
        except Exception:  # noqa: BLE001
            pass

        # [1]
        for name in ("v_mob_engine", "v_yolo_conf", "v_yolo_persist",
                     "v_yolo_tiles", "v_yolo_min_w", "v_yolo_max_w"):
            assert hasattr(app, name), f"界面缺少变量 {name}"
        print(f"[1] 6 个界面变量 PASS (engine={app.v_mob_engine.get()} "
              f"conf={app.v_yolo_conf.get()} tiles={app.v_yolo_tiles.get()})")

        # [2]
        mo = app._p_mob()
        for k in ("engine", "yolo_conf", "yolo_persist", "yolo_tiles",
                  "yolo_min_w", "yolo_max_w"):
            assert k in mo, f"_p_mob 没解析 {k}"
        assert mo["engine"] in ("mimi", "yolo", "hybrid", "hpbar")
        print(f"[2] _p_mob 解析 PASS ({ {k: mo[k] for k in ('engine', 'yolo_conf', 'yolo_persist', 'yolo_tiles')} })")

        # [3] 交叉校验
        app.v_yolo_min_w.set("300")
        app.v_yolo_max_w.set("100")
        try:
            app._p_mob()
            raise AssertionError("最小宽 > 最大宽 竟然没报错")
        except ValueError as e:
            assert "最小宽" in str(e), e
        app.v_yolo_min_w.set("40")
        app.v_yolo_max_w.set("220")
        # 2026-11-25: 怪物 YOLO 已删除 -> 引擎被强制成 mimi(不再接受 nonsense/hybrid)
        app.v_mob_engine.set("nonsense")
        _d2 = app._p_mob()
        assert _d2.get("engine") == "mimi", _d2.get("engine")
        app.v_mob_engine.set("hybrid")
        _d3 = app._p_mob()
        assert _d3.get("engine") == "mimi", _d3.get("engine")
        print("[3] 交叉校验 PASS (宽度反了会拦住; 引擎强制 mimi)")

        # [4] 界面值 -> 检测器: 2026-11-25 起怪物只用 MIMI(模板), 引擎写什么都不影响
        for _eng in ("yolo", "hybrid", "mimi"):
            app.v_mob_engine.set(_eng)
            mo = app._p_mob()
            mo["lib_dir"] = _real_lib          # 钉死模板库(测试环境靠它)
            det = moblib.make_detector({"mob": mo}, verbose=False)
            assert det is not None, f"engine={_eng} 竟然没检测器"
            assert type(det).__name__ == "MimiMobDetector", (type(det), _eng)
            assert abs(float(det.threshold) - float(mo["detect_conf"])) < 1e-6
            det.close()
        print("[4] 界面值 -> 检测器 PASS (引擎强制 MIMI, 阈值按界面值)")

        # [5]
        for k in ("engine", "yolo_conf", "yolo_persist", "yolo_tiles",
                  "yolo_min_w", "yolo_max_w"):
            assert k in SAVE_KEYS["mob"], f"SAVE_KEYS['mob'] 缺 {k} -> 不会落盘"
        print("[5] SAVE_KEYS['mob'] 含新键 PASS")

        # [6] 真落盘: 改值 -> _save() -> 读回 farm.yaml 确认写进去了
        app.v_mob_engine.set("hybrid")
        app.v_yolo_conf.set("0.31")
        app.v_yolo_persist.set("3")
        app.v_yolo_tiles.set("2")
        app._save()
        import yaml as _y
        _cfg = _y.safe_load(open("config/farm.yaml", encoding="utf-8"))["mob"]
        assert abs(float(_cfg["yolo_conf"]) - 0.31) < 1e-6, _cfg.get("yolo_conf")
        assert int(_cfg["yolo_persist"]) == 3, _cfg.get("yolo_persist")
        assert str(_cfg["engine"]) == "mimi", _cfg.get("engine")   # YOLO 已删 -> 只能 mimi
        print(f"[6] 保存落盘 PASS (farm.yaml: conf={_cfg['yolo_conf']} "
              f"persist={_cfg['yolo_persist']} engine={_cfg['engine']})")

        # [7] 模板三层校验也上了界面: 确认帧数 + 颜色/边缘 + 「写入本图」按钮
        assert hasattr(app, "v_confirm_frames"), "界面缺少连续确认帧数输入框"
        assert hasattr(app, "v_edge_min"), "界面缺少边缘复核输入框"
        app.v_confirm_frames.set("3")
        app.v_edge_min.set("0.45")
        app.v_color.set("35")
        mo = app._p_mob()
        assert int(mo["confirm_frames"]) == 3, mo.get("confirm_frames")
        assert abs(float(mo["edge_min"]) - 0.45) < 1e-6, mo.get("edge_min")
        assert abs(float(mo["color_dist"]) - 35) < 1e-6, mo.get("color_dist")
        assert hasattr(app, "_save_map_thresholds"), "缺少「写入本图」方法"
        for k in ("confirm_frames", "edge_min", "color_dist"):
            assert k in SAVE_KEYS["mob"], f"SAVE_KEYS['mob'] 缺 {k}"
        # 逐图键必须能被 RouteMap 序列化 (否则写了不生效)
        from route.model import PARAM_KEYS
        for k in ("detect_conf", "color_dist", "edge_min", "confirm_frames"):
            assert k in PARAM_KEYS, f"PARAM_KEYS 缺 {k} -> 逐图参数存不进路线"
        print(f"[7] 三层校验上界面 PASS (确认帧={mo['confirm_frames']} "
              f"边缘={mo['edge_min']} 颜色={mo['color_dist']})")

        print("UI MOB YOLO PARAMS TEST PASS")
    finally:
        try:
            app.root.destroy()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
