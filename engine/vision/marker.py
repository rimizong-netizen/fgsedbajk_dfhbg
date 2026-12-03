# -*- coding: utf-8 -*-
"""M6c 小地图角色点(黄点)定位 — 借鉴麦嘟嘟 pathfinder 黄点启动门禁 (report8)

三层职责 (纯函数可离线测):
  1. detect(crop): 小地图裁剪内 HSV 黄域掩膜 -> 连通域候选 -> 选优
     输出对齐麦嘟嘟日志语义: coords / score / area / box / candidates
  2. feed(hit):   两帧确认制 — 连续 N 帧命中且位移 <= tol_px 才给出
     confirmed 位置 (借鉴其"弹窗/信号一律两帧确认"的通用规范)
  3. align_base(crop, base): 实时裁剪 <-> 路线底图 原点偏移 — 底图可为
     手动框选, 实时裁剪为 rois.yaml 窗口相对矩形, 两者只差平移;
     尺寸相等直接映射, 否则对小者 matchTemplate 求偏移
坐标约定: 裁剪经 Decision 锚点 + Extractor.roi_px (与 MapGate 同一变换);
映射到路线坐标后用 RouteMap.snap_point 做「黄点须在路线平台上」启动门禁。
"""
import cv2
import numpy as np
from collections import deque

# 实测 (frames/test_last.png 小地图): 角色黄点核心 H=30, S=161, V=255。
# 色相留 ±8 的容错 (16~38) —— 动态光影/天气会让 H 漂几度, 卡太死会偶发丢点。
# 逐图覆盖: rois.yaml / 配置里给 hsv_lo / hsv_hi 即可。
DEF_HSV_LO = (16, 60, 80)     # 黄域下界 (H,S,V) — 国服怀旧服黄点, 实机可微调
DEF_HSV_HI = (38, 255, 255)


def fit_coord(crop, coord):
    """等比缩放裁剪到路线坐标空间 (保宽高比, 左上锚定, 右/下补背景)

    与 make_route_assets 生成底图用同一变换, 保证 base 与运行期裁剪一致。
    """
    import cv2
    import numpy as np
    cw, ch = int(coord[0]), int(coord[1])
    h, w = crop.shape[:2]
    if (w, h) == (cw, ch):
        return crop
    s = cw / float(w)                       # 以宽度定等比
    nh = max(1, int(round(h * s)))
    resized = cv2.resize(crop, (cw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.zeros((ch, cw, 3), dtype=crop.dtype)
    nh2 = min(nh, ch)
    canvas[:nh2, :] = resized[:nh2, :]
    return canvas


class PlayerPoint:
    def __init__(self, cfg: dict = None, rois_path: str = "config/rois.yaml",
                 coord_size=None):
        cfg = cfg or {}
        # 路线坐标空间 (w,h): 裁剪后缩放到该尺寸 (对齐麦嘟嘟坐标); None=不缩放
        self.coord = (tuple(int(v) for v in coord_size)
                      if coord_size else None)
        self.hsv_lo = tuple(int(v) for v in cfg.get("hsv_lo", DEF_HSV_LO))
        self.hsv_hi = tuple(int(v) for v in cfg.get("hsv_hi", DEF_HSV_HI))
        # 可选开运算: 小地图背景有动态特效/噪点时设 2 或 3 (0=关, 保持原调参)
        try:
            self.hsv_open = int(cfg.get("hsv_open", 0) or 0)
        except (TypeError, ValueError):
            self.hsv_open = 0
        try:
            self.core_min_px = int(cfg.get("core_min_px", 2) or 2)
        except (TypeError, ValueError):
            self.core_min_px = 2
        # locate() 被主循环/黄点线程/走步循环并发调用 -> 必须串行化
        import threading as _th
        self._loc_lock = _th.RLock()
        self.min_area = int(cfg.get("min_area", 4))
        self.max_area = int(cfg.get("max_area", 400))
        # 2026-10-27: 默认 1 帧就确认 (原来 2 帧 = 稳定多等 1 帧, 且位移超 tol 还会
        # 重新累计 -> 边走边看不及时)。黄点已经有"连通域+运动差分+最大块"筛选,
        # 单帧足够稳; 想更保守可在 farm.yaml 把 confirm_frames 调回 2。
        self.frames = max(1, int(cfg.get("confirm_frames", 1)))
        self.tol_px = float(cfg.get("tol_px", 6))
        self._hits = []          # 最近命中缓存 [(x, y), ...]
        self._confirmed = None   # 已确认位置 (x, y)
        # 运动检测: 小地图背景静止, 只有角色标记会动 -> 用时间中值背景差分
        # 只挑「在动的」黄块 (静止的黄蘑菇/花被差分滤掉), 从根上解决锁错目标
        self._hist = deque(maxlen=int(cfg.get("motion_frames", 14)))
        self._last_pos = None
        # ---- 黄点静止重置 / 跳变抑制 (照 ADS 的 dot_stuck_seconds、player_max_jump_px) ----
        # 静止重置: 黄点连续 N 秒不动 = 锁到静态黄物/被传送门标记骗住 -> 清缓存重找
        try:
            self.dot_stuck_s = float(cfg.get("dot_stuck_seconds", 0) or 0)
        except (TypeError, ValueError):
            self.dot_stuck_s = 0.0
        try:
            self.dot_max_jump = float(cfg.get("dot_max_jump_px", 0) or 0)
        except (TypeError, ValueError):
            self.dot_max_jump = 0.0
        self._stuck_since = 0.0
        self._stuck_n = 0             # 静止重置触发次数
        self._jump_n = 0              # 跳变被拒次数
        self._no_motion_n = 0
        self.motion_diff = int(cfg.get("motion_diff", 45))
        # ROI 取裁 (与 MapGate 同约定: 锚点原点 + 窗口相对矩形)
        self._roi = None
        self._map_rect = None        # 逐图 minimap_rect (像素, 含 pad); None=用全局 ROI
        self._map_rect_raw = None    # 原始 (x,y,w,h,pad) 供日志
        self._win = (1366, 795)      # rois.yaml window.size 兜底
        try:
            import yaml
            with open(rois_path, encoding="utf-8") as f:
                cfg_r = yaml.safe_load(f)
            self._roi = cfg_r.get("rois", {}).get("minimap")
            if cfg_r.get("window", {}).get("size"):
                self._win = tuple(cfg_r["window"]["size"])
        except Exception:  # noqa: BLE001
            pass

    # ---------- 1. 检测 ----------
    def detect(self, crop):
        """黄点候选检测 -> hit dict 或 None (在**原生裁剪**上, 不缩放)

        用 connectedComponentsWithStats 一次拿到连通域面积/包围盒/质心
        (比 findContours+arcLength+moments 更快, 且不做插值 -> 小黄点不糊)。
        score = 包围盒填充率 A/(w*h) (黄点方块≈1, 细长条低)。
        """
        if crop is None or crop.size == 0 or min(crop.shape[:2]) < 8:
            return None
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array(self.hsv_lo, np.uint8),
                           np.array(self.hsv_hi, np.uint8))
        if getattr(self, "hsv_open", 0) >= 2:
            _k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                           (self.hsv_open, self.hsv_open))
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _k)
        # KING 式"亮黄核心": 角色标记是浅亮黄 #ffff88 (B 90~175, G>=232, R>=225);
        # 旧的 HSV(S>=170) 会把它排掉(它的 S≈119) -> 核心像素并入掩膜。
        # ⚠ 不能"只要有一个核心像素就整体换成 core": 小地图上任何抗锯齿亮点
        #   (例: 右侧岩石上的黄色路标, 落单 1px) 都会把真正的角色标记挤掉,
        #   实测黄点被锁到 (147,51) 而不是角色所在的 (27,53)。
        #   只有当"核心"自己形成 >=4px 的连通块时, 才把这些像素并进 HSV 掩膜。
        bb = crop[:, :, 0].astype(np.int16)
        gg = crop[:, :, 1].astype(np.int16)
        rr = crop[:, :, 2].astype(np.int16)
        core = (bb >= 90) & (bb <= 175) & (gg >= 232) & (rr >= 225)
        if core.any():
            _n_core, _l_core, _st_core, _ = cv2.connectedComponentsWithStats(
                core.astype(np.uint8), 8)
            _big = max((int(_st_core[i, cv2.CC_STAT_AREA])
                        for i in range(1, _n_core)), default=0)
            if _big >= 4:
                mask = np.where(core, 255, mask).astype(np.uint8)
        H, W = crop.shape[:2]
        n, _lab, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
        # 亮黄核心所在连通域: 角色标记独有 (地形/路标都是暗黄, 过不了这个门限)
        _core_labs = set()
        _core_c = None
        # 实机: 黄点核心常常只有 2~4 px (小地图标记很小) -> 门限用 2,
        # 再靠 min_area/形状/不贴满幅 这些既有约束挡噪点。
        # 想更保守: 配置里给 core_min_px (默认 2), 调大=更严。
        _min_core = int(getattr(self, "core_min_px", 2) or 2)
        if core.any() and int(core.sum()) >= _min_core:
            for _v in np.unique(_lab[core]):
                if int(_v) != 0:
                    _core_labs.add(int(_v))
            _ys, _xs = np.nonzero(core)
            _core_c = (float(_xs.mean()), float(_ys.mean()))
        cands = []
        for i in range(1, n):
            a = int(stats[i, cv2.CC_STAT_AREA])
            if not (self.min_area <= a <= self.max_area):
                continue
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            if w >= W - 2 or h >= H - 2:      # 贴满幅/边的大同色块=背景, 跳过
                continue
            # 圆度近似 (无周长): 用包围盒纵横比 + 填充率 (细长条 -> 低)
            ext = a / float(max(1, w * h))
            circ = ext * (min(w, h) / float(max(w, h)))
            cands.append({"x": int(stats[i, cv2.CC_STAT_LEFT]),
                          "y": int(stats[i, cv2.CC_STAT_TOP]),
                          "w": w, "h": h, "area": a,
                          "score": round(min(1.0, circ), 3),
                          "cx": float(cents[i][0]), "cy": float(cents[i][1]),
                          "label": int(i)})
        if not cands:
            return None
        # 有核心 -> 只在这些连通域里挑 (地形大片色块直接被排除)
        if _core_labs:
            _cc = [c for c in cands if c["label"] in _core_labs]
            if _cc:
                cands = _cc
        # 面积优先 (怀旧服小地图标记面积最大), 圆度并列打破
        best = max(cands, key=lambda c: (c["area"], c["score"]))
        _cx, _cy = best["cx"], best["cy"]
        # 核心就在这个连通域里 -> 用核心质心定位 (比"被地形拖歪的质心"准得多)
        if _core_c is not None and best["label"] in _core_labs:
            _cx, _cy = _core_c
        return {"x": _cx, "y": _cy, "score": best["score"],
                "area": best["area"],
                "box": (best["x"], best["y"], best["w"], best["h"]),
                "candidates": len(cands), "cands": cands}

    def crop(self, frame, decision):
        """实时帧 -> 小地图 ROI 裁剪 (BGR); 无锚点/无ROI/越界 -> None

        优先用路线自带的 minimap_rect (逐图, 像素矩形, 四周留 pad);
        没有才退回 rois.yaml 的全局 ROI (窗口相对比例)。
        """
        if decision.box is None:
            return None
        x, y, _, _ = decision.box
        fh, fw = frame.shape[:2]
        if self._map_rect is not None:
            rx, ry, rw, rh = self._map_rect
            wx, wy = int(x + rx), int(y + ry)
            w, h = int(rw), int(rh)
            wx = max(0, wx)
            wy = max(0, wy)
            if wx + w > fw:
                w = fw - wx
            if wy + h > fh:
                h = fh - wy
            if w < 4 or h < 4:
                return None
            return frame[wy:wy + h, wx:wx + w].copy()
        if self._roi is None:
            return None
        r = self._roi
        # 与 Extractor.roi_px 同一变换: 窗口原点 + 矩形 * 窗口尺寸
        W, H = float(self._win[0]), float(self._win[1])
        wx = int(x + r["x"] * W)
        wy = int(y + r["y"] * H)
        w = max(2, int(r["w"] * W))
        h = max(2, int(r["h"] * H))
        if wx < 0 or wy < 0 or wx + w > fw or wy + h > fh:
            return None
        # 原生裁剪 (不缩放): 检测更锐利, 且交给 align_base 做尺寸/偏移对齐
        return frame[wy:wy + h, wx:wx + w].copy()

    def set_window_size(self, wh):
        """覆盖窗口外框尺寸 (rois.yaml window.size 已自动读; 预览窗口尺寸变化时用)"""
        self._win = (int(wh[0]), int(wh[1]))

    def set_roi_size(self, w_px, h_px):
        """按路线底图尺寸覆盖小地图裁剪宽高 (不同地图小地图大小不同)。

        左上原点沿用 rois.yaml (小地图面板左上角固定), 只改宽高 ->
        实时裁剪尺寸 == 该路线底图尺寸 -> 对齐恒 1.0, 且不会裁掉角色标记。
        """
        if self._roi is None or w_px <= 2 or h_px <= 2:
            return
        r = dict(self._roi)
        r["w"] = float(w_px) / float(self._win[0])
        r["h"] = float(h_px) / float(self._win[1])
        self._roi = r

    def set_roi_rect(self, rect, pad: int = 6):
        """按**路线自带的 minimap_rect** 覆盖小地图裁剪 (逐图像素矩形)。

        对齐麦嘟嘟: 每张图的 map.json 自带 minimap_rect, 运行时按它裁小地图,
        换图/换分辨率不用重标全局 ROI。这里额外四周留 pad 像素, 交给
        align_base 在裁剪里找底图 -> 面板漂几像素也能自动纠正偏移。
        rect=(x, y, w, h) 与 rois.yaml 同一坐标空间 (窗口外框左上角为原点)。
        """
        if not rect or len(rect) < 4:
            return
        x, y, w, h = (float(rect[0]), float(rect[1]),
                      float(rect[2]), float(rect[3]))
        if w <= 2 or h <= 2:
            return
        p = max(0, int(pad))
        self._map_rect = (int(round(x)) - p, int(round(y)) - p,
                          int(round(w)) + 2 * p, int(round(h)) + 2 * p)
        self._map_rect_raw = (int(round(x)), int(round(y)),
                              int(round(w)), int(round(h)), p)

    def clear_roi_rect(self):
        """回到 rois.yaml 的全局 ROI (路线没有 minimap_rect 时)"""
        self._map_rect = None
        self._map_rect_raw = None

    def map_rect_info(self):
        return self._map_rect_raw

    def _motion_mask(self, crop):
        """返回"当前帧相对时间中值背景发生变化"的布尔掩膜 (历史不足时 None)。

        小地图底图静止: 静止的黄蘑菇/黄叶进入背景 -> 差分≈0 -> 非运动。

        ⚠ 2026-10-24 审查修: 历史帧尺寸一变(换分辨率/换图 minimap_rect 不同)时,
        np.stack 会直接 ValueError, 而 locate() 在主循环里没有 try -> 整场挂机退出。
        现在尺寸不等就先清历史重新积累。
        """
        try:
            if self._hist and self._hist[-1].shape != crop.shape:
                self._hist.clear()
        except Exception:  # noqa: BLE001
            self._hist.clear()
        self._hist.append(crop)
        if len(self._hist) < 6:
            return None
        try:
            bg = np.median(np.stack(list(self._hist), 0), 0).astype(np.uint8)
        except (ValueError, MemoryError):
            self._hist.clear()          # 尺寸混进来了 -> 重新积累
            return None
        diff = cv2.absdiff(crop, bg).max(axis=2)
        return diff > self.motion_diff

    def locate(self, frame, decision) -> dict:
        """ROI 裁剪 + 检测 -> hit 或 None (内部串行化: 主循环/黄点线程/走步循环
        三处会并发调用, _hist/_last_pos 是共享可变状态)。"""
        with self._loc_lock:
            return self._locate_locked(frame, decision)

    def _locate_locked(self, frame, decision) -> dict:
        """ROI 裁剪 + 检测 -> hit 或 None

        颜色为主: 纯亮黄域(收紧后)取候选 -> 暗黄蘑菇/黄叶(V<220)被排除;
        运动为辅: 对每个候选标注 moving (该点相对背景是否在动), 上层优先选它。
        用颜色兜底使**启动阶段(角色还没动)也能给出候选 -> 不会死锁**
        (曾因"必须运动才给点"导致 没点->暂停注入->角色不动->永远无点)。
        """
        c = self.crop(frame, decision)
        if c is None:
            return None
        mm = self._motion_mask(c)      # 只调一次 (内部会推进历史)
        hit = self.detect(c)
        cands = (hit or {}).get("cands") or []
        if mm is not None and cands:
            Hh, Ww = mm.shape[:2]
            for cd in cands:
                x = int(min(max(cd["cx"], 0), Ww - 1))
                y = int(min(max(cd["cy"], 0), Hh - 1))
                cd["moving"] = bool(mm[y, x])
        if cands:
            # 优先"在动"的 (彩色小地图上唯一会动的就是角色点, 静态黄树被排除)
            # -> 否则离上次位置最近 (连续性) -> 否则最大面积
            _mv = [cd for cd in cands if cd.get("moving")]
            if _mv:
                best = max(_mv, key=lambda z: (z["area"], z["score"]))
            elif self._last_pos is not None:
                best = min(cands, key=lambda z: (z["cx"] - self._last_pos[0]) ** 2
                           + (z["cy"] - self._last_pos[1]) ** 2)
            else:
                best = max(cands, key=lambda z: (z["area"], z["score"]))
            hit = {"x": best["cx"], "y": best["cy"], "score": best["score"],
                   "area": best["area"],
                   "box": (best["x"], best["y"], best["w"], best["h"]),
                   "candidates": len(cands), "cands": cands,
                   "moving": bool(best.get("moving"))}
        elif mm is not None and bool(mm.any()):
            # 颜色找不到 -> 运动兜底: 差分里唯一在动的小块 = 角色
            n2, _l2, st2, ce2 = cv2.connectedComponentsWithStats(
                mm.astype(np.uint8) * 255, 8)
            b = None
            for i in range(1, n2):
                a = int(st2[i, cv2.CC_STAT_AREA])
                w = int(st2[i, cv2.CC_STAT_WIDTH])
                h = int(st2[i, cv2.CC_STAT_HEIGHT])
                if not (self.min_area <= a <= self.max_area):
                    continue
                if w >= c.shape[1] - 2 or h >= c.shape[0] - 2:
                    continue
                if b is None or a > b[0]:
                    b = (a, ce2[i][0], ce2[i][1])
            if b is None:
                return None
            hit = {"x": b[1], "y": b[2], "score": 0.5, "area": b[0],
                   "box": (0, 0, 0, 0), "candidates": 1, "cands": [],
                   "moving": True}
        else:
            return None
        hit["crop"] = c
        hx, hy = hit["x"], hit["y"]
        lp = self._last_pos
        # ① 跳变抑制: 一帧跳很远 -> 多半锁到另一个黄色物体, 不采信
        if (lp is not None and self.dot_max_jump > 0
                and ((hx - lp[0]) ** 2 + (hy - lp[1]) ** 2) ** 0.5 > self.dot_max_jump):
            self._jump_n += 1
            hit["x"], hit["y"] = lp[0], lp[1]
            hit["jump_rejected"] = True
            return hit
        # ② 静止重置: 长时间同一位置 (<=2px) -> 清运动历史, 让候选重新竞争
        import time as _t
        now = _t.monotonic()
        if lp is not None and (hx - lp[0]) ** 2 + (hy - lp[1]) ** 2 <= 4.0:
            if self._stuck_since <= 0.0:
                self._stuck_since = now
            elif self.dot_stuck_s > 0 and (now - self._stuck_since) >= self.dot_stuck_s:
                self._stuck_since = 0.0
                self._stuck_n += 1
                self._hist.clear()          # 运动差分历史作废 -> 下帧重找"在动的"
                self._no_motion_n = 0
                hit["stuck_reset"] = True
                # 2026-11-23: 站桩打怪/门禁暂停时角色本来就不动, 原来每 3 秒刷一条
                # (一次挂机 13 条)。改成 30 秒最多一条摘要, 复位逻辑照旧。
                if now - getattr(self, "_stuck_log_t", 0.0) >= 30.0:
                    self._stuck_log_t = now
                    print(f"[dot] 黄点 {self.dot_stuck_s:.1f}s 未移动 -> 清缓存重定位"
                          f"（累计第 {self._stuck_n} 次；站桩/暂停时不代表出问题）")
        else:
            self._stuck_since = 0.0
        self._last_pos = (hx, hy)
        return hit

    # ---------- 2. 两帧确认 ----------
    def feed(self, hit):
        """两帧确认制 -> (pos, confirmed); pos=None 表示当前无有效位置

        confirmed=True: 连续 frames 帧命中且累计位移 <= tol_px
        命中断档或位移超限 -> 重新累计 (不 confirmed 也返回最新 pos 供观察)
        """
        if hit is None:
            self._hits.clear()
            self._confirmed = None
            return None, False
        pos = (hit["x"], hit["y"])
        if self._hits:
            lx, ly = self._hits[-1]
            if (pos[0] - lx) ** 2 + (pos[1] - ly) ** 2 > self.tol_px ** 2:
                self._hits.clear()      # 位移超限: 视为新位置重新累计
        self._hits.append(pos)
        if len(self._hits) >= self.frames:
            self._confirmed = pos
            return pos, True
        return pos, False

    @property
    def confirmed(self):
        return self._confirmed

    def reset(self):
        self._hits.clear()
        self._confirmed = None
        self._hist.clear()
        self._last_pos = None
        self._no_motion_n = 0


# ---------- 3. 底图对齐 (路线坐标映射) ----------
def align_base(crop, base) -> tuple:
    """实时裁剪与路线底图的原点偏移 -> (dx, dy, score)

    route_xy = dot_xy - (dx, dy); 任一侧为空返回 (0,0,-1)。
    尺寸相等 = 同源 (ROI 截取) 直接映射; 否则对小者 matchTemplate:
    底图 ⊂ 裁剪 -> 偏移为正; 裁剪 ⊂ 底图 -> 偏移取负。
    """
    if crop is None or base is None:
        return 0, 0, -1.0
    cg = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    bg = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY) if base.ndim == 3 else base
    ch, cw = cg.shape[:2]
    bh, bw = bg.shape[:2]
    if (ch, cw) == (bh, bw):
        return 0, 0, 1.0
    if bh <= ch and bw <= cw:
        res = cv2.matchTemplate(cg, bg, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return int(loc[0]), int(loc[1]), float(mx)
    if ch <= bh and cw <= bw:
        res = cv2.matchTemplate(bg, cg, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return -int(loc[0]), -int(loc[1]), float(mx)
    return 0, 0, -1.0        # 尺寸互斥 (一维超一维欠) 无法对齐
