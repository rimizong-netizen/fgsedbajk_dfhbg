# -*- coding: utf-8 -*-
"""独立读数器: 当前等级 / 经验条 / 经验值 / (可选)经验速度测量

用户要求 (2026-11-22): 这三个功能**不依赖挂机**, 随时展示;
经验速度单独一个"开始测量"按钮。

实现:
  · LiveReader 自带 1Hz 线程: 取一帧 -> 定位窗口锚点 -> 读经验条 + LV/EXP 数字
  · 帧来源可插拔 (预览的独立采集 / 挂机会话的采集), 都没有就不显示, 不抢设备
  · measure_start()/measure_stop(): 单独一次"经验速度"测量, 与挂机无关
"""
from __future__ import annotations

import os
import threading
import time

try:                       # 金币文本归一化 (12,345 / 12 345 -> 12345)
    from stats.mesos import parse_mesos_text as _parse_mesos_text
except Exception:          # noqa: BLE001 — 缺模块时退化为 int()
    def _parse_mesos_text(t):
        try:
            return int(str(t).replace(",", "").replace(" ", ""))
        except (TypeError, ValueError):
            return None


class LiveReader:
    """1Hz 读 等级/经验条/经验值 (与挂机解耦)"""

    def __init__(self, source, cfg=None, anchor=None, extractor=None):
        """
        source: callable -> frame|None  (调用方决定用哪条采集链)
        anchor/extractor: 复用 farm 那套 (None 则自己建)
        """
        self._src = source
        self.cfg = cfg or {}
        self._stop = threading.Event()
        self._th = None
        self._lock = threading.RLock()
        self.ok = False
        self.level = None
        self.exp_ratio = None
        self.exp_value = None
        self.exp_pct = None
        from collections import deque as _dq2
        self._gold_pts = _dq2(maxlen=720)      # (t, 金币) 用于算 金币/小时
        self.gold_per_hour = None
        self._bar_ratio = None        # 经验条填充率(本帧), 用来和百分比互证
        self.hp = None                # 血条填充率 0~1
        self.mp = None                # 蓝条填充率 0~1
        self.hp_text = ""             # "16557/…" 原文(读到就存)
        self.mp_text = ""
        self.gold = None
        self.t = 0.0
        self.err = ""
        # 经验速度测量
        # 2026-11-25: 滚动统计(不按按钮也出速度) + 经验值稳判
        from collections import deque as _deque
        self._exp_pts = _deque(maxlen=360)     # (t, value, pct)
        self._exp_stable = None                # 最近一次"可信"的经验值
        self._exp_cand = None                  # 首值候选(要连续 2 帧一致)
        self._exp_cand_n = 0
        self._exp_stable_imp = None            # 基线值反推的需求(判基线是否垃圾)
        self._exp_level = None                 # 稳判时的等级(升级了要重置)
        self._exp_req = None                   # 最近推出的"升级所需经验"中位数
        self._req_by_level = {}                # {等级: 该级反推出的需求样本}
        self._level_stable = None               # 最近一次可信等级
        # PP-OCR 修复通道(照枫记: OCR 只做"读不准时的二次判读")
        # 注意: self._ocr 是**数字模板**识别器, PP-OCR 用 _ppocr, 别抢名字
        self._ppocr = None
        self._ppocr_last = [0.0, 0.0]             # [level, exp] 上次修复时间
        self._ppocr_stats = {"try": 0, "hit": 0, "ms": 0.0}
        self._level_low_n = 0                   # (保留字段: 兼容旧引用)
        self._level_cand = None                 # 待确认的等级候选
        self._level_cand_n = 0                  # 候选连续出现次数
        self._exp_reset_pending = False         # 刚升级: 等经验值归零
        self._exp_req_hist = _deque(maxlen=30)
        self._pct_marks = _deque(maxlen=720)   # 每 10 秒一个 (t, %) 采样
        self._pct_rate_10s = None              # 最近 3 个 10 秒窗口的 %/秒 均值
        self.ups = 0                           # 本次会话升级次数
        self.exp_reject = ""                   # 最近一次丢弃原因(诊断用)
        self.per_hour = None                   # 经验点/小时 (滚动)
        self.per_hour_pct = None               # 经验条 %/小时 (滚动)
        self.eta_s = None                      # 预计升级还需秒数
        self.need_exp = None                   # 还差多少点
        self.m_on = False
        self.m_t0 = 0.0
        self.m_v0 = None
        self.m_rate = None          # 每秒经验点数
        self.m_samples = 0
        try:
            if anchor is None:
                from vision.anchor import WindowAnchor
                anchor = WindowAnchor()
        except Exception:  # noqa: BLE001
            anchor = None
        try:
            if extractor is None:
                from vision.extractor import Extractor
                extractor = Extractor()
        except Exception:  # noqa: BLE001
            extractor = None
        self.anchor = anchor
        self.ext = extractor
        self._roi_mtime = 0.0
        self._tpl_mtime = 0.0
        self._no_hud = False
        self._roi_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "config", "rois.yaml")
        self.diag = {}          # 最近一次读失败的证据 (给界面/日志用)
        try:
            from vision import digits
            self._ocr = digits.get_ocr()
        except Exception:  # noqa: BLE001
            self._ocr = None
        # 新版读数器: 白底黑字掩膜 + 连通域 + 多配方投票 (P0)
        self._hr = None
        try:
            from vision.hudread import HudReader
            self._hr = HudReader(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "vision", "digits"))
        except Exception:  # noqa: BLE001
            self._hr = None
        # 自适应 ROI (P2): 读失败自动把框挪到真有字的地方
        self._aroi = {}
        # 准入闸门 + 需求自学习 (P2/P1)
        self._gate = None
        self._req = None
        try:
            from stats.gate import ReadingGate
            from stats.expmath import RequirementEstimator
            self._gate = ReadingGate()
            self._req = RequirementEstimator()
        except Exception:  # noqa: BLE001
            self._gate = None
        # HUD 数字专用读数器 (等宽 1:1 模板): 旧方案, 新方案没模板时兜底
        try:
            from vision.hudread import HudReader
            self._hr = HudReader(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "vision", "digits"))
        except Exception:  # noqa: BLE001
            pass
        try:
            from vision.hudnum import HudNumber
            self._hud = HudNumber(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "vision", "digits"))
        except Exception:  # noqa: BLE001
            self._hud = None

    # ------------------------------------------------------------ 线程
    def start(self):
        if self._th is not None and self._th.is_alive():
            return
        self._stop.clear()
        self._th = threading.Thread(target=self._loop, daemon=True,
                                    name="live-stats")
        self._th.start()

    def stop(self):
        self._stop.set()
        th, self._th = self._th, None
        if th is not None:
            th.join(timeout=1.0)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._once()
            except Exception as e:  # noqa: BLE001
                self.err = repr(e)
            self._stop.wait(1.0)

    def _once(self):
        _c0 = time.thread_time()
        self._reload_readers()
        self._refresh_rois()
        if self._ocr is None or not getattr(self._ocr, "tpl", None):
            try:
                from vision import digits
                self._ocr = digits.get_ocr()
            except Exception:  # noqa: BLE001
                pass
        frame = None
        try:
            frame = self._src()
        except Exception:  # noqa: BLE001
            frame = None
        if frame is None:
            self.ok = False
            self.err = "没有画面 (先开预览/挂机)"
            return
        wx = wy = 0
        try:
            if self.anchor is not None:
                x, y, _w, _h, conf = self.anchor.locate(frame, prev=None)
                if conf is not None and conf < getattr(self.anchor,
                                                       "threshold", 0.6):
                    self.ok = False
                    self.err = "窗口锚点没找到"
                    return
                wx, wy = int(x), int(y)
        except Exception:  # noqa: BLE001
            wx = wy = 0
        # 经验条
        ratio = None
        try:
            if self.ext is not None:
                ratio = self.ext.bar_fill(frame, "exp_bar", wx, wy)
                if ratio is not None and ratio < 0:
                    ratio = None
        except Exception:  # noqa: BLE001
            ratio = None
        self._bar_ratio = ratio
        # 血条 / 蓝条 (开启软件即可读, 不需要挂机)
        hp = mp = None
        try:
            if self.ext is not None:
                hp = self.ext.bar_fill(frame, "hp_bar", wx, wy)
                mp = self.ext.bar_fill(frame, "mp_bar", wx, wy)
                for _n in ("hp", "mp"):
                    _v = locals()[_n]
                    if _v is not None and not (0.0 <= _v <= 1.0):
                        locals()[_n] = None
        except Exception:                          # noqa: BLE001
            hp = mp = None
        if hp is not None and not (0.0 <= hp <= 1.0):
            hp = None
        if mp is not None and not (0.0 <= mp <= 1.0):
            mp = None

        # 等级 / 经验值数字
        lv = ev = pct = gold = None
        try:
            from vision import slots as _slots
            _ratio, _ok = _slots.occlusion(frame,
                                           getattr(self.ext, "rois", {}) or {})
            self.diag["neutral_ratio"] = _ratio
            self.diag["occluded"] = (not _ok) if _ratio is not None else None
        except Exception:  # noqa: BLE001
            pass
        # P3: 画面没变就不重新识别 (最多每 3s 强制一次)
        _skip_ocr = False
        _now = time.monotonic()
        try:
            if self.ext is not None and "exp_text" in (
                    getattr(self.ext, "rois", {}) or {}):
                _x0, _y0, _w0, _h0 = self.ext.roi_px("exp_text", wx, wy)
                _H, _W = frame.shape[:2]
                _probe = frame[max(0, _y0):min(_H, _y0 + max(4, _h0)),
                               max(0, _x0):min(_W, _x0 + max(4, _w0))]
                from vision.framediff import inference_required
                _skip_ocr = not inference_required(
                    getattr(self, "_last_probe", None), _probe,
                    getattr(self, "_last_ocr_at", None), _now,
                    max_interval=3.0)
                self._last_probe = _probe.copy() if _probe.size else None
                if not _skip_ocr:
                    self._last_ocr_at = _now
        except Exception:  # noqa: BLE001
            _skip_ocr = False
        _has_new = bool(getattr(self._hr, "tpl", None))
        _has_hud = bool(getattr(self._hud, "tpl", None))
        _has_dig = bool(self._ocr is not None and self._ocr.coverage() > 0)
        if self.ext is not None and not _skip_ocr:
            for name in ("level_text", "exp_text", "gold_text"):
                try:
                    rois = getattr(self.ext, "rois", {}) or {}
                    if name not in rois:
                        continue
                    _ar = self._aroi.get(name)
                    if _ar is not None:
                        _rx, _ry, _rw, _rh = _ar.rect()
                        _H0, _W0 = frame.shape[:2]
                        x0 = int(round(_rx * _W0)) + int(wx)
                        y0 = int(round(_ry * _H0)) + int(wy)
                        w0 = max(4, int(round(_rw * _W0)))
                        h0 = max(4, int(round(_rh * _H0)))
                    else:
                        x0, y0, w0, h0 = self.ext.roi_px(name, wx, wy)
                    H, W = frame.shape[:2]
                    patch = frame[max(0, y0):min(H, y0 + max(4, h0)),
                                  max(0, x0):min(W, x0 + max(4, w0))]
                    if patch.size == 0:
                        continue
                    if name == "gold_text":
                        # 金币: PP-OCR 能直接读 "1,362,906"(实测 0.80 置信度)
                        _gv = None
                        _eng_g = self._ocr_engine()
                        if _eng_g is not None:
                            try:
                                _n, _sc, _t = _eng_g.read_number(patch)
                                if _n is not None:
                                    _gv = int(_n)
                            except Exception:          # noqa: BLE001
                                _gv = None
                        if _gv is None and _has_new:
                            v, _c, _inf = self._hr.read(patch, "gold_text",
                                                        kind="auto")
                            if v is not None:
                                _g2 = _parse_mesos_text(str(v))
                                if _g2 is not None:
                                    _gv = int(_g2)
                        if _gv is not None and _gv >= 0:
                            gold = _gv
                        continue
                    if name == "level_text":
                        # 新方案 (白底黑字 + 多配方投票) -> 旧方案兜底
                        v = None
                        if _has_new:
                            v, _c, _inf = self._hr.read(patch, "level_text",
                                                        kind="orange")
                        if v is None and _has_hud:
                            v, _c = self._hud.read(patch, "level_text")
                        if v is None and _has_dig:
                            v, _c = self._ocr.read(patch, name="level_text")
                        lv = v
                        _ar = self._aroi.get(name)
                        if _ar is not None:
                            _t = self.t or time.monotonic()
                            if v is None:
                                if _ar.text_rect:
                                    _ar.mark_adaptive_failure(_t)
                                else:
                                    _ar.mark_legacy_failure(_t)
                            else:
                                if _ar.text_rect:
                                    _ar.mark_adaptive_success(_t)
                                else:
                                    _ar.mark_legacy_success(_t)
                            self.diag["aroi_" + name] = _ar.status()
                    else:
                        v = None
                        # 只把**左侧值区**喂给数字识别: 右边是 "[1.14%]", 一起读会把
                        # 值拼成 3705114(这就是"经验值读歪"的机器原因)
                        _wv = patch[:, :max(8, int(patch.shape[1] * 0.62))]
                        if _has_new:
                            v, _p, _c, _inf = self._hr.read_pair(
                                _wv, "exp_text", kind="auto")
                        _ar = self._aroi.get(name)
                        if _ar is not None:
                            _t = self.t or time.monotonic()
                            if v is None:
                                if _ar.text_rect:
                                    _ar.mark_adaptive_failure(_t)
                                else:
                                    _ar.mark_legacy_failure(_t)
                            else:
                                if _ar.text_rect:
                                    _ar.mark_adaptive_success(_t)
                                else:
                                    _ar.mark_legacy_success(_t)
                            self.diag["aroi_" + name] = _ar.status()
                        # **必须在 _ar 之外**: 没建自适应跟踪器时也要赋值
                        ev = v
                        if _p is not None:
                            pct = _p
                        if v is None and _has_hud:
                            v, _c = self._hud.read(_wv, "exp_text")
                            ev = v
                        if pct is None and _has_dig:
                            try:
                                _pp = self.ext.roi_px("exp_pct", wx, wy) \
                                    if "exp_pct" in rois else None
                                _pf = patch
                                if _pp:
                                    _px, _py, _pw, _ph = _pp
                                    _H3, _W3 = frame.shape[:2]
                                    _pf = frame[max(0, _py):min(_H3, _py + max(4, _ph)),
                                               max(0, _px):min(_W3, _px + max(4, _pw))]
                                _f, _fc = self._ocr.read_float(_pf)
                                if _f is not None and 0.0 <= _f <= 100.0:
                                    pct = _f
                            except Exception:  # noqa: BLE001
                                pass
                        # 小数点丢了 -> 用"缺小数点恢复"救一次
                        if pct is None and not _has_new:
                            pass
                except Exception:  # noqa: BLE001
                    continue
        if os.environ.get("KINGSMAN_HUD_DEBUG"):
            print(f"[huddbg] ext={self.ext is not None} "
                  f"rois={len(getattr(self.ext, 'rois', {}) or {})} "
                  f"skip={_skip_ocr} lv={lv} ev={ev} pct={pct} "
                  f"lv_ok={self._level_plausible(lv)} "
                  f"ev_ok={self._exp_plausible(ev, pct)}")
        # ① OCR 优先(照枫记: PP-OCR 是主读数器, 模板只是备份) —— 纯 5~25ms
        if self.ext is not None:
            _eng = self._ocr_engine()
            if _eng is not None:
                try:
                    rois = getattr(self.ext, "rois", {}) or {}
                    H1, W1 = frame.shape[:2]
                    if ("level_text" in rois
                            and (lv is None or not self._level_plausible(lv))):
                        _x, _y, _w, _h = self.ext.roi_px("level_text", wx, wy)
                        _p = frame[max(0, _y):min(H1, _y + max(4, _h)),
                                   max(0, _x):min(W1, _x + max(4, _w))]
                        if _p.size:
                            _v, _sc, _t = _eng.read_number(_p)
                            if _v is not None and self._level_plausible(_v):
                                lv = int(_v)
                                self.diag["by"] = "ocr"
                    if "exp_text" in rois:
                        _x, _y, _w, _h = self.ext.roi_px("exp_text", wx, wy)
                        _p = frame[max(0, _y):min(H1, _y + max(4, _h)),
                                   max(0, _x):min(W1, _x + max(4, _w))]
                        if _p.size:
                            _cands = _eng.read_num_pct(_p)[3]
                            # 候选挑选: 百分比最接近**经验条**(独立读数)的那组
                            _br = None if ratio is None else float(ratio)
                            # 经验条 < 0.5%(1.14% 只有 ~2px) 时它测不准, 不能用来挑候选;
                            # 这时直接用 "%" 锚定出来的第一个候选(实测最可靠)
                            if _br is not None and _br >= 0.005 and _cands:
                                _cands = sorted(
                                    _cands,
                                    key=lambda c: abs(
                                        (float(c[1]) if c[1] else -1) -
                                        _br * 100.0))
                            for _v, _pp in (_cands or []):
                                if (_v is not None
                                        and self._exp_plausible(_v, _pp,
                                                                lv=lv,
                                                                bar_ratio=_br)):
                                    ev = int(_v)
                                    if _pp is not None:
                                        pct = float(_pp)
                                    self.diag["by"] = "ocr"
                                    self._ppocr_stats["hit"] += 1
                                    break
                            self._ppocr_stats["try"] += 1
                except Exception:                  # noqa: BLE001
                    pass

        # PP-OCR 修复(独立于 _skip_ocr): 模板没读到/不可信时二次判读
        if self.ext is not None and (lv is None or ev is None or pct is None
                                     or not self._level_plausible(lv)
                                     or not self._exp_plausible(ev, pct)):
            if os.environ.get("KINGSMAN_HUD_DEBUG"):
                print("[huddbg] >>> 进入 OCR 修复块")
            try:
                rois = getattr(self.ext, "rois", {}) or {}
                H2, W2 = frame.shape[:2]
                if lv is None or not self._level_plausible(lv):
                    if "level_text" in rois:
                        _x, _y, _w, _h = self.ext.roi_px("level_text", wx, wy)
                        _p = frame[max(0, _y):min(H2, _y + max(4, _h)),
                                   max(0, _x):min(W2, _x + max(4, _w))]
                        if _p.size:
                            _fix = self._ocr_fix_level(_p)
                            if _fix is not None:
                                lv = _fix
                if ev is None or pct is None or not self._exp_plausible(ev, pct):
                    if "exp_text" in rois:
                        _x, _y, _w, _h = self.ext.roi_px("exp_text", wx, wy)
                        _p = frame[max(0, _y):min(H2, _y + max(4, _h)),
                                   max(0, _x):min(W2, _x + max(4, _w))]
                        if _p.size:
                            _fx = self._ocr_fix_exp(_p)
                            if _fx is not None:
                                if _fx[0] is not None:
                                    ev = int(_fx[0])
                                if pct is None and _fx[1] is not None:
                                    pct = float(_fx[1])
            except Exception as _e:                # noqa: BLE001
                if os.environ.get("KINGSMAN_HUD_DEBUG"):
                    import traceback
                    print("[huddbg] OCR 修复异常:", repr(_e))
                    traceback.print_exc()

        # 百分比小数丢失的最后一搏: 用经验条比例兜底 (下面 stat 里做)
        _gate_res = None
        if self._gate is not None and lv is not None:
            try:
                _gate_res = self._gate.observe(
                    int(lv), None if ev is None else int(ev),
                    None if pct is None else float(pct) / 100.0,
                    at=self.t or time.monotonic(), conf=0.9)
                self.diag["gate"] = _gate_res.get("status")
                self.diag["gate_reason"] = _gate_res.get("reason")
                if _gate_res.get("status") != "accepted":
                    # 不被准入: 数字仍显示, 但标记"未确认", 不喂速度统计
                    self.diag["unconfirmed"] = True
                else:
                    self.diag.pop("unconfirmed", None)
            except Exception:  # noqa: BLE001
                pass
        if self._req is not None and lv is not None and ev is not None and pct:
            try:
                _req, _st = self._req.observe(int(lv), int(ev),
                                              float(pct) / 100.0,
                                              at=self.t or time.monotonic())
                self.diag["required_exp"] = _req
                self.diag["required_state"] = _st
            except Exception:  # noqa: BLE001
                pass
        self._perf_mark(_c0)
        with self._lock:
            if _skip_ocr:
                self.t = _now
                self.ok = (self.exp_ratio is not None
                           or self.level is not None
                           or self.exp_value is not None)
                if self.ok:
                    self.diag["skipped"] = True
                return
            if ratio is not None:
                self.exp_ratio = float(ratio)
            if lv is not None:
                _ok_lv = self._level_sane(lv)
                if _ok_lv is not None:
                    self.level = int(_ok_lv)
            _by_ocr = (self.diag.get("by") == "ocr")
            if os.environ.get("KINGSMAN_HUD_DEBUG"):
                print(f"[huddbg] 写回: by={self.diag.get('by')} "
                      f"ev={ev} pct={pct} lv={lv} skip={_skip_ocr}")
            if ev is not None and _by_ocr:
                # OCR(PP-OCR) 已用"反推需求"验过自洽 -> 按枫记口径直接采信,
                # 顺手把基线校正过来(模板以前可能把 3705[1.14%] 读成 3705114)
                self.exp_value = int(ev)
                self._exp_stable = int(ev)
                if pct is not None and 0 < float(pct) <= 100:
                    self._exp_stable_imp = int(ev) * 100.0 / float(pct)
                _ok_ev = int(ev)
            elif ev is not None:
                _ok_ev = self._exp_sane(ev, pct, lv, bar_ratio=ratio)
                if _ok_ev is not None:
                    self.exp_value = int(_ok_ev)
                else:
                    # 保留上一次可信值(界面显示不会突然变 366), 并在 diag 里留原因
                    self.diag["exp_reject"] = self.exp_reject
                    self.diag["exp_raw"] = int(ev)
            if pct is not None and 0.0 <= float(pct) <= 100.0:
                self.exp_pct = float(pct)
            if gold is not None:
                self.gold = int(gold)
                try:
                    self._gold_track(self.t, self.gold)
                except Exception:                  # noqa: BLE001
                    pass
            if hp is not None:
                self.hp = float(hp)
            if mp is not None:
                self.mp = float(mp)
            self.t = time.monotonic()
            self.ok = (self.exp_ratio is not None or self.level is not None
                       or self.exp_value is not None)
            if self.ok:
                self.err = ""
                try:
                    self._exp_track(self.t, self.exp_value, self.exp_pct)
                except Exception:                  # noqa: BLE001
                    pass
            elif getattr(self, "_no_hud", False):
                self.err = "数字未标定（点「✎ 重框区域并标定」）"
            else:
                self.err = "没读到（检查 ROI / 是不是改了 UI 缩放）"
            # 经验速度测量 (只吃"被准入"的经验值, 防止读错当真的)
            _unconfirmed = bool(self.diag.get("unconfirmed"))
            if self.m_on and self.exp_value is not None and not _unconfirmed:
                if self.m_v0 is None:
                    self.m_v0 = self.exp_value
                    self.m_t0 = self.t
                    self.m_samples = 0
                else:
                    dt = self.t - self.m_t0
                    if dt > 1.0:
                        self.m_samples += 1
                        d = self.exp_value - self.m_v0
                        if d >= 0:
                            self.m_rate = d / dt
                        else:          # 升级了: 统计周期重开
                            self.m_v0 = self.exp_value
                            self.m_t0 = self.t
                            self.m_samples = 0

    def _tpl_dir(self):
        return os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "vision", "digits")

    def _reload_readers(self, force=False):
        """标定会写模板文件 (_hud2.json / 字符目录): 变了就重载, 否则一直用旧模板

        `_no_reload=True` 时完全跳过 (测试/界面自己注入读数器时用)。
        """
        if getattr(self, "_no_reload", False):
            return False
        root = self._tpl_dir()
        stamps = []
        for f in (os.path.join(root, "_hud2.json"),
                  os.path.join(root, "digits.json"),
                  os.path.join(root, "_hud.json"), root):
            try:
                stamps.append(os.path.getmtime(f))
            except Exception:  # noqa: BLE001
                continue
        m = max(stamps) if stamps else 0.0
        if not force and m <= self._tpl_mtime:
            return False
        self._tpl_mtime = m
        try:
            from vision.hudread import HudReader
            self._hr = HudReader(root)
        except Exception:  # noqa: BLE001
            pass
        try:
            from vision.hudnum import HudNumber
            self._hud = HudNumber(root)
        except Exception:  # noqa: BLE001
            pass
        try:
            from vision import digits
            digits.reload_ocr()
            self._ocr = digits.get_ocr()
        except Exception:  # noqa: BLE001
            pass
        self.diag["templates_reloaded"] = True
        return True

    def reload_readers(self, force=True):
        """给界面用: 标定完成后立刻让读数器换新模板"""
        return self._reload_readers(force=force)

    def _fill_slots(self):
        """彩条在 -> 等级/经验区的槽位自动补 (P0-1: 用户只框一次)

        rois.yaml 里缺 level_text/exp_text, 或者它们和锚点推导差太远时, 用推导值。
        """
        try:
            from vision import slots as _slots
            rois = getattr(self.ext, "rois", None)
            if not rois:
                return
            derived = _slots.derive(rois)
            if not derived:
                return
            changed = []
            for name in ("level_text", "exp_text", "exp_pct"):
                cur = rois.get(name)
                want = derived.get(name)
                if not want:
                    continue
                if not cur:
                    rois[name] = dict(want)
                    changed.append(name)
                    continue
                try:
                    _d = max(abs(float(cur[k]) - float(want[k]))
                             for k in ("x", "y", "w", "h"))
                except Exception:  # noqa: BLE001
                    _d = 99
                # **不覆盖用户框好的 ROI** (只补缺失的); 差太多只记诊断
                if _d > 0.05:
                    self.diag.setdefault("slot_mismatch", []).append(
                        (name, round(_d, 4)))
            if changed:
                self.diag["slots_filled"] = changed
            try:
                # P2: 中性底闸门 (槽位被彩底/遮挡铺满时提示, 不硬拒)
                self.diag["occlusion"] = None
            except Exception:  # noqa: BLE001
                pass
            try:
                from vision.adaptive_roi import AdaptiveRoi
                for _name in ("level_text", "exp_text"):
                    _r = rois.get(_name)
                    if not _r:
                        continue
                    _box = (float(_r["x"]), float(_r["y"]),
                            float(_r["w"]), float(_r["h"]))
                    _cur = self._aroi.get(_name)
                    if _cur is None:
                        self._aroi[_name] = AdaptiveRoi(_name, _box)
                    elif _cur.search != _box:
                        self._aroi[_name] = AdaptiveRoi(_name, _box)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

    def _perf_mark(self, c0):
        try:
            from core.perfprobe import perf
            perf.add("live", time.thread_time() - c0)
        except Exception:  # noqa: BLE001
            pass

    def _refresh_rois(self):
        """rois.yaml 被标定改过 -> Extractor 的 roi 要重读 (它只在构造时读一次)"""
        try:
            _m = os.path.getmtime(self._roi_path)
        except Exception:  # noqa: BLE001
            return
        if _m <= getattr(self, "_roi_mtime", 0.0):
            return
        self._roi_mtime = _m
        try:
            from vision.extractor import Extractor
            self.ext = Extractor()
            self._fill_slots()
        except Exception:  # noqa: BLE001
            pass
        try:
            from vision.hudnum import HudNumber
            self._hud = HudNumber(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "vision", "digits"))
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _req_min(level):        # 兼容旧调用: 不再做任何"经验表"假设
        return 0

    def _level_plausible(self, v):
        """不改状态的预判: 这个等级读数像不像真的"""
        if v is None:
            return False
        try:
            v = int(v)
        except (TypeError, ValueError):
            return False
        if not (1 <= v <= 275):
            return False
        last = self._level_stable
        if last is None:
            return True
        if v == last or v == last + 1:
            return True
        _sn, _sl = str(v), str(last)
        if len(_sn) < len(_sl) and _sl.startswith(_sn):
            return False                          # 41 -> 4
        return False                              # 其它变化都要"连续 2 帧"确认

    def _exp_plausible(self, v, pct=None, lv=None, bar_ratio=None):
        """经验值是否可信 —— **只看实时数据, 不查任何经验表**

        判据(全部来自当前画面):
          1) 是整数, 且 >= 0
          2) 若同时读到百分比: 0 <= pct <= 100
          3) 百分比要与**经验条填充率**对得上(两条独立读数互证, 容差 6%)
          4) 与上一次可信值比: 不允许是它的"位数截断"(370 vs 3705), 骤降 >50% 除非升级
        没有经验表、没有需求下限、没有"反推需求"。
        """
        if v is None:
            return False
        try:
            v = int(v)
        except (TypeError, ValueError):
            return False
        if v < 0:
            return False
        if pct is not None:
            try:
                pct = float(pct)
            except (TypeError, ValueError):
                pct = None
        if pct is not None and not (0.0 <= pct <= 100.0):
            return False
        # 与经验条互证(最强的一条: 条是独立测出来的)
        if pct is not None and bar_ratio is not None:
            try:
                _br = float(bar_ratio) * 100.0
            except (TypeError, ValueError):
                _br = None
            # 经验条 < 0.5% 时像素太少(1.14% 只有 ~2px), 不作为判据
            if _br is not None and _br >= 0.5 and abs(_br - pct) > 6.0:
                return False
        last = self._exp_stable
        if last is None:
            return True
        if v == last:
            return True
        _sn, _sl = str(v), str(last)
        if len(_sn) < len(_sl) and (_sl.startswith(_sn) or _sl.endswith(_sn)):
            return False                    # 位数截断
        if v < last * 0.5 and not (lv is not None and self._exp_level is not None
                                   and int(lv) > int(self._exp_level)):
            return False                    # 腰斩(除非升级)
        return True

    def _ocr_engine(self):
        """懒加载 PP-OCR(不可用/没装都不影响主流程)"""
        if self._ppocr is None:
            try:
                from vision.ocr_paddle import ocr as _get
                self._ppocr = _get()
                self.diag["ocr_engine"] = bool(
                    getattr(self._ppocr, "available", False))
                if os.environ.get("KINGSMAN_HUD_DEBUG"):
                    print(f"[huddbg] ocr engine avail="
                          f"{self.diag['ocr_engine']} "
                          f"err={getattr(self._ppocr, 'err', '')!r}")
            except Exception as e:                 # noqa: BLE001
                self.diag["ocr_engine"] = False
                self.diag["ocr_err"] = repr(e)[:100]
                if os.environ.get("KINGSMAN_HUD_DEBUG"):
                    import traceback
                    print("[huddbg] OCR 引擎加载失败:", repr(e))
                    traceback.print_exc()
        return (self._ppocr
                if getattr(self._ppocr, "available", False) else None)

    def _ocr_fix_level(self, patch, gap=1.5):
        eng = self._ocr_engine()
        if eng is None:
            return None
        now = time.monotonic()
        if now - self._ppocr_last[0] < gap:
            return None
        self._ppocr_last[0] = now
        t0 = time.monotonic()
        try:
            v, _sc, _txt = eng.read_number(patch)
        except Exception:                          # noqa: BLE001
            return None
        self._ppocr_stats["try"] += 1
        self._ppocr_stats["ms"] += (time.monotonic() - t0) * 1000.0
        if v is not None and self._level_plausible(v):
            self._ppocr_stats["hit"] += 1
            self.diag["ocr_level_fix"] = int(v)
            return int(v)
        return None

    def _ocr_fix_exp(self, patch, gap=1.5):
        eng = self._ocr_engine()
        if eng is None:
            return None
        now = time.monotonic()
        if now - self._ppocr_last[1] < gap:
            return None
        self._ppocr_last[1] = now
        t0 = time.monotonic()
        try:
            val, pct, _txt, cands = eng.read_num_pct(patch)
        except TypeError:
            try:
                val, pct, _txt = eng.read_num_pct(patch)
                cands = [(val, pct)]
            except Exception:                      # noqa: BLE001
                return None
        except Exception:                          # noqa: BLE001
            return None
        self._ppocr_stats["try"] += 1
        self._ppocr_stats["ms"] += (time.monotonic() - t0) * 1000.0
        # 候选里挑"反推需求自洽"的那一组(值与百分比的边界歧义就靠这个解开)
        best = None
        for v, p in (cands or []):
            if self._exp_plausible(v, p, bar_ratio=self._bar_ratio):
                best = (v, p)
                break
        if best is None and cands:
            best = cands[0]
        if best is not None and best[0] is not None and self._exp_plausible(
                best[0], best[1], bar_ratio=self._bar_ratio):
            self._ppocr_stats["hit"] += 1
            self.diag["ocr_exp_fix"] = {"value": int(best[0]), "pct": best[1]}
            return int(best[0]), best[1]
        return None

    def _level_sane(self, v):
        """等级稳判: 挡掉位数截断(41 -> 4)与无端跳变, 认升级并重置经验统计"""
        if v is None:
            return None
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        if not (1 <= v <= 275):
            return None
        last = self._level_stable
        if last is None:
            self._level_stable = v
            return v
        if v == last:
            self._level_low_n = 0
            return v
        _sn, _sl = str(v), str(last)
        if len(_sn) < len(_sl) and _sl.startswith(_sn):
            # 41 -> 4 : 明显是位数截断
            self.diag["level_reject"] = f"位数截断 {last} -> {v}"
            return None
        # 刚好 +1: 就是升级, 立刻认(经验要马上归零)
        if v == last + 1:
            self._level_stable = v
            self._level_cand = None
            self._level_cand_n = 0
            self._on_level_up(v)
            return v
        # 其它变化: 必须是"同一个候选值连续 2 帧"才认(单帧跳级/回落都不当真)
        if self._level_cand != v:
            self._level_cand = v
            self._level_cand_n = 0
        self._level_cand_n += 1
        if v > last:
            _why = f"跳级 {last} -> {v}"
        else:
            _why = f"回落 {last} -> {v}"
        if self._level_cand_n < 2:
            self.diag["level_reject"] = _why
            return None
        self._level_stable = v
        self._level_cand = None
        self._level_cand_n = 0
        if v > last:
            self._on_level_up(v)
        else:
            self.diag["level_settled"] = _why
        return v

    def _on_level_up(self, new_lv):
        """升级了: 经验归零, 速度/ETA/样本全部重开(需求按新等级算)"""
        self.ups = int(self.ups or 0) + 1
        self.exp_value = 0
        self._exp_stable = 0
        self._exp_pts.clear()
        self._pct_marks.clear()
        self._pct_rate_10s = None
        self.per_hour = None
        self.per_hour_pct = None
        self.eta_s = None
        self.need_exp = None
        self._exp_req = None
        self._exp_req_hist.clear()
        self._exp_level = int(new_lv)
        self._exp_reset_pending = True
        self.diag["level_up"] = int(new_lv)
        self.diag["level_up_t"] = self.t or time.monotonic()

    def _gold_track(self, t, v):
        """金币速度(点/小时): 与经验同一套算法 —— 值增量最小二乘"""
        self._gold_pts.append((t, float(v)))
        pts = [(x[0], x[1]) for x in self._gold_pts if t - x[0] <= 3600.0]
        if len(pts) < 3 or (pts[-1][0] - pts[0][0]) < 30.0:
            return
        n = float(len(pts))
        mt = sum(x[0] for x in pts) / n
        mv = sum(x[1] for x in pts) / n
        den = sum((x[0] - mt) ** 2 for x in pts)
        if den <= 1e-6:
            return
        k = sum((x[0] - mt) * (x[1] - mv) for x in pts) / den
        if k >= 0:
            self.gold_per_hour = k * 3600.0

    # ------------------------------------------------- 经验值稳判 / 速度
    def _exp_sane(self, v, pct=None, lv=None, bar_ratio=None):
        """经验值准入 —— 完全基于实时读数(见 _exp_plausible 的注释)"""
        self.exp_reject = ""
        if v is None:
            return None
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        if v < 0:
            return None
        last = self._exp_stable
        if last is None:
            # 首值: 同一读数连续出现 2 次才采信(实时防抖, 不用经验表)
            if self._exp_cand == v:
                self._exp_cand_n += 1
            else:
                self._exp_cand = v
                self._exp_cand_n = 1
            if self._exp_cand_n < 2:
                self.exp_reject = f"首值 {v} 等第二帧确认"
                return None
        lv_up = (lv is not None and self._exp_level is not None
                 and int(lv) > int(self._exp_level))
        if self._exp_plausible(v, pct, lv=lv, bar_ratio=bar_ratio):
            if last is None:
                self._exp_level = None if lv is None else int(lv)
            elif lv is not None:
                self._exp_level = int(lv)
            self._exp_stable = v
            return v
        # 给面板一个能看懂的拒绝原因(不再提"需求")
        reasons = []
        if pct is not None and bar_ratio is not None:
            try:
                if abs(float(bar_ratio) * 100.0 - float(pct)) > 6.0:
                    reasons.append(f"百分比 {float(pct):.2f}% 与经验条 "
                                   f"{float(bar_ratio) * 100:.2f}% 不符")
            except (TypeError, ValueError):
                pass
        if last is not None:
            _sn, _sl = str(v), str(last)
            if len(_sn) < len(_sl) and (_sl.startswith(_sn) or _sl.endswith(_sn)):
                reasons.append(f"位数截断 {last} -> {v}")
            elif v < last * 0.5 and not lv_up:
                reasons.append(f"骤降 {last} -> {v}")
        self.exp_reject = "; ".join(reasons) or f"读数 {v} 不可信"
        try:
            import time as _t
            if _t.monotonic() - getattr(self, "_bad_dump_t", 0.0) > 30.0:
                import cv2 as _cv
                import numpy as _np
                fr = self._src()
                if fr is not None and self.ext is not None:
                    _x, _y, _w, _h = self.ext.roi_px("exp_text", 0, 0)
                    _c = fr[max(0, _y - 3):_y + _h + 3,
                            max(0, _x - 3):_x + _w + 3]
                    if _c.size:
                        self._bad_dump_t = _t.monotonic()
                        import os as _os
                        _os.makedirs("frames", exist_ok=True)
                        _p = _os.path.abspath("frames/hud_bad_exp.png")
                        _cv.imwrite(_p, _c)
                        self.diag["bad_dump"] = _p
        except Exception:                          # noqa: BLE001
            pass
        return None

    def _exp_track(self, t, v, pct):
        """滚动统计: 速度(点/小时 与 %/小时) + 预计升级"""
        if v is not None:
            self._exp_pts.append((t, float(v),
                                  None if pct is None else float(pct)))
            if pct is not None and v > 0 and 0 < pct <= 100:
                _implied = v * 100.0 / float(pct)
                _lvk = self._exp_level if self._exp_level is not None else -1
                _bucket = self._req_by_level.setdefault(_lvk, [])
                _ok = True
                if self._exp_req:
                    _ok = (self._exp_req * 0.25 <= _implied
                           <= self._exp_req * 4.0)
                if _ok:
                    _bucket.append(_implied)
                    del _bucket[:-12]
                    if len(_bucket) >= 3:
                        _xs = sorted(_bucket)
                        self._exp_req = _xs[len(_xs) // 2]
        elif pct is not None:
            self._exp_pts.append((t, None, float(pct)))
        # ---- 用户口径: 每 10 秒按"经验条百分比增长速度"算一次 ----
        if pct is not None and 0.0 <= float(pct) <= 100.0:
            _pm = self._pct_marks
            if not _pm or (t - _pm[-1][0]) >= 10.0:
                if _pm and float(pct) + 1e-9 < _pm[-1][1]:
                    pass                    # 升级回落: 只记点, 别拿它算速率
                _pm.append((t, float(pct)))
            self._pct_rate_10s = None
            if len(_pm) >= 2:
                _dts = []
                for i in range(1, len(_pm)):
                    _dt = _pm[i][0] - _pm[i - 1][0]
                    _dp = _pm[i][1] - _pm[i - 1][1]
                    if _dt >= 5.0 and _dp >= 0:
                        _dts.append(_dp / _dt)
                if _dts:
                    _use = _dts[-3:]        # 最近 3 个 10 秒窗口
                    self._pct_rate_10s = sum(_use) / len(_use)
                    self.per_hour_pct = self._pct_rate_10s * 3600.0
                    if self.per_hour_pct > 1e-6:
                        _mark_pct = self.exp_pct if self.exp_pct is not None \
                            else float(pct)
                        self.eta_s = (max(0.0, 100.0 - float(_mark_pct))
                                      / self.per_hour_pct * 3600.0)
        pts = [x for x in self._exp_pts if t - x[0] <= 1800.0]
        if len(pts) < 2:
            return
        span = pts[-1][0] - pts[0][0]
        if span < 20.0:            # 少于 20 秒不出速度(噪声太大)
            return
        # 点速率: 只用"有值"的样本, 线性拟合更抗抖动
        vp = [(x[0], x[1]) for x in pts if x[1] is not None]
        if len(vp) >= 3 and (vp[-1][0] - vp[0][0]) >= 30.0:
            n = float(len(vp))
            mt = sum(p[0] for p in vp) / n
            mv = sum(p[1] for p in vp) / n
            den = sum((p[0] - mt) ** 2 for p in vp)
            if den > 1e-6:
                k = sum((p[0] - mt) * (p[1] - mv) for p in vp) / den
                if k >= 0:
                    self.per_hour = k * 3600.0
        # %速率
        pp = [(x[0], x[2]) for x in pts if x[2] is not None]
        if len(pp) >= 3 and (pp[-1][0] - pp[0][0]) >= 30.0:
            n = float(len(pp))
            mt = sum(p[0] for p in pp) / n
            mp = sum(p[1] for p in pp) / n
            den = sum((p[0] - mt) ** 2 for p in pp)
            if den > 1e-6:
                k = sum((p[0] - mt) * (p[1] - mp) for p in pp) / den
                if k >= 0:
                    self.per_hour_pct = k * 3600.0
        # 点数速度: 若从"值增量"算不出来, 用"百分比速度 × 本级需求"换算
        # (需求 = 值÷百分比, 完全来自实时读数, 不查任何表)
        if (self.per_hour is None and self.per_hour_pct
                and self._exp_req):
            self.per_hour = self.per_hour_pct / 100.0 * self._exp_req

        # 预计升级: 优先用 %(不依赖等级需求表)
        self.eta_s = None
        self.need_exp = None
        if self.per_hour_pct and self.exp_pct is not None \
                and self.per_hour_pct > 1e-6:
            _left = max(0.0, 100.0 - float(self.exp_pct))
            self.eta_s = _left / self.per_hour_pct * 3600.0
        _cur_v = None
        for _x in reversed(pts):
            if _x[1] is not None:
                _cur_v = _x[1]
                break
        if _cur_v is None:
            _cur_v = self._exp_stable
        if self._exp_req and _cur_v is not None:
            self.need_exp = max(0, int(round(self._exp_req - _cur_v)))
            if self.eta_s is None and self.per_hour and self.per_hour > 1e-6:
                self.eta_s = self.need_exp / self.per_hour * 3600.0

    # ------------------------------------------------------------ 查询
    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            return {
                "ok": self.ok,
                "level": self.level,
                "exp_ratio": self.exp_ratio,
                "exp_value": self.exp_value,
                "exp_pct": self.exp_pct,
                "gold": self.gold,
                "gold_per_hour": self.gold_per_hour,
                "hp": self.hp,
                "mp": self.mp,
                "gold_roi": bool(self.ext is not None
                                 and "gold_text" in (getattr(self.ext, "rois", {}) or {})),
                "age_s": (now - self.t) if self.t else None,
                "err": self.err,
                "measuring": self.m_on,
                "measure_s": (now - self.m_t0) if (self.m_on and self.m_t0)
                else 0.0,
                "measure_rate": self.m_rate,
                "measure_per_hour": (self.m_rate * 3600.0
                                     if self.m_rate else None),
                "measure_samples": self.m_samples,
                # 2026-11-25: 滚动速度/预计升级 (不按"测量"也有)
                "exp_stable": self._exp_stable,
                "exp_reject": self.exp_reject,
                "per_hour": self.per_hour,
                "per_hour_pct": self.per_hour_pct,
                "eta_s": self.eta_s,
                "need_exp": self.need_exp,
                "req_exp": self._exp_req,
                # 经验值读不出来时用"需求×百分比"给一个估算值(界面显示 ≈)
                "exp_value_est": (int(round(self._exp_req * float(self.exp_pct)
                                            / 100.0))
                                  if (self._exp_req and self.exp_pct is not None
                                      and 0 < float(self.exp_pct) <= 100)
                                  else None),
                "rate_pct_10s": getattr(self, "_pct_rate_10s", None),
                "ocr": dict(self._ppocr_stats),
                "ups": self.ups,
            }

    def measure_start(self):
        with self._lock:
            self.m_on = True
            self.m_t0 = 0.0
            self.m_v0 = None
            self.m_rate = None
            self.m_samples = 0

    def measure_stop(self):
        with self._lock:
            self.m_on = False
            self.m_rate = None
            self.m_samples = 0
            self.m_v0 = None
            self.m_t0 = 0.0