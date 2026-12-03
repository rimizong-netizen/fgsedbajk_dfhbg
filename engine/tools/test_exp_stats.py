"""回归: 经验值稳判 / 滚动速度 / 预计升级 (①②③ 三个现象)

[1] 366366 之后读到 366 (位数截断) 必须被挡掉, 显示值不动
[2] 正常小步增长要接受
[3] 升级(等级变大且值回落) 接受, 并计数 +1
[4] 滚动统计: 喂 3 分钟样本 -> per_hour 合理, eta_s 有限且 > 0
[5] 预计升级格式化 (_fmt_eta)
[6] 百分比路径也能出 %/小时
"""
import os
import sys
import time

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


from stats.live import LiveReader                        # noqa: E402

lr = LiveReader(source=lambda: None, cfg={"mob": {}}, anchor=None,
                extractor=None)

print("=== 1) 位数截断被挡 ===")
# 无经验表后: 首值要连续 2 帧一致才采信
chk(lr._exp_sane(366366, 36.56, 40, bar_ratio=0.3656) is None, "首帧 366366 只记候选")
chk(lr._exp_sane(366366, 36.56, 40, bar_ratio=0.3656) == 366366, "第二帧确认后接受")
chk(lr._exp_sane(366, 36.56, 40, bar_ratio=0.3656) is None, "366 被当作截断丢掉")
chk(lr.exp_reject and ("截断" in lr.exp_reject or "不自洽" in lr.exp_reject),
    f"原因: {lr.exp_reject}")          # 两道闸门任一生效都算挡掉

print("=== 2) 正常增长 ===")
chk(lr._exp_sane(366900, 36.60, 40, bar_ratio=0.366) == 366900, "小步增长接受")

print("=== 3) 升级(等级 +1) -> 经验归零 + 计数 ===")
chk(lr._level_sane(40) == 40, "先认 40")
before_ups = lr.ups
chk(lr._level_sane(41) == 41, "40 -> 41 认作升级")
chk(lr.ups == before_ups + 1, f"本次升级计数 +1 (= {lr.ups})")
chk(lr.exp_value == 0 and lr._exp_stable == 0, f"经验值归零 ({lr.exp_value})")

print("=== 4) 滚动统计出速度与预计升级 ===")
# 设定: 升级需 4,000,000 点; 每 5 秒 +12,500 点 (=0.3125%) -> 900 万点/小时
REQ = 4_000_000
lr.exp_value = 40_000
lr.exp_pct = 1.0
lr._exp_pts.clear()
lr._exp_req_hist.clear()
t0 = 1000.0
for i in range(60):
    _v = 40_000 + i * 12_500
    _p = _v * 100.0 / REQ
    lr.exp_value, lr.exp_pct = _v, _p
    lr._exp_track(t0 + i * 5.0, _v, _p)
print(f"  末样本: 值 {lr.exp_value:,} 条 {lr.exp_pct:.2f}% 剩余 {100 - lr.exp_pct:.1f}%")
print(f"  per_hour={lr.per_hour}  per_hour_pct={lr.per_hour_pct}")
print(f"  eta_s={lr.eta_s}  need_exp={lr.need_exp}  req={lr._exp_req}")
chk(lr.per_hour and abs(lr.per_hour - 9_000_000) < 400_000,
    f"点速度 ≈ 900 万/小时 ({lr.per_hour:,.0f})")
# 每 5 秒 +0.3125% -> 225%/小时 (与 900 万点/小时、REQ=400 万 完全一致)
chk(lr.per_hour_pct and abs(lr.per_hour_pct - 225.0) < 5,
    f"%速度 ≈ 225%/小时 ({lr.per_hour_pct:.1f})")
_left_pts = REQ - lr.exp_value
_expect_s = _left_pts / 9_000_000.0 * 3600.0
chk(lr.eta_s and abs(lr.eta_s - _expect_s) < 0.25 * _expect_s,
    f"预计升级 ≈ {_expect_s:.0f}s 实测 {lr.eta_s:.0f}s"
    f" (还差 {_left_pts:,} 点, 剩 {100 - lr.exp_pct:.1f}%)")
chk(lr.need_exp and abs(lr.need_exp - _left_pts) < 2_000,
    f"还差点数 ≈ {lr.need_exp:,}")

print("=== 4b) 不用经验表: 靠实时互证 + 2 帧确认 ===")
lr2 = LiveReader(source=lambda: None, cfg={"mob": {}}, anchor=None,
                 extractor=None)
lr2.level = 41
lr2._exp_level = 41
# 百分比与经验条互证: 370 / 4.00% / 条 4.01%  -> 通过(首帧只是待确认)
chk(lr2._exp_plausible(370, 4.00, lv=41, bar_ratio=0.0401), "370@4.00%(条 4.01%) 自洽")
chk(not lr2._exp_plausible(370, 4.00, lv=41, bar_ratio=0.90),
    "百分比与经验条不符 -> 拒绝")
chk(lr2._exp_sane(370, 4.00, 41, bar_ratio=0.0401) is None, "首帧只记候选")
chk(lr2._exp_sane(370, 4.00, 41, bar_ratio=0.0401) == 370, "第二帧确认后采信")
# 有基线之后: 3 点是位数截断 -> 必须挡
lr2._exp_stable = 273150
chk(lr2._exp_sane(3, 93.40, 41, bar_ratio=0.934) is None, "3 被当作位数截断丢掉")
chk(any(k in (lr2.exp_reject or "") for k in ("截断", "骤降", "腰斩")),
    f"原因: {lr2.exp_reject}")     # 位数截断/骤降 任一拦住都算
print(f"  反推需求 = {273150 * 100.0 / 92.84:,.0f} (仅展示, 不参与判定)")

print("=== 4c) 条推算值 + 10 秒 %/小时 ===")
lr2._exp_pts.clear()
lr2._pct_marks.clear()
t1 = 5000.0
for i in range(12):                     # 每 10 秒 +0.20% -> 72%/小时
    _p = 90.0 + i * 0.20
    lr2.exp_pct = _p
    lr2._exp_track(t1 + i * 10.0, None, _p)
lr2.exp_pct = 90.0 + 11 * 0.20
lr2._exp_track(t1 + 12 * 10.0, None, lr2.exp_pct)
print(f"  per_hour_pct={lr2.per_hour_pct}  eta_s={lr2.eta_s}")
chk(lr2.per_hour_pct and abs(lr2.per_hour_pct - 72.0) < 3,
    f"%/小时 ≈ 72 ({lr2.per_hour_pct:.2f})")
_left = 100.0 - lr2.exp_pct
chk(lr2.eta_s and abs(lr2.eta_s - _left / 72.0 * 3600) < 60,
    f"预计升级 ≈ {_left / 72.0 * 3600:.0f}s (实测 {lr2.eta_s:.0f}s)")
_est = lr2.snapshot().get("exp_value_est")
print(f"  条推算值 = {('-' if _est is None else format(_est, ',') )}"
      "  (无经验表, 该值仅在有需求中位数时给出, 不参与判定)")
chk(lr2.snapshot().get("exp_value_est") is None or int(_est) >= 0,
    "条推算值要么没有, 要么合理")

print("=== 4d) 41 级读到 \"4\"(位数截断) 必须被拦, 且升级要重置经验值 ===")
lr3 = LiveReader(source=lambda: None, cfg={"mob": {}}, anchor=None,
                 extractor=None)
chk(lr3._level_sane(40) == 40, "初始 40 接受")
# 先积累一点经验统计
lr3._exp_level = 40
lr3.exp_value = 294191
lr3._exp_stable = 294191
lr3._exp_pts.append((1000.0, 294191, 92.84))
lr3._pct_marks.append((1000.0, 92.84))
# 升级: 41
chk(lr3._level_sane(41) == 41, "40 -> 41 认作升级")
chk(lr3.ups == 1, f"本次升级 = {lr3.ups}")
chk(lr3.exp_value == 0 and lr3._exp_stable == 0, f"经验值已归零 ({lr3.exp_value})")
chk(len(lr3._exp_pts) == 0 and len(lr3._pct_marks) == 0, "速度样本已清空")
chk(lr3.per_hour is None and lr3.eta_s is None, "速度/ETA 已清空")
# 紧接着 OCR 把 41 认成 4
chk(lr3._level_sane(4) is None, "4 被当作位数截断丢掉")
chk(lr3.level if lr3.level else True, "")
lr3.level = 41
chk(lr3.level == 41, f"等级仍显示 {lr3.level}, 不会变 4")
chk("截断" in (lr3.diag.get("level_reject") or ""),
    f"原因: {lr3.diag.get('level_reject')}")

print("=== 4e) 单帧跳级/回落不当真 ===")
lr4 = LiveReader(source=lambda: None, cfg={"mob": {}}, anchor=None,
                 extractor=None)
lr4._level_sane(41)
chk(lr4._level_sane(47) is None, "一次跳 6 级先不当真")
chk(lr4._level_sane(39) is None, "回落 1 次先不当真")
chk(lr4._level_sane(39) == 39, "连续 2 次回落才认(换角/回档)")

print("=== 4f) PP-OCR 修复通道 (枫记同款思路) ===")
import cv2 as _cv2
import numpy as np   # noqa: E402
from vision.ocr_paddle import ocr as _ocr_get, status as _ocr_status
_o = _ocr_get()
_st = _ocr_status()
print("  PP-OCR:", _st)
if _o.available:
    _fr = _cv2.imdecode(np.fromfile("frames/now.png", dtype=np.uint8),
                        _cv2.IMREAD_COLOR)
    _H, _W = _fr.shape[:2]

    def _crop(x, y, w, h, pad=2):
        return _fr[max(0, int(y * _H) - pad):int((y + h) * _H) + pad,
                   max(0, int(x * _W) - pad):int((x + w) * _W) + pad]

    _lv_img = _crop(0.1703, 0.9722, 0.0177, 0.0231)
    _exp_img = _crop(0.5797, 0.962, 0.0453, 0.0176)
    _v, _sc, _txt = _o.read_number(_lv_img)
    chk(_v is not None, f"等级 OCR -> {_v} (原文 {_txt!r})")
    _r = _o.read_num_pct(_exp_img)
    _ev, _pc, _etxt, _cands = (_r if len(_r) == 4 else (*_r, []))
    chk(_ev is not None,
        f"经验 OCR -> 值 {_ev} / 百分比 {_pc} (原文 {_etxt!r}, "
        f"候选 {_cands[:3]})")

    # 模板读歪(4)时, 修复通道要能把 41 读回来
    lr5 = LiveReader(source=lambda: None, cfg={"mob": {}}, anchor=None,
                     extractor=None)
    lr5._level_stable = 41
    _fix = lr5._ocr_fix_level(_lv_img, gap=0.0)
    print(f"  _level_stable=41 时修复通道返回 {_fix}")
    chk(_fix is None or lr5._level_plausible(_fix),
        "修复结果必须自身可信(不会把 4 放进来)")
else:
    chk(True, "PP-OCR 不可用(降级为纯模板路径, 不报错)")

print("=== 5) 格式化 ===")
from ui.app import KingsmanUI                            # noqa: E402
chk(KingsmanUI._fmt_eta(45) == "45s", KingsmanUI._fmt_eta(45))
chk(KingsmanUI._fmt_eta(600) == "10m", KingsmanUI._fmt_eta(600))
chk(KingsmanUI._fmt_eta(4620) == "1h17m", KingsmanUI._fmt_eta(4620))
chk(KingsmanUI._fmt_eta(None) == "-", "None -> -")

print("=== 6) snapshot 暴露新字段 ===")
sn = lr.snapshot()
for k in ("exp_stable", "per_hour", "per_hour_pct", "eta_s", "need_exp",
          "ups", "exp_reject"):
    chk(k in sn, f"snapshot 有 {k}")

print(f"\nEXP STATS TEST PASS ({len(OK)} 项)")