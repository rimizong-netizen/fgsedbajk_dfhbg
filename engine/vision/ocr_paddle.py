"""PaddleOCR(PP-OCR) 文本识别 —— 照「枫记」的做法, 但只当**修复通道**用

为什么不是每帧都跑:
  · 枫记用 WASM 版 PaddleOCR 读 HUD, 每帧都要 OCR(它们没有更快的模板路径)
  · 我们已有"数字模板"快路径(5~15ms), 绝大多数帧是对的
  · PP-OCR 纯 CPU 一次 5~25ms(去掉检测只用识别 rec), 偶尔 100ms+,
    所以只在**模板读失败 / 被稳判闸门拒绝**时才调用(节流 1.5s)

模型: rapidocr_onnxruntime 自带 ch_PP-OCRv3 rec (10.2 MB) + det (2.32 MB)
      默认关掉 det(我们已经在 HUD 框里, 只有一行字) -> 5~25ms

接口:
    ocr = TextOCR()
    if ocr.available:
        r = ocr.read_number(patch)          # -> int | None
        r = ocr.read_num_pct(patch)         # -> (value|None, pct|None, text)
        r = ocr.read_text(patch)            # -> (text, score)
"""
from __future__ import annotations

import os
import threading
import time

import cv2
import numpy as np

_LOCK = threading.RLock()
_ENG = None
_ENG_FAIL = ""
_LAST_USE = 0.0
_MIN_GAP = 0.0            # 每次调用至少间隔(秒), 由调用方节流


def _make_engine():
    """建 PP-OCR 识别器(只 rec, 关 det/cls)"""
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(use_text_det=False, use_angle_cls=False, text_score=0.2)


def _variants(patch):
    """给识别器几种预处理: 不同 HUD 颜色/底色的最佳配方不一样"""
    if patch is None or patch.size == 0:
        return {}
    g = patch if patch.ndim == 2 else cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    out = {}
    out["gray1"] = g
    for k in (2, 3):
        up = cv2.resize(g, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        out[f"gray{k}"] = up
        _, b = cv2.threshold(up, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        out[f"otsu{k}"] = b
        out[f"inv{k}"] = 255 - b
    return {k: (v if v.ndim == 3 else cv2.cvtColor(v, cv2.COLOR_GRAY2BGR))
            for k, v in out.items()}


class TextOCR:
    """PP-OCR 单行识别(懒加载, 线程安全, 失败即降级为不可用)"""

    def __init__(self, order=("otsu3", "gray1", "gray2", "otsu2", "inv2")):
        self.order = tuple(order)
        self.available = False
        self.err = ""
        self._init()

    def _init(self):
        global _ENG, _ENG_FAIL
        with _LOCK:
            if _ENG is not None:
                self.available = True
                return
            if _ENG_FAIL:
                self.err = _ENG_FAIL
                return
            try:
                t0 = time.monotonic()
                _ENG = _make_engine()
                self.available = True
                self.init_ms = (time.monotonic() - t0) * 1000.0
            except Exception as e:                 # noqa: BLE001
                _ENG_FAIL = repr(e)[:160]
                self.err = _ENG_FAIL

    # ------------------------------------------------------------ 底层
    def _run(self, img):
        global _ENG
        try:
            with _LOCK:
                res = _ENG(img)
        except Exception as e:                     # noqa: BLE001
            self.err = repr(e)[:120]
            return None, 0.0
        if not res or not res[0]:
            return None, 0.0
        texts = [str(x[1]) for x in res[0] if len(x) > 1]
        scores = [float(x[2]) for x in res[0] if len(x) > 2]
        if not texts:
            return None, 0.0
        return " ".join(texts), (max(scores) if scores else 0.0)

    def read_text(self, patch, order=None):
        """返回 (text, score); 读不到 -> (None, 0.0)"""
        if not self.available:
            return None, 0.0
        vs = _variants(patch)
        best = (None, 0.0)
        best_has_pct = False
        for tag in (order or self.order):
            img = vs.get(tag)
            if img is None:
                continue
            txt, sc = self._run(img)
            if not txt:
                continue
            has_pct = ("%" in txt) or ("％" in txt)
            # ① 带 % 且够可信: 直接采用(百分比是这里最不易歧义的信息)
            if has_pct and sc >= 0.60:
                return txt, sc
            # ② 带 % 但分低: 记下来(优先于"分高但没 %"的)
            if has_pct and not best_has_pct:
                best, best_has_pct = (txt, sc), True
            elif not best_has_pct and sc > best[1]:
                best = (txt, sc)
        return best

    # ------------------------------------------------------------ 语义
    def read_number(self, patch, order=("gray1", "gray2", "otsu2", "otsu3", "inv2")):
        txt, sc = self.read_text(patch, order=order)
        if not txt:
            return None, 0.0, ""
        digits = "".join(ch for ch in txt if ch.isdigit())
        if not digits or len(digits) > 12:
            return None, sc, txt
        try:
            return int(digits), sc, txt
        except ValueError:
            return None, sc, txt

    def read_num_pct(self, patch):
        """经验那种 "值[百分比%]" -> (value|None, pct|None, text, 候选表)

        实测(真机 1920x1080 HUD):
            PP-OCR 读成 "3705[1.14岁]"   ← "%" 被认成汉字"岁", 且 "[" 可能吞掉
        所以:
          · 找到"小数点"(前后都是数字)的位置, 小数点**之前的所有数字**合起来当整数串
          · 再枚举切分: 前 k 位 = 值, 其余 + 小数 = 百分比(必须 <=100)
          · 由调用方用"反推需求"挑自洽的那一组
        """
        txt, sc = self.read_text(patch, order=("otsu3", "otsu2", "inv3", "gray2", "gray1"))
        if not txt:
            return None, None, "", []
        import re as _re
        cands = []
        # ① 最可靠: 用 "%"(或误认的'岁/％')前面的那个小数当百分比,
        #    它前面的数字串就是经验值 —— 实测 '3705[1.14%]' 这样切 100% 正确
        mp = _re.search(r"(\d{1,3})[.,](\d{1,3})\s*[%％岁]?", txt)
        if mp and ("%" in txt or "％" in txt):
            _pref = _re.sub(r"\D", "", txt[:mp.start()])
            try:
                _p = float(f"{mp.group(1)}.{mp.group(2)}")
            except ValueError:
                _p = None
            if _p is not None and 0.0 < _p <= 100.0 and _pref:
                cands.append((int(_pref[-9:]), _p))
        # 找到小数: 数字 . 1~3位数字(后面允许杂字, 例如 '岁]' / '%]')
        m = _re.search(r"(\d{1,3})[.,](\d{1,3})(?![0-9])", txt)
        if m:
            dec = m.group(2)
            allint = _re.sub(r"\D", "", txt[:m.start()]) + m.group(1)
            for s_ in range(1, len(allint) + 1):
                try:
                    v = int(allint[:s_])
                    p_ = float(f"{allint[s_:] or '0'}.{dec}")
                except ValueError:
                    continue
                if 0.0 < p_ <= 100.0:
                    cands.append((v, p_))
        if not cands:
            digs = _re.sub(r"\D", "", txt.split("%")[0])
            if digs and len(digs) <= 9:
                cands = [(int(digs), None)]
        if not cands:
            m3 = _re.search(r"(\d{1,3}[.,]\d{1,3})", txt)
            if m3:
                try:
                    cands = [(None, float(m3.group(1).replace(",", ".")))]
                except ValueError:
                    cands = []
        val, pct = (cands[0] if cands else (None, None))
        return val, pct, txt, cands


def _looks_metric(text):
    s = text.strip()
    if "%" in s:
        return True
    return sum(ch.isdigit() for ch in s) >= 2


_SINGLETON = None


def ocr():
    """进程内单例(懒加载; 不可用返回对象但 available=False)"""
    global _SINGLETON
    if _SINGLETON is None:
        _SINGLETON = TextOCR()
    return _SINGLETON


def status():
    o = ocr()
    return {"available": bool(o.available), "err": o.err,
            "init_ms": round(getattr(o, "init_ms", 0.0), 1)}

# ------------------------------------------------------------------ 自检
def selftest(path):
    """命令行自检: 打包后的 exe 里 PP-OCR 到底能不能用 / 认得对不对

      KINGSMAN_OCR_SELFTEST=<图片路径> 启动 -> 打印识别结果后退出
      · 大图(>=800 宽): 当作完整游戏帧, 按 config/rois.yaml 的 ROI 裁切
      · 小图: 当作"经验区"裁剪图, 直接读值/百分比
    """
    import sys as _sys

    import cv2 as _cv
    _lines = []

    def _p(msg):
        print(msg)
        _lines.append(str(msg))
        try:
            import os as _o
            _o.makedirs("frames", exist_ok=True)
            with open(_o.path.join("frames", "ocr_selftest.txt"), "w",
                      encoding="utf-8") as _f:
                _f.write("\n".join(_lines))
        except Exception:                          # noqa: BLE001
            pass

    _p(f"[selftest] 图片: {path}")
    img = _cv.imdecode(np.fromfile(path, dtype=np.uint8), _cv.IMREAD_COLOR)
    if img is None:
        print("[selftest] 读不出图片")
        return 2
    _p(f"[selftest] 尺寸: {img.shape[1]}x{img.shape[0]}")
    st = status()
    _p(f"[selftest] PP-OCR: {st}")
    o = ocr()
    if not o.available:
        _p("[selftest] FAIL: PP-OCR 不可用 -> 打包缺模型/依赖")
        return 3
    if img.shape[1] < 800:
        r = o.read_num_pct(img)
        _p(f"[selftest] 经验区 -> 值={r[0]} 百分比={r[1]} 原文={r[2]!r} "
       f"候选={r[3][:4]}")
        return 0
    import io as _io
    import yaml as _y
    cfg_p = "config/rois.yaml"
    try:
        rois = _y.safe_load(_io.open(cfg_p, encoding="utf-8"))["rois"]
    except Exception as e:                        # noqa: BLE001
        _p(f"[selftest] 读不到 {cfg_p}: {e!r}")
        return 4
    H, W = img.shape[:2]
    for name in ("level_text", "exp_text", "gold_text"):
        r = rois.get(name)
        if not r:
            continue
        x0 = int(r["x"] * W)
        y0 = int(r["y"] * H)
        w0 = max(4, int(r["w"] * W))
        h0 = max(4, int(r["h"] * H))
        patch = img[max(0, y0 - 2):y0 + h0 + 2, max(0, x0 - 2):x0 + w0 + 2]
        if name == "gold_text":
            v, sc, txt = o.read_number(patch)
            _p(f"[selftest] {name}: 值={v} conf={sc:.2f} 原文={txt!r}")
            continue
        if name == "level_text":
            v, sc, txt = o.read_number(patch)
            try:                                   # 同时报"数字模板"的结果
                from vision.hudnum import HudNumber
                _hv, _hc = HudNumber("vision/digits").read(patch, "level_text")
            except Exception:                      # noqa: BLE001
                _hv, _hc = None, 0.0
            _p(f"[selftest] {name}: PP-OCR={v} conf={sc:.2f} 原文={txt!r} | "
               f"数字模板={_hv} ({_hc:.2f})  ← 实际取模板值")
        else:
            v, p, txt, cands = o.read_num_pct(patch)
            _p(f"[selftest] {name}: 值={v} 百分比={p} 原文={txt!r} "
       f"候选={cands[:4]}")
    return 0
