"""推理后端枚举 + 画面标注 验收"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.minigame.backend import (best_device, describe, find_device,  # noqa: E402
                                   list_devices, provider_options_for, providers_for)
from ui.overlay import draw_boxes  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


def t1_devices():
    print("① 设备枚举")
    devs = list_devices()
    chk(len(devs) >= 1, f"至少 1 项（{len(devs)}）")
    chk(devs[-1]["id"] == "cpu", f"CPU 永远最后：{devs[-1]['label']}")
    gpus = [d for d in devs if d["id"] != "cpu"]
    print(f"  硬件 GPU {len(gpus)} 块: " + "; ".join(d["label"] for d in gpus))
    for d in devs:
        chk("GB" in d["label"] or d["id"] == "cpu", f"标签含显存/CPU: {d['label'][:40]}")
    if gpus:
        chk(gpus[0]["provider"] == "DmlExecutionProvider", "GPU 项用 DML provider")
        chk(providers_for(gpus[0])[-1] == "CPUExecutionProvider", "GPU 项 CPU 兜底在最后")
        chk(provider_options_for(gpus[0])[0].get("device_id") == gpus[0]["device_id"],
            f"DML provider_options device_id={gpus[0]['device_id']}")
    chk(providers_for(devs[-1]) == ["CPUExecutionProvider"], "CPU 项只给 CPU")
    chk(describe(devs[0]["label"], devs).startswith("● 检测到"), describe("x", devs)[:20])


def t2_find():
    print("② 选择解析")
    devs = list_devices()
    d0 = devs[0]
    chk(find_device(devs, d0["id"]) is d0, "按 id 命中")
    chk(find_device(devs, d0["label"]) is d0, "按完整标签命中")
    chk(find_device(devs, "不存在的卡") is d0, "未知选择回退第一项")


def t2b_best_device():
    print("②b 选卡：跳过虚拟显示，优先非虚拟+显存最大")
    devs = list_devices()
    bd = best_device(devs)
    chk(bd is not None, "能选出候选")
    if bd is not None and bd["id"] != "cpu":
        chk(not bd.get("virtual"), f"选中的不是虚拟卡（{bd['name']}）")
        gpus = [d for d in devs if d["id"] != "cpu" and not d.get("virtual")]
        if gpus:
            chk(bd["vram_gb"] == max(g["vram_gb"] for g in gpus),
                f"显存最大（{bd['vram_gb']}GB）")
    # 造一组假设备，验证必然跳过虚拟
    fake = [{"id": "dml:0", "device_id": 0, "name": "GameViewer Virtual Display Adapter",
             "vram_gb": 0.0, "kind": "虚拟显示", "virtual": True, "provider": "DmlExecutionProvider",
             "label": "dml:0"},
            {"id": "dml:1", "device_id": 1, "name": "NVIDIA GeForce GTX 1060 6GB",
             "vram_gb": 6.0, "kind": "独显", "virtual": False, "provider": "DmlExecutionProvider",
             "label": "dml:1"},
            {"id": "cpu", "device_id": 0, "name": "CPU", "vram_gb": 0.0, "kind": "处理器",
             "virtual": False, "provider": "CPUExecutionProvider", "label": "cpu"}]
    pick = best_device(fake)
    chk(pick["id"] == "dml:1", f"假设备里选中 dml:1（实际 {pick['id']}）")


def t3_overlay():
    print("③ 标注绘制")
    frame = np.zeros((200, 300, 3), np.uint8)
    dets = [{"kind": "true_shape", "conf": 0.9, "x": 40, "y": 40, "w": 60, "h": 40,
             "cx": 70, "cy": 60},
            {"kind": "false_shape", "conf": 0.8, "x": 150, "y": 120, "w": 50, "h": 40,
             "cx": 175, "cy": 140}]
    out_all = draw_boxes(frame, dets, target=(70, 60))
    chk(out_all is not frame, "返回新帧（不改入参）")
    chk(int(np.abs(out_all.astype(int) - frame.astype(int)).sum()) > 0, "画上了东西")
    chk(int(frame.sum()) == 0, "原始帧未被修改")

    out_nofalse = draw_boxes(frame, dets, target=None, show_false=False)
    # 只看假目标框区域（青色）是否没画
    region = out_nofalse[120:160, 150:200]
    chk(int(region[:, :, 0].max()) == 0 and int(region[:, :, 1].max()) == 0,
        f"关掉假目标框后该区域保持黑（max={int(region.max())}）")
    out_nobox = draw_boxes(frame, dets, target=None, show_boxes=False, show_false=False)
    chk(int(out_nobox.sum()) == 0, "关掉全部识别框后无绘制")


def main():
    for fn in (t1_devices, t2_find, t2b_best_device, t3_overlay):
        fn()
    print()
    if fail:
        print(f"后端/标注验收 FAIL ({len(fail)} 项)")
        return 1
    print("后端/标注验收 PASS（枚举/选择/provider 选项/标注开关）")
    return 0


if __name__ == "__main__":
    sys.exit(main())