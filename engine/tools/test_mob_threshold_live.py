"""回归: 怪物模板"匹配相似度"必须**实时生效**，且不被每怪/每图阈值静默盖掉

对应现象（用户截图）：把阈值调高后，conf=0.38 的框还能框出来 -> 设置不生效。
根因:
  1) 界面改值只回写了 cfg, **没推给运行中的检测器**(它自己存着 threshold)
  2) mob/_thresholds.json 的"每怪阈值"、map.json 的"本图阈值" 会**盖掉**界面值
"""
import os
import sys

import numpy as np

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

OK = []


def chk(cond, msg):
    if cond:
        OK.append(msg)
        print(f"  [OK] {msg}")
    else:
        print(f"  [!!] {msg}")
        raise SystemExit(1)


from vision import moblib                              # noqa: E402
from vision.mimi_mob import MimiMobDetector           # noqa: E402

print("=== 1) 检测器支持热更新阈值 ===")
det = MimiMobDetector("mob/shots/_frames", threshold=0.60, verbose=False)
chk(float(det.threshold) == 0.6, f"初始阈值 {det.threshold}")
det.set_threshold(0.88)
chk(float(det.threshold) == 0.88, f"set_threshold 后 {det.threshold}")

print("=== 2) 每怪阈值默认不再盖界面值 ===")
det.thresholds = {"2230111_石面怪人": 0.30}
det.set_threshold(0.88, clear_overrides=True)
chk(det.thresholds == {}, "调阈值时清掉每怪覆盖（否则 0.30 一直盖着）")
det.apply_cfg({"detect_conf": 0.88, "use_per_mob_thresholds": True})
chk(float(det.threshold) == 0.88, "配置带 use_per_mob_thresholds=true 时阈值照样更新")

print("=== 3) apply_detector_cfg 能穿透 hybrid 包装 ===")


class _FakeYolo:
    conf = 0.25

    def apply_cfg(self, mo):
        self.conf = float(mo.get("yolo_conf", self.conf))


hy = moblib.HybridMobDetector(det, _FakeYolo(), verbose=False)
ok = moblib.apply_detector_cfg(hy, {"detect_conf": 0.93, "yolo_conf": 0.41})
chk(ok, "apply_detector_cfg 返回 True")
chk(float(det.threshold) == 0.93, f"内部 MIMI 阈值 -> {det.threshold}")
chk(float(hy.threshold) == 0.93, f"hybrid.threshold -> {hy.threshold}")
chk(abs(float(hy.yolo.conf) - 0.41) < 1e-6, f"yolo.conf -> {hy.yolo.conf}")

print("=== 3b) YOLO 无名结果(草丛 0.38)必须被门槛挡住 ===")


class _Ym:
    """假 YOLO: 报两个无名单类框 (0.38 / 0.72)"""

    def detect(self, frame):
        return [{"x": 100, "y": 100, "w": 60, "h": 40, "conf": 0.38,
                 "name": "mob"},
                {"x": 400, "y": 300, "w": 60, "h": 40, "conf": 0.72,
                 "name": "mob"}]


_mimi = MimiMobDetector("mob/shots/_frames", threshold=0.8, verbose=False)
_hy = moblib.HybridMobDetector(_mimi, _Ym(), verbose=False, unlabeled_min=0.65)
_saved = _mimi.detect
_mimi.detect = lambda fr: []                      # 让模板一个都不报, 只看 YOLO
try:
    hits = _hy.detect(np.zeros((200, 300, 3), np.uint8))
finally:
    _mimi.detect = _saved
chk(len(hits) == 1 and abs(float(hits[0]["conf"]) - 0.72) < 1e-6,
    f"0.38 被丢弃、0.72 保留 (剩 {len(hits)} 个, conf={[h.get('conf') for h in hits]})")
chk(_hy.unlabeled_dropped >= 1, f"记录丢弃数 {_hy.unlabeled_dropped}")
moblib.apply_detector_cfg(_hy, {"yolo_unlabeled_min": 0.8})
chk(abs(_hy.unlabeled_min - 0.8) < 1e-6, f"热更新门槛 -> {_hy.unlabeled_min}")
_mimi.detect = lambda fr: []
try:
    hits2 = _hy.detect(np.zeros((200, 300, 3), np.uint8))
finally:
    _mimi.detect = _saved
chk(len(hits2) == 0, "门槛调到 0.8 后 0.72 也被丢")
_mimi.close()

print("=== 4) 配置开关存在且默认关闭 ===")
import io
import yaml                                             # noqa: E402
cfg = yaml.safe_load(io.open(os.path.join("config", "farm.yaml"),
                             encoding="utf-8"))
mo = cfg["mob"]
chk(mo.get("use_per_mob_thresholds") is False, "use_per_mob_thresholds=False")
chk(mo.get("use_map_thresholds") is False, "use_map_thresholds=False")
chk(0.05 <= float(mo.get("detect_conf")) <= 0.99,
    f"detect_conf = {mo.get('detect_conf')}")

print("=== 5) make_detector 默认不吃每怪阈值 ===")
src = io.open(os.path.join("vision", "moblib.py"), encoding="utf-8").read()
chk('if bool(mo.get("use_per_mob_thresholds", False)) else {}' in src,
    "make_detector 按开关决定是否加载每怪阈值")
chk("use_map_thresholds" in src, "make_detector 按开关决定是否用本图阈值")

print("=== 6) 界面改值会触发推送 ===")
psrc = io.open(os.path.join("ui", "params.py"), encoding="utf-8").read()
chk("self._mob_live_apply" in psrc, "params.py 有 _mob_live_apply")
chk('_live_cfg("detect_conf"' in psrc, "detect_conf 绑了实时回调")
chk("after(300, self._mob_live_apply)" in psrc or
    "after(\n                        300, self._mob_live_apply)" in psrc,
    "实时回调 300ms 去抖推送")

det.close()
print(f"\nMOB THRESHOLD LIVE TEST PASS ({len(OK)} 项)")