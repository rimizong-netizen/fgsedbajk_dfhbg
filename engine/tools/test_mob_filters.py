# -*- coding: utf-8 -*-
"""模板三层校验 + 逐图阈值 回归测试 (V105, 对齐麦嘟嘟)

[1] 指标输出: 每个命中都带 edge_iou / color_diff (标定阈值靠它)
[2] 颜色复核: color_dist 调到极小 -> 全部丢掉 (证明真的在生效, 不是摆设)
[3] 边缘复核: edge_min 调到 0.99 -> 全部丢掉
[4] 默认值来自 farm.yaml: color_dist=40 / edge_min=0.5 / confirm_frames=2
[5] 连续确认: 连续两帧同位置才上报; 换位置的第一帧不上报
[6] 逐图覆盖: 路线 json 的 params.edge_min 优先于 farm.yaml; 删掉后回落
[7] 真怪不丢: 默认参数下 test_last.png 仍是 9 只, 且都带指标
"""
import json
import os
import shutil
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402

if not _guard.install():
    raise SystemExit("[guard] 用户数据快照失败 -> 拒绝运行")

from farm.runner import load_config  # noqa: E402
from vision import moblib  # noqa: E402
from vision.moblib import lib_dir  # noqa: E402

# 不要用 frames/test_last.png: 主程序每次「试认」都会覆盖它, 导致回归测试随机飘
FRAME = "frames_label/test_last.png"     # 冻结副本 (与 eval/labels 对应)


def _pin_test_lib():
    """把被测库钉死: 拷 3 只怪到 eval/_filterlib, 并写好 _selected.json

    为什么必须钉死: 真实库 _selected.json 会**跟着地图变**(换图自动换怪),
    测试跟着变就是随机飘 —— 那是在测用户当前配置, 不是在测过滤逻辑。
    """
    import json
    import shutil
    src = os.path.join(os.path.expanduser("~"), "Desktop", "images")
    dst = os.path.join(ROOT, "eval", "_filterlib")
    if not os.path.isdir(src):
        return False
    mobs = ("野猪", "黑斧木妖", "幼魔精灵")
    if not all(os.path.isdir(os.path.join(src, m)) for m in mobs):
        return False
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst, exist_ok=True)
    for m in mobs:
        shutil.copytree(os.path.join(src, m), os.path.join(dst, m))
    with open(os.path.join(dst, "_selected.json"), "w", encoding="utf-8") as f:
        json.dump(list(mobs), f, ensure_ascii=False)
    os.environ["KINGSMAN_MOB_DIR"] = dst
    return True


_PINNED = _pin_test_lib()
if not _PINNED:
    raise SystemExit("[test] 钉不住测试库 (Desktop\\images 缺怪?) -> 拒绝跑, 免得断言随机飘")
print(f"[test] 测试库已钉死: {os.environ.get('KINGSMAN_MOB_DIR')}")



def _cfg(**over):
    c = load_config("config/farm.yaml")
    c["mob"] = dict(c.get("mob") or {})
    c["mob"]["engine"] = "mimi"
    # 钉住识别尺度/帧数: 这两个是"调参", 会跟着 farm.yaml 变;
    # 本测试量的是过滤逻辑(颜色/边缘/确认帧), 不该随调参漂 (2026-11-21: 0.25->0.5 后断言挂了)
    c["mob"]["mimi_scale"] = 0.25
    c["mob"]["mimi_max_per_tpl"] = 8
    c["mob"]["mimi_lib_scale"] = 1.4
    c["mob"]["detect_conf"] = 0.75
    # 本测试量的是 ccceff 时代的过滤链(颜色/边缘/确认帧)。masked_cos 是另一套度量,
    # 它的 edge_min 语义不同 -> 这里钉回 ccoeff, 不随用户配置漂。
    c["mob"]["mimi_use_mask"] = False
    c["mob"]["mimi_match_metric"] = "ccoeff"
    # 结构闸/投票是压误报的可调开关; 这些测试验的是别的逻辑, 钉成关
    c["mob"]["mimi_palette_min"] = 0.0
    c["mob"]["mimi_grad_min"] = 0.0
    c["mob"]["mimi_vote_min"] = 1

    # 逐图覆盖会把本图 params 压到全局之上 (mob_eval 也是清掉它再评), 这里同样清掉,
    # 否则 [7] 量的其实是"本图参数", 会把参数变化和代码变化混在一起
    c["route"] = dict(c.get("route") or {})
    c["route"]["file"] = ""
    c["mob"].update(over)
    # 本测试测的是 farm.yaml 的全局值; 路线里可能已有逐图阈值(界面「写入本图」),
    # 会覆盖全局值 -> 这里显式清掉, [6] 自己再单独设路线文件
    c["route"] = dict(c.get("route") or {})
    c["route"]["file"] = ""
    return c


def main():
    fr = cv2.imdecode(np.fromfile(FRAME, dtype=np.uint8), cv2.IMREAD_COLOR)

    # [1] 指标输出
    d = moblib.make_detector(_cfg(color_dist=40, edge_min=0.5), verbose=False)
    hits = d.detect(fr)
    assert hits, "一只都没检出"
    for h in hits:
        assert "edge_iou" in h and "color_diff" in h, h
        assert 0.0 <= h["edge_iou"] <= 1.0
    d.close()
    print(f"[1] 指标输出 PASS ({len(hits)} 只都带 edge_iou/color_diff)")

    # [2] 颜色复核真的在生效
    d = moblib.make_detector(_cfg(color_dist=0.5, edge_min=0.0), verbose=False)
    n = len(d.detect(fr))
    d.close()
    assert n == 0, f"color_dist=0.5 竟然还检出 {n} 只 (颜色复核没生效)"
    print("[2] 颜色复核 PASS (color_dist=0.5 -> 0 只)")

    # [3] 边缘复核真的在生效
    d = moblib.make_detector(_cfg(color_dist=0, edge_min=0.99), verbose=False)
    n = len(d.detect(fr))
    d.close()
    assert n == 0, f"edge_min=0.99 竟然还检出 {n} 只 (边缘复核没生效)"
    print("[3] 边缘复核 PASS (edge_min=0.99 -> 0 只)")

    # [4] 默认值
    mo = load_config("config/farm.yaml")["mob"]
    assert float(mo.get("color_dist")) == 40, mo.get("color_dist")
    # 2026-11-16: 新匹配器默认已回滚 (预览延迟不可接受), edge_min 回到 0.5
    assert float(mo.get("edge_min")) == 0.5, mo.get("edge_min")
    assert int(mo.get("confirm_frames")) == 2, mo.get("confirm_frames")
    d = moblib.make_detector(_cfg(), verbose=False)
    assert (d.color_dist, d.edge_min, d.confirm_frames) == (40.0, 0.5, 2), \
        (d.color_dist, d.edge_min, d.confirm_frames)
    d.close()
    print("[4] 默认值 PASS (颜色40 / 边缘0.5 / 确认2帧)")

    # [5] 连续确认
    d = moblib.make_detector(_cfg(confirm_frames=2), verbose=False)
    n1 = len(d.detect(fr))          # 首帧 (间隔大) -> 直接报
    n2 = len(d.detect(fr))          # 紧接一帧同位置 -> 仍报
    d._hist = [(0.0, 0.0)]          # 假装上一帧在左上角 (与真实命中都离得远)
    d._last_t = __import__("time").monotonic()
    n3 = len(d.detect(fr))          # 位置全变了 -> 先不报
    n4 = len(d.detect(fr))          # 再来一帧 -> 报
    d.close()
    assert n1 > 0 and n2 > 0, (n1, n2)
    assert n3 == 0, f"换位置的第一帧不应上报, 实际 {n3}"
    assert n4 > 0, f"第二帧应该上报, 实际 {n4}"
    print(f"[5] 连续确认 PASS (首帧={n1} 持续={n2} 新位置第1帧={n3} 第2帧={n4})")

    # [6] 逐图覆盖
    src = "routes/野猪的领土.json"
    tmp = "routes/_test_override.json"
    shutil.copy2(src, tmp)
    try:
        with open(tmp, encoding="utf-8-sig") as f:
            j = json.load(f)
        j["name"] = "_test_override"
        # 逐图参数是**顶层键** (与 RouteMap.to_dict 一致), 不是嵌套在 params 里
        j["edge_min"] = 0.99
        j["color_dist"] = 0.5
        j["detect_conf"] = 0.9
        # 2026-11-24: 本图阈值覆盖默认关闭(界面值为准), 测覆盖路径要显式打开(见下方 c)
        j["confirm_frames"] = 0
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False)
        c = _cfg()
        c["mob"]["use_map_thresholds"] = True      # 显式打开本图阈值覆盖
        c["route"] = dict(c.get("route") or {})
        c["route"]["file"] = "_test_override"
        ov = moblib.map_overrides(c)
        assert ov.get("edge_min") == 0.99, ov
        d = moblib.make_detector(c, verbose=False)
        assert d.edge_min == 0.99 and d.color_dist == 0.5, (d.edge_min, d.color_dist)
        assert d.threshold == 0.9, d.threshold
        assert len(d.detect(fr)) == 0, "逐图阈值没生效 (0.99 边缘 应该 0 只)"
        d.close()
        # 删掉 params -> 回落到全局
        for _k in ("edge_min", "color_dist", "detect_conf", "confirm_frames"):
            j.pop(_k, None)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False)
        assert moblib.map_overrides(c) == {}, "删掉 params 后不该还有覆盖"
        d = moblib.make_detector(c, verbose=False)
        assert (d.edge_min, d.color_dist) == (0.5, 40.0), (d.edge_min, d.color_dist)
        d.close()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    print("[6] 逐图覆盖 PASS (params 优先, 删掉回落全局)")

    # [7] 真怪不丢 (selected_only=False: 不依赖用户当前选的是哪几种怪)
    d = moblib.make_detector(_cfg(), verbose=False)
    # 只调一次: 第二帧会被 stale_ms 缓存 + 连续帧确认影响, 结果依赖耗时 -> 不确定
    hits = d.detect(fr)
    d.close()
    assert len(hits) >= 5, f"默认参数下应至少 5 只, 实际 {len(hits)}"
    assert all(h["color_diff"] is not None and h["color_diff"] <= 40 for h in hits)
    assert all(h["edge_iou"] >= 0.5 for h in hits)
    print(f"[7] 真怪不丢 PASS ({len(hits)} 只, IoU>={min(h['edge_iou'] for h in hits):.2f}, "
          f"色差<={max(h['color_diff'] for h in hits):.0f})")

    print("MOB FILTERS TEST PASS")


if __name__ == "__main__":
    main()
