# -*- coding: utf-8 -*-
"""UI 参数 保存->读回 回环测试 (备份/还原 farm.yaml, 不污染用户配置)

覆盖 S4b 拆分回归: _save 内部 _val_eq 曾引用 KingsmanUI -> 保存静默失败。
"""
import io
import os
import queue
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import yaml  # noqa: E402

from ui.app import KingsmanUI  # noqa: E402

import _guard  # noqa: E402

if not _guard.install():          # 失败也不许污染用户数据 (见 tools/_guard.py)
    raise SystemExit("[guard] 用户数据快照失败 -> 拒绝运行测试 "
                     "(避免改动真实 config/routes/模板)")

P = os.path.join(ROOT, "config", "farm.yaml")


def main():
    # 拦下所有模态框: 测试里任何弹窗都会**永久卡住**(无人点确定) -> 变成打印/断言,
    # 这样"卡死"会立刻变成一条能看出原因的错误
    from tkinter import messagebox as _mb

    def _mk(name):
        def _f(*a, **k):
            print(f"[ui] 拦下模态框 {name}: {str(a)[:160]}")
            if name == "showerror":
                raise AssertionError(f"UI 弹了错误框: {a}")
            return 1
        return _f

    for _n in ("showerror", "showwarning", "showinfo", "askyesno",
               "askyesnocancel", "askokcancel", "askretrycancel"):
        if hasattr(_mb, _n):
            setattr(_mb, _n, _mk(_n))
    bak = P + ".ui_save_bak"
    shutil.copy2(P, bak)
    try:
        app = KingsmanUI(queue.Queue())
        app.v_preset.set("strict")
        app.v_edge_min.set("0.2")
        app.v_ob_death.set("5")
        app.v_rt_air.set("600")
        app.v_rp_min.set("7")
        app.v_bf_def.set("90")
        app.v_pk_mode.set("tap")
        app.v_pk_every.set("0.4, 0.8")       # 自动拾取间隔: 用户自设
        app.v_pk_rel.set(False)
        app.v_rl_srv.set("4")                # 掉线重连: 大区/频道/角色 (点击序号)
        app.v_rl_chan.set("15")
        app.v_rl_char.set("1")
        app.v_rl_step_wait.set("2.0")
        app._save()
        app.root.destroy()
        d = yaml.safe_load(io.open(P, encoding="utf-8"))
        checks = {
            "mob.preset": d["mob"].get("preset") == "strict",
            "mob.edge_min": abs(float(d["mob"].get("edge_min", 0)) - 0.2) < 1e-9,
            "observer.death_confirm_frames": d["observer"].get("death_confirm_frames") == 5,
            "route.air_ms": d["route"].get("air_ms") == 600,
            "route_point.min_area": d["route_point"].get("min_area") == 7,
            "buff.default_cooldown": abs(float(d["buff"].get("default_cooldown", 0)) - 90) < 1e-9,
            "pickup.mode": d["pickup"].get("mode") == "tap",
            "pickup.tap_every_s": [float(x) for x in d["pickup"].get("tap_every_s") or []] == [0.4, 0.8],
            "reconnect.server_idx": d["reconnect"].get("server_idx") == 4,
            "reconnect.channel_idx": d["reconnect"].get("channel_idx") == 15,
            "reconnect.char_idx": d["reconnect"].get("char_idx") == 1,
            "reconnect.step_wait_s": abs(float(d["reconnect"].get("step_wait_s", 0)) - 2.0) < 1e-9,
        }
        bad = [k for k, v in checks.items() if not v]
        assert not bad, f"未落盘: {bad}"
        # 排版: 间隔列表应保持行内 [0.4, 0.8] (不被 ruamel 展开成多行)
        txt = io.open(P, encoding="utf-8").read()
        assert "tap_every_s: [0.4, 0.8]" in txt, "tap_every_s 未写成行内列表"
        # 已标定的点击坐标 (UI 不管) 必须原样保留, 不能被保存覆盖
        assert len(d["reconnect"].get("channel_click") or []) == 20, "保存把已标定坐标弄丢了"
        print("UI-SAVE ROUNDTRIP PASS", len(checks), "项 (含 拾取间隔/重连序号 落盘)")
    finally:
        shutil.move(bak, P)


if __name__ == "__main__":
    main()
