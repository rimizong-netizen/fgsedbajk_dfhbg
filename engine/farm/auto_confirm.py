"""小游戏结算后自动点【确认】按钮（OpenCV 模板匹配 + KMBOX 精准点击）

设计要点（对应用户文案）
  · 触发：桥接收到 end（如 reason=minigame_ended）后、恢复挂机之前，进入检测窗口
  · 防重复：本次接管内若已收到 UM 的 click（识别端自己点了），直接跳过兜底检测
  · 超时兜底：最多等 confirm_timeout_ms，没检测到也一定正常收尾、恢复挂机
  · 匹配：多模板（正常态/高亮态）灰度 TM_CCOEFF_NORMED，取最高分，阈值默认 0.82
  · ROI：只搜 confirm_roi，防误匹配聊天框
  · 防抖：连续 confirm_min_hits 帧命中才点
  · 点击：abs_snap（短时长 move_auto，禁止裸 move 连发）→ 等落稳 → 左键单击 → 复检重试
"""

import os
import time

import cv2
from core.imgio import imread_u, imwrite_u
import numpy as np

DEFAULTS = {
    "auto_confirm_enabled": True,
    "confirm_templates": ["assets/confirm/dlg_success_panel.png",
                          "assets/confirm/dlg_success_text.png",
                          "assets/confirm/dlg_confirm_btn.png"],
    "confirm_threshold": 0.82,
    "confirm_threshold_btn": 0.70,   # 确认按钮是小图标，实机帧会掉到 0.72~0.80
    "confirm_roi": [0, 0, 0, 0],          # 0 = 全画面
    "confirm_timeout_ms": 2200,
    "confirm_max_retries": 2,
    "confirm_poll_ms": 60,
    "confirm_min_hits": 2,
    "confirm_click_hold_ms": 70,
    "confirm_action": "esc",        # esc=按 ESC 消除弹窗（推荐） / click=移动+点击
    "confirm_esc_key": "ESCAPE",
    "confirm_min_tpl_side": 0,       # 模板最小边（0=不限制；真机模板本身够特征）
    "confirm_fallback_click": True,  # ESC 没消掉 -> 点确认按钮兜底
    "confirm_verify_ms": 260,
}


def _search_roots():
    """模板文件可能落在这些根下的相对路径里"""
    roots = []
    try:
        import sys
        if getattr(sys, "_MEIPASS", None):
            roots.append(sys._MEIPASS)
        if getattr(sys, "frozen", False):
            roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    except Exception:                              # noqa: BLE001
        pass
    roots.append(os.getcwd())
    here = os.path.dirname(os.path.abspath(__file__))          # engine/farm
    roots.append(os.path.dirname(here))                        # engine
    roots.append(os.path.dirname(os.path.dirname(here)))       # 上级
    out, seen = [], set()
    for r in roots:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _intersect(a, b):
    """两个 (x,y,w,h) 的交集；任一无效则返回另一个"""
    try:
        ax, ay, aw, ah = [int(v) for v in (list(a) + [0, 0, 0, 0])[:4]]
        bx, by, bw, bh = [int(v) for v in (list(b) + [0, 0, 0, 0])[:4]]
    except Exception:                              # noqa: BLE001
        return a or b
    if aw <= 0 or ah <= 0:
        return b
    if bw <= 0 or bh <= 0:
        return a
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return a
    return [x0, y0, x1 - x0, y1 - y0]


def _resolve_asset(path: str) -> str:
    """相对路径 -> 实际存在的绝对路径（找不到就原样返回）"""
    if not path:
        return path
    if os.path.isabs(path):
        return path
    for root in _search_roots():
        cand = os.path.join(root, path)
        if os.path.exists(cand):
            return cand
    return path


class ConfirmFinder:
    """灰度模板匹配找按钮中心（画面坐标，含 ROI 还原）"""

    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.threshold = float(c.get("confirm_threshold") or 0.82)
        self.threshold_btn = float(c.get("confirm_threshold_btn") or 0.70)
        # 兜底：按钮是小图标，实机帧分值常掉到 0.72~0.80；配置若被旧文件/内嵌配置带成 0.82，
        # 这里强制压到 <=0.78，避免"永远 timeout"
        if self.threshold_btn > 0.78:
            self.threshold_btn = 0.78
        self.min_tpl_side = int(c.get("confirm_min_tpl_side") or 0)
        self.roi = list(c.get("confirm_roi") or [0, 0, 0, 0])
        self.min_hits = max(1, int(c.get("confirm_min_hits") or 2))
        # 确认按钮只允许在"弹窗区域"内出现：panel_roi ∩ confirm_brno_roi
        self.btn_roi = _intersect(c.get("confirm_btn_roi") or self.roi,
                                  c.get("panel_roi") or [])
        self.tpls = []          # [(name, gray_img)]
        paths = c.get("confirm_templates") or []
        if isinstance(paths, str):
            paths = [paths]
        for p0 in paths:
            p = _resolve_asset(p0)
            try:
                img = imread_u(p, cv2.IMREAD_GRAYSCALE)
                if img is None:
                    self.log(f"[confirm] 模板读不到（跳过）: {p0} -> 试过 {_search_roots()[:3]}")
                    continue
                self.tpls.append((os.path.basename(p0), img))
            except Exception as e:                     # noqa: BLE001
                self.log(f"[confirm] 模板读取异常 {p0}: {e!r}")
        if not self.tpls:
            self.log("[confirm] ⚠ 没有可用模板（confirm_templates 全读不到）")
        else:
            thrs = ", ".join(
                f"{n}={'%.2f' % (self.threshold_btn if 'confirm_btn' in n else self.threshold)}"
                for n, _ in self.tpls)
            self.log(f"[confirm] 模板 {len(self.tpls)} 张 thr: {thrs} "
                     f"(thr_btn={self.threshold_btn}, thr={self.threshold})")

    # ------------------------------------------------------------------
    def _roi_of(self, frame):
        h, w = frame.shape[:2]
        x, y, rw, rh = [int(v) for v in (self.roi + [0, 0, 0, 0])[:4]]
        if rw <= 0 or rh <= 0:
            return 0, 0, w, h
        x = max(0, min(x, w - 1))
        y = max(0, min(y, h - 1))
        rw = max(1, min(rw, w - x))
        rh = max(1, min(rh, h - y))
        return x, y, rw, rh

    def find(self, frame):
        """返回 dict(score, cx, cy, tpl) 或 None"""
        if frame is None or not self.tpls:
            return None
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        rx, ry, rw, rh = self._roi_of(gray)
        roi = gray[ry:ry + rh, rx:rx + rw]
        best = None
        min_side = int(getattr(self, "min_tpl_side", 0) or 0)
        for name, tpl in self.tpls:
            _btn = ("confirm_btn" in name)
            if _btn and self.btn_roi:
                # btn_roi 是整帧坐标，这里换算成相对当前 ROI 的偏移（别减两次）
                bx_ = max(0, int(self.btn_roi[0]) - rx)
                by_ = max(0, int(self.btn_roi[1]) - ry)
                bw_ = max(1, int(self.btn_roi[2]))
                bh_ = max(1, int(self.btn_roi[3]))
                sub = roi[by_:by_ + bh_, bx_:bx_ + bw_]
            else:
                bx_, by_ = 0, 0
                sub = roi
            th, tw = tpl.shape[:2]
            if min_side and min(th, tw) < min_side:
                continue                       # 小图标（按钮精灵）跳过，防误命中
            if th > sub.shape[0] or tw > sub.shape[1]:
                continue
            ox, oy = (bx_, by_)
            try:
                res = cv2.matchTemplate(sub, tpl, cv2.TM_CCOEFF_NORMED)
                _, mx, _, mloc = cv2.minMaxLoc(res)
            except Exception as e:                     # noqa: BLE001
                self.log(f"[confirm] 匹配异常 {name}: {e!r}")
                continue
            _thr = self.threshold_btn if "confirm_btn" in name else self.threshold
            if best is None or mx > best["score"]:
                best = {"score": float(mx), "ok": float(mx) >= _thr, "thr": _thr,
                        "cx": rx + ox + mloc[0] + tw // 2,
                        "cy": ry + oy + mloc[1] + th // 2,
                        "tpl": name,
                        "tw": tw, "th": th}
        return best


class AutoConfirmer:
    """检测 + 点击 + 复检重试，全程有超时兜底"""

    def __init__(self, cfg: dict | None = None, log=print):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        self.log = log
        self.enabled = bool(c.get("auto_confirm_enabled", True))
        self.timeout_ms = int(c.get("confirm_timeout_ms") or 2200)
        self.max_retries = max(0, int(c.get("confirm_max_retries") or 2))
        self.poll_ms = max(20, int(c.get("confirm_poll_ms") or 60))
        self.click_hold_ms = max(20, int(c.get("confirm_click_hold_ms") or 70))
        self.action = str(c.get("confirm_action") or "esc").strip().lower()
        self.esc_key = str(c.get("confirm_esc_key") or "ESCAPE")
        self.fallback_click = bool(c.get("confirm_fallback_click", True))
        self.verify_ms = max(80, int(c.get("confirm_verify_ms") or 260))
        self.finder = ConfirmFinder(c, log=log)
        self.threshold = self.finder.threshold
        self.min_hits = self.finder.min_hits
        self.min_tpl_side = int(c.get("confirm_min_tpl_side") or 0)

    def _hard_release(self, pointer) -> None:
        """收尾硬释放：ESC/点击都可能把左键留在按下态，不清就会卡死挂机"""
        if pointer is None:
            return
        inj = getattr(pointer, "inj", None)
        hard = getattr(inj, "hard_release_all", None)
        if callable(hard):
            try:
                r = hard(quiet=True)
                self.log(f"[confirm] 收尾硬释放: 鼠标 {r.get('mouse_up')} / 掩码 {r.get('mask')} 项")
                return
            except Exception as e:                 # noqa: BLE001
                self.log(f"[confirm] 硬释放异常: {e!r}")
        fn = getattr(pointer, "release_all", None)
        if callable(fn):
            try:
                fn()
            except Exception:                      # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    def run(self, *, get_frame, pointer, to_screen, deadline_ms=None,
            um_clicked=False, sleep=time.sleep, now=time.monotonic,
            click_fn=None, move_fn=None):
        """返回 dict(clicked, reason, score, frame_pos, screen_pos, tries)

        get_frame()      -> 最新帧 (np.ndarray) 或 None
        pointer          -> InjectorPointer（用 absolute_frame / click_here）
        to_screen(cx,cy) -> 屏幕坐标 (tx,ty)
        """
        res = {"clicked": False, "reason": "", "score": 0.0,
               "frame_pos": None, "screen_pos": None, "tries": 0}
        if not self.enabled:
            res["reason"] = "disabled"
            return res
        if um_clicked:
            res["reason"] = "um_already_clicked"
            self.log("[confirm] 本次接管 UM 已点过确认 -> 跳过兜底检测")
            return res
        if not self.finder.tpls:
            res["reason"] = "no_template"
            self.log("[confirm] 无模板 -> 跳过")
            return res
        if pointer is None:
            res["reason"] = "no_pointer"
            return res

        t_end = now() + (self.timeout_ms / 1000.0 if deadline_ms is None
                         else deadline_ms / 1000.0)
        hits = 0
        best_seen = 0.0
        none_n = 0
        poll_n = 0
        best_tpl = ""
        best_thr = self.threshold

        # ---------- 1) 等按钮出现（连续 min_hits 帧命中） ----------
        while now() < t_end:
            f = get_frame()
            poll_n += 1
            if f is None:
                none_n += 1
                sleep(self.poll_ms / 1000.0)
                continue
            hit = self.finder.find(f)
            sc = hit["score"] if hit else 0.0
            if hit and sc > best_seen:
                best_tpl = str(hit.get("tpl") or "")     # ★ 先记模板名，再更新最高分
                best_thr = float(hit.get("thr") or self.threshold)
            best_seen = max(best_seen, sc)
            if hit and hit.get("ok", sc >= self.threshold):
                hits += 1
                if hits >= self.min_hits:
                    break
            else:
                hits = 0
            sleep(self.poll_ms / 1000.0)
        res["score"] = round(best_seen, 3)
        if none_n and none_n >= max(1, poll_n // 2):
            res["reason"] = "no_frame"
            self.log(f"[confirm] ⚠ 帧源为空 {none_n}/{poll_n} 次 -> 无法判定弹窗"
                     f"（挂机暂停时需 LKVM 兜底帧源 confirm_use_shm=true）")
            return res
        if hits < self.min_hits:
            res["reason"] = "timeout"
            self.log(f"[confirm] {self.timeout_ms}ms 内未稳定命中"
                     f"（最高分 {best_seen:.3f} 模板={best_tpl or '-'} "
                     f"阈值={self.threshold} 帧空={none_n}/{poll_n}）-> 直接收尾")
            return res

        # ---------- 2a) ESC 模式：按 ESC 消除弹窗（不动鼠标） ----------
        if self.action == "esc":
            res["escaped"] = False
            for attempt in range(1, self.max_retries + 2):
                res["tries"] = attempt
                f = get_frame()
                hit = self.finder.find(f) if f is not None else None
                if not hit or not hit.get("ok", hit["score"] >= self.threshold):
                    if res.get("escaped"):
                        res["reason"] = "ok"
                        self.log(f"[confirm] 第{attempt}次前弹窗已消失 -> 完成")
                    else:
                        res["reason"] = "gone"
                        self.log("[confirm] ESC 前弹窗已消失 -> 无需动作")
                    return res
                cx, cy = hit["cx"], hit["cy"]
                res["frame_pos"] = (cx, cy)
                use_click = bool(self.fallback_click and attempt >= 2)
                if use_click:
                    # 兜底：ESC 没消掉 -> 直接点【确认】按钮中心（模板本身就在按钮上）
                    tx, ty = to_screen(cx, cy)
                    self.log(f"[confirm] 命中 {hit['tpl']} 分值 {hit['score']:.3f}"
                             f"（阈值 {hit.get('thr', self.threshold)}）"
                             f"ESC 未消除 -> 点确认按钮 屏幕({tx},{ty}) 第{attempt}次")
                    try:
                        if move_fn is not None:
                            move_fn(tx, ty)
                        else:
                            pointer.absolute_frame(tx, ty)
                        sleep(0.09)
                        if click_fn is not None:
                            click_fn()
                        else:
                            pointer.click_here()
                        res["clicked"] = True
                        res["screen_pos"] = (tx, ty)
                    except Exception as e:         # noqa: BLE001
                        self.log(f"[confirm] 兜底点击失败: {e!r}")
                        res["reason"] = f"click_fail:{e!r}"
                        return res
                else:
                    self.log(f"[confirm] 命中 {hit['tpl']} 分值 {hit['score']:.3f} "
                             f"位置({cx},{cy}) -> 按 ESC 第{attempt}次")
                    ok = False
                    try:
                        fn = getattr(pointer, "press_esc", None)
                        if callable(fn):
                            ok = bool(fn())
                        else:
                            fn2 = getattr(pointer, "key_press", None)
                            ok = bool(fn2(self.esc_key)) if callable(fn2) else False
                    except Exception as e:         # noqa: BLE001
                        self.log(f"[confirm] ESC 失败: {e!r}")
                        res["reason"] = f"esc_fail:{e!r}"
                        return res
                    res["reason"] = "esc_sent" if ok else "esc_ack_fail"
                    res["_esc_sent"] = True
                sleep(self.verify_ms / 1000.0)
                f2 = get_frame()
                hit2 = self.finder.find(f2) if f2 is not None else None
                if not hit2 or not hit2.get("ok", hit2["score"] >= self.threshold):
                    res["escaped"] = bool(res.get("_esc_sent"))
                    res["reason"] = "ok"
                    self.log(f"[confirm] 第{attempt}次动作后弹窗消失 -> 完成"
                             + ("（ESC 生效）" if res["escaped"] else "（点击生效）"))
                    self._hard_release(pointer)
                    return res
            # ★ 全都没成功：如实返回 escaped=False（以前这里会假报已消除）
            res["escaped"] = False
            res["reason"] = "esc_ack_fail" if res.get("_esc_sent") else "still_there"
            self.log(f"[confirm] ESC/点击重试 {res['tries']} 次后弹窗仍在 -> escaped=False"
                     f"（reason={res['reason']}），交给 RECOVER 收尾")
            self._hard_release(pointer)
            return res

        # ---------- 2) 点 + 复检重试 ----------
        clicked_any = False
        for attempt in range(1, self.max_retries + 2):
            res["tries"] = attempt
            f = get_frame()
            hit = self.finder.find(f) if f is not None else None
            if not hit or hit["score"] < self.threshold:
                res["reason"] = "gone" if clicked_any else "gone_before_click"
                res["clicked"] = clicked_any
                self.log(f"[confirm] 第{attempt}次前按钮已消失 -> 收尾")
                return res
            cx, cy = hit["cx"], hit["cy"]
            tx, ty = to_screen(cx, cy)
            sw = int(getattr(pointer.inj, "screen_w", 1920) or 1920) \
                if hasattr(pointer, "inj") else 1920
            sh = int(getattr(pointer.inj, "screen_h", 1080) or 1080) \
                if hasattr(pointer, "inj") else 1080
            if not (0 <= tx < sw and 0 <= ty < sh):
                res["reason"] = "out_of_screen"
                self.log(f"[confirm] 目标越界 画面({cx},{cy}) -> 屏幕({tx},{ty})"
                         f" 屏幕 {sw}x{sh} -> 拒绝点击")
                return res
            res["frame_pos"] = (cx, cy)
            res["screen_pos"] = (tx, ty)
            self.log(f"[confirm] 命中 {hit['tpl']} 分值 {hit['score']:.3f}"
                     f" 画面({cx},{cy}) -> 屏幕({tx},{ty}) 第{attempt}次")

            # 稳态定位：abs_snap（短时长 move_auto），绝不裸 move 连发
            try:
                if move_fn is not None:
                    move_fn(tx, ty)
                else:
                    pointer.absolute_frame(tx, ty)
            except Exception as e:                     # noqa: BLE001
                res["reason"] = f"move_fail:{e!r}"
                self.log(f"[confirm] 移动失败: {e!r}")
                return res
            sleep(0.09)                                  # 等 move_auto 落稳

            try:
                if click_fn is not None:
                    click_fn()
                else:
                    pointer.click_here()
            except Exception as e:                     # noqa: BLE001
                res["reason"] = f"click_fail:{e!r}"
                self.log(f"[confirm] 点击失败: {e!r}")
                return res
            clicked_any = True
            res["clicked"] = True

            sleep(self.verify_ms / 1000.0)
            f2 = get_frame()
            hit2 = self.finder.find(f2) if f2 is not None else None
            if not hit2 or hit2["score"] < self.threshold:
                res["reason"] = "ok"
                self.log(f"[confirm] 第{attempt}次点击后按钮消失 -> 完成")
                return res
            self.log(f"[confirm] 第{attempt}次点击后按钮仍在（{hit2['score']:.3f}）"
                     f"{'，重试' if attempt <= self.max_retries else '，放弃'}")
        res["reason"] = "still_there"
        return res