# -*- coding: utf-8 -*-
"""怪物识别 —— 按 MIMI 原版管线逐项对齐。

原版管线:
    帧: 灰度 -> Canny(60,140) -> 缩到 0.25
    库帧: 直接 IMREAD_GRAYSCALE -> ×1.4 -> Canny -> 缩到 0.25
    补充帧: 直接 IMREAD_GRAYSCALE -> ×1.0 -> Canny -> 缩到 0.25
    匹配: TM_CCOEFF_NORMED -> 每模板左右镜像 -> 每模板最多 8 个命中
    ROI: (0,0,min(width,1920),min(height,1000))
    去重: IoU >= 0.20 或中心距 < 18px
    过滤: die 帧 + 小地图区域

这里不再加原版没有的 alpha 白底、边缘密度门槛、底部比例截断或每怪帧数上限。
MIMI 的野猪配置还额外挂了 3 张无 alpha 补充模板；只有 2230102 会加载它们。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import sys
import threading
import time

import cv2
import numpy as np

from core.imgio import imread_u          # Windows 中文路径: cv2.imread 会读不出来

# masked_cos 的可靠性下限 (2026-11-22: 治'空对空=1.00'假框)
MIN_TPL_EDGES = 24      # 模板有效边缘像素下限
MIN_OVERLAP = 10        # 命中像素数下限


def auto_extract_anchor_feature(gray, alpha=None):
    """V4/03 §3.2: 用 Sobel 梯度能量在上半身找稳定锚点框。

    只对带 Alpha 的精灵图有意义；截屏模板没有透明边界，返回 None。
    """
    if gray is None or alpha is None:
        return None
    g = np.asarray(gray)
    a = np.asarray(alpha)
    if g.ndim != 2 or a.shape[:2] != g.shape[:2]:
        return None
    h, w = g.shape[:2]
    m = (a > 50).astype(np.uint8)
    if int(m.sum()) < 16:
        return None
    m = cv2.erode(m, np.ones((3, 3), np.uint8))
    if int(m.sum()) < 16:
        return None
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy) * m.astype(np.float32)
    fw = max(16, int(w * 0.32))
    fh = max(14, int(h * 0.32))
    fw = min(fw, w)
    fh = min(fh, h)
    top = mag[:max(1, int(h * 0.75)), :]
    if top.shape[0] < fh or w < fw:
        return None
    kernel = np.ones((fh, fw), dtype=np.float32)
    energy = cv2.filter2D(top, -1, kernel, borderType=cv2.BORDER_CONSTANT)
    _, _, _, loc = cv2.minMaxLoc(energy)
    fx = max(0, min(w - fw, int(loc[0]) - fw // 2))
    fy = max(0, min(h - fh, int(loc[1]) - fh // 2))
    return (fx, fy, fw, fh)
CANNY_LO = 60
CANNY_HI = 140
SCALE = 0.25                 # 帧和模板统一缩到 1/4 (MIMI 原值)
LIB_SCALE = 1.4              # **库帧**的尺寸修正 (MIMI 实测值)
SHOT_SCALE = 1.0             # **真实画面截的**模板: 已经是显示尺寸, 不动
GAME_ROI_W = 1920
GAME_ROI_H = 1000
MAX_PER_TPL = 8              # 一张模板一帧最多报几个命中
NMS_IOU = 0.35
NMS_GAP = 18.0

_CV_THREAD_LOCK = threading.Lock()

# MIMI 的 map_catalog 只在选中对应编号时，把这些原版补充图并入同一只怪。
# 它们是无 alpha 的真实画面尺寸模板，加载尺度固定为 1.0。
SUPPLEMENTAL_MOB_ASSETS = {
    "2230102": (
        "assets/monster_boar_left.png",
        "assets/monster_boar_right.png",
        "assets/monster_boar_hit.png",
    ),
}

# 死亡帧: die1__0.png / dief__3.png / die__1.png 都要挡掉
# 文件名总以 .png/.bmp 结尾, 原来的 (?:[_-]|$) 分支永远不成立 ->
# 单帧死亡模板 (die.png / stand_die.png) 会漏网, 现在把 "." 也算分隔。
DEATH_RE = re.compile(r"(?:^|[_-])die[a-z0-9]*(?=$|[_.-])", re.IGNORECASE)
# 真实画面截的模板 (保持 1.0): 程序截屏用 mob_/cap_/shot_, 手工命名也认 tpl_
SHOT_RE = re.compile(r"^(mob|cap|shot|tpl|screen)[_-]", re.IGNORECASE)

MOB_LIB_ENV = "KINGSMAN_MOB_DIR"


def find_assets_dir():
    """找 MIMI 原版补充模板目录，兼容源码与 PyInstaller 单文件包。"""
    cands = []
    try:
        cands.append(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets"))
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            cands.append(os.path.join(meipass, "assets"))
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands.extend((
            os.path.join(exe_dir, "assets"),
            os.path.join(exe_dir, "engine", "assets"),
        ))
    except Exception:  # noqa: BLE001
        pass
    cands.append(os.path.join(os.getcwd(), "assets"))
    for cand in cands:
        if cand and os.path.isdir(cand):
            return os.path.abspath(cand)
    return ""


def _has_img_subdir(path):
    """库根判据: 至少有一个子目录里含图片 (子目录名不以 _ 开头)"""
    try:
        for d in os.listdir(path):
            if d.startswith("_"):
                continue
            p = os.path.join(path, d)
            if not os.path.isdir(p):
                continue
            for f in os.listdir(p)[:50]:
                if f.lower().endswith((".png", ".bmp")):
                    return True
    except OSError:
        pass
    return False


def _looks_like_mob_dir(path):
    """这个目录自己就是"一只怪"的帧目录 (直接含图片) 而不是库根目录"""
    try:
        for f in os.listdir(path)[:50]:
            if f.lower().endswith((".png", ".bmp")):
                return True
    except OSError:
        pass
    return False


def find_lib(cfg=None):
    """按优先级找怪物库根目录 (MIMI 的做法, 打包/移动后也不会静默丢):
    环境变量 -> exe 同级/mob -> 上一级/mob -> 上两级/mob -> cwd/mob -> cfg.mob.lib_dir
    返回 `.../mob/_frames` 的绝对路径; 找不到返回 ""
    """
    cands = []
    env = os.environ.get(MOB_LIB_ENV)
    if env:
        cands.append(env)
    if cfg:
        v = str(((cfg.get("mob") or {}).get("lib_dir")) or "").strip()
        if v:
            cands.append(v)
    bases = []
    try:
        bases.append(os.path.dirname(os.path.abspath(sys.executable)))
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            bases.append(meipass)
    except Exception:  # noqa: BLE001
        pass
    bases.append(os.getcwd())
    for b in list(bases):
        bases.append(os.path.dirname(b))
        bases.append(os.path.dirname(os.path.dirname(b)))
    for c in list(cands):
        cands.append(os.path.join("mob", c))          # 配置里只有名字
    for b in bases:
        cands.append(os.path.join(b, "mob"))
        cands.append(os.path.join(b, "mob", "_frames"))
        # 新默认: 纯自截图库 (mob/shots/_frames)。没有它, 配置一丢就再也找不到库。
        cands.append(os.path.join(b, "mob", "shots", "_frames"))
        cands.append(os.path.join(b, "mob", "shots"))
    for c in cands:
        c = os.path.expanduser(str(c))
        if not c:
            continue
        if os.path.basename(c.rstrip("/\\")) != "_frames":
            sub = os.path.join(c, "_frames")
            if os.path.isdir(sub):
                return os.path.abspath(sub)
        if os.path.isdir(c) and os.path.basename(c.rstrip("/\\")) == "_frames":
            return os.path.abspath(c)
        # 2026-10-27: 目录本身就可以是库 (如 ...\images, 子目录 = 怪物名, 内含 bmp/png)
        # 判据只看"有没有含图片的子目录"; 库根里散落的截图/说明图不影响判定
        if os.path.isdir(c) and _has_img_subdir(c):
            return os.path.abspath(c)
        # 配置里可能是 ".../mob/_frames/2230102_野猪" -> 截取 mob/ 之后重新定位
        m = re.search(r"(?:^|[\\/])(mob[\\/].*)$", c)
        if m:
            tail = m.group(1)
            for b in bases:
                p = os.path.join(b, tail)
                if os.path.isdir(p):
                    return os.path.abspath(p)
    return ""


class MimiMobDetector:
    """接口与 MobDetector 兼容: .detect(frame) -> [{name,x,y,w,h,box,conf}] (x/y=左上角)"""

    def __init__(self, root, threshold=0.50, mirror=True, max_per_tpl=MAX_PER_TPL,
                 canny_lo=CANNY_LO, canny_hi=CANNY_HI, scale=SCALE,
                 lib_scale=LIB_SCALE, shot_scale=SHOT_SCALE,
                 selected_only=True, verbose=True, max_templates=400,
                 max_per_mob=0, only=None, exclude=None, roi=None,
                 skip_bottom=0.0, min_tpl=20, thresholds=None,
                 supplemental_assets=False, workers=0,
                 color_dist=0.0, edge_min=0.0, confirm_frames=0,
                 local_search=True, full_every=3, local_pad=60,
                 color_spread=0.0, scan_split=2, stale_ms=120,
                 use_mask=False, match_metric="ccoeff", scales_map=None,
    vote_min=2, vote_r=14.0,
    palette_min=0.0, grad_min=0.0, color_corr_min=0.55,
                 auto_scale=False, sprite_scale=3.0, native_scale=1.1,
                 scales=None, confirm_gap_ms=200,
                 nms_iou=None, nms_gap=None,
                 pyramid=False, pyramid_scale=0.6,
                 pyramid_threshold=None, pyramid_fallback=False,
                 **_ignored):
        self.root = root
        self.threshold = float(threshold)
        self.mirror = bool(mirror)
        self.max_per_tpl = max(1, int(max_per_tpl))
        self.nms_iou = float(NMS_IOU if nms_iou is None else nms_iou)
        self.nms_gap = float(NMS_GAP if nms_gap is None else nms_gap)
        self.pyramid = bool(pyramid)
        try:
            _ps = float(pyramid_scale)
        except (TypeError, ValueError):
            _ps = 0.6
        self.pyramid_scale = min(0.8, max(0.3, _ps))
        self.pyramid_threshold = (None if pyramid_threshold is None
                                  else float(pyramid_threshold))
        self.pyramid_fallback = bool(pyramid_fallback)
        self.canny_lo = int(canny_lo)
        self.canny_hi = int(canny_hi)
        self.scale = float(scale) if scale else SCALE
        self.lib_scale = float(lib_scale or LIB_SCALE)
        self.shot_scale = float(shot_scale or SHOT_SCALE)
        self.selected_only = bool(selected_only)
        self.verbose = bool(verbose)
        self.max_templates = int(max_templates or 0)
        # 三层校验 (对齐麦嘟嘟): 颜色最大通道差 / 边缘 IoU / 连续确认帧
        self.color_dist = float(color_dist or 0.0)
        self.edge_min = float(edge_min or 0.0)
        self.confirm_frames = int(confirm_frames or 0)
        if self.confirm_frames == 1:
            self.confirm_frames = 0      # 1 帧 = 不确认
        self.max_per_mob = int(max_per_mob or 0)
        # ---- 局部优先搜索 (照 ADS 的两段搜索 find_pattern_sqdiff) ----
        # 怪不会瞬移: 下一帧先在"上次命中处"附近找, 命中就不用全图扫。
        # full_every 兜底: 每 N 次对该模板做一次全图, 免得新刷出来的怪一直看不见。
        self.local_search = bool(local_search)
        self.full_every = max(1, int(full_every or 1))
        self.local_pad = max(8, int(local_pad or 60))
        self._hit_cache = {}          # 模板名 -> 上次命中中心 (small 坐标)
        self._scan_n = {}             # 模板名 -> 已扫次数
        self.local_hits = 0           # 统计: 局部命中次数
        self.full_scans = 0           # 统计: 全图扫描次数
        # ---- 颜色纯度下限 (照 ADS 的 min_color_spread): 过滤云/雾/灰块 ----
        self.min_color_spread = float(color_spread or 0.0)
        # ---- 掩码匹配 (2026-11-16) ----
        # 库图是"透明底/纯色底"的精灵图, 背景在游戏画面里根本不存在:
        # 不掩掉就会拿纯黑/纯灰去和棕色岩石做相关 -> 只匹配到"眼睛那一小块"。
        self.use_mask = bool(use_mask)
        # 每只怪自己的库尺度 (素材帧原生尺寸不统一, 全局一个值必错一半)
        self.scales_map = dict(scales_map or {})
        # 多模板投票 (压误报): 同一点需要 >=vote_min 张不同模板作证
        self.vote_min = int(vote_min or 0)
        self.vote_r = float(vote_r or 14.0)
        # 结构闸: 调色板一致性 / 梯度方向一致性
        self.palette_min = float(palette_min or 0.0)
        self.grad_min = float(grad_min or 0.0)
        # 麦嘟嘟口径: HSV 逐像素相关性 (map.json 的 monster_color_corr_threshold)
        self.color_corr_min = float(color_corr_min or 0.0)
        self._tpl_meta = {}      # idx -> (gray_u8, mask_u8, hist)
        self._small_bgr = None   # 当前帧的彩色小图 (按 self.scale 缩放)
        self.match_metric = str(match_metric or "masked_ccorr").lower()
        # 自动选缩放: 动作帧是原生尺寸(≈画面里的怪), 局部特征图是小图(需要放大)
        self.auto_scale = bool(auto_scale)
        self.sprite_scale = float(sprite_scale or 3.0)
        self.native_scale = float(native_scale or 1.1)
        self.scale_pick = {}      # 文件名 -> 实际用的 k (诊断用)
        # 多尺度: 画面里同一只怪在不同姿态下宽度差 2 倍以上 (55~135px),
        # 单尺度模板只能覆盖其中一部分 -> 每个倍率各存一份模板
        try:
            _sc = [float(x) for x in (scales or [1.0]) if float(x) > 0]
        except Exception:  # noqa: BLE001
            _sc = [1.0]
        self.scales = _sc or [1.0]
        # 连续帧确认的"同一批"判定窗口: 扫描变慢后 (0.4s/帧) 原来固定的 0.2s 会让确认失效
        try:
            self.confirm_gap_s = max(0.05, float(confirm_gap_ms or 200) / 1000.0)
        except (TypeError, ValueError):
            self.confirm_gap_s = 0.2
        self._band_bin = None     # 当前帧的二值边缘图 (掩码余弦用)
        self._win_cache = {}      # (tw,th) -> 窗口边缘数图
        # ---- 模板轮转: 每帧只扫 1/scan_split 的模板帧, 其余用上一帧结果补 ----
        self.scan_split = max(1, int(scan_split or 1))
        self.stale_s = max(0.0, float(stale_ms or 0) / 1000.0)
        self._rr = 0
        self._prev_out = []
        self._prev_t = 0.0
        self.carry_hits = 0
        self.only = str(only).strip() if only else ""
        # 小地图等"不要报框"的区域: [(x1,y1,x2,y2), ...]
        self.exclude = [tuple(int(v) for v in r) for r in (exclude or [])]
        # MIMI 原版只检查 roi_game=(0,0,1920,1000)；默认不再额外截断底部。
        self.roi = tuple(int(v) for v in roi) if roi else None
        self.skip_bottom = float(skip_bottom or 0.0)
        self.min_tpl = int(min_tpl or 0)
        # 每只怪可单独设阈值: {怪名/编号/目录名: 阈值} (照 MIMI 的 monster_profiles)
        self.thresholds = dict(thresholds or {})
        self.supplemental_assets = bool(supplemental_assets)
        requested_workers = int(workers or 0)
        if requested_workers <= 0:
            # 2026-11-23: 默认从 "cpu//2 (最多 8)" 降到 **2**。
            # 实测 20 核机器上 8 workers 时, 单次扫描 CPU = 墙钟 × 8
            # (用户机 [perf] cpu=750~810%, 即整机被扫描吃满);
            # 模板级并行让 OpenCV 每线程单线程化, 但 worker 数直接线性放大 CPU。
            requested_workers = max(1, min(4, int(os.environ.get(
                "KINGSMAN_MOB_WORKERS", "0") or 0) or 2))
        self.workers = max(1, requested_workers)
        self._executor = (
            ThreadPoolExecutor(max_workers=self.workers,
                               thread_name_prefix="mob-match")
            if self.workers > 1 else None
        )
        self._closed = False
        self.templates = []          # [(怪名, 边缘图, 阈值, 缩放, 来源标记, 平均色BGR)]
        self._prepared_templates = []
        self.names = []
        self.count = 0
        self._full_every = 1
        self.loaded_dirs = []
        self.loaded_files = []
        self.bad_files = []
        self.dup_files = []
        self.skipped = 0
        self.template_meta = {}
        self._hist = []              # 上一帧框中心 (连续帧确认用)
        self._last_t = 0.0
        self.reload()

    # ---------------- 库目录 ----------------
    @staticmethod
    def dir_code(d):
        return d.split("_", 1)[0] if "_" in d else d

    @staticmethod
    def dir_match(sel, d):
        if sel == d or sel == MimiMobDetector.dir_code(d):
            return True
        if d.startswith(sel + "_"):
            return True
        # 纯名字(没有编号)也要能反查到"<编号>_<名字>"的目录
        return (not any(ch.isdigit() for ch in str(sel))) and d.endswith("_" + sel)

    def _pick_dirs(self):
        if not os.path.isdir(self.root):
            return []
        dirs = sorted(d for d in os.listdir(self.root)
                      if os.path.isdir(os.path.join(self.root, d))
                      and not d.startswith("_"))
        if self.only:
            return [d for d in dirs if self.dir_match(self.only, d)]
        if not self.selected_only:
            return dirs
        try:
            sel = json.load(open(os.path.join(self.root, "_selected.json"),
                                 encoding="utf-8")) or []
        except Exception:  # noqa: BLE001
            sel = []
        if not sel:
            if self.verbose:
                print("[mob] 本图怪清单是空的 -> 不加载模板 "
                      "(去「怪物识别」页点「按攻略库重建清单」或搜索「＋加入本图」)")
            return []
        keep = [d for d in dirs if any(self.dir_match(str(s), d) for s in sel)]
        if not keep and self.verbose:
            print(f"[mob] 本图怪清单 {sel[:6]} 在帧库里一个都对不上 -> 不加载模板")
        return keep

    # ---------------- 加载 ----------------
    def reload(self):
        self.templates = []
        self.names = []
        self.loaded_dirs = []
        self.loaded_files = []
        self.bad_files = []
        self.dup_files = []
        self.skipped = 0
        dirs = self._pick_dirs() or [None]
        seen = set()
        for d in dirs:
            base = self.root if d is None else os.path.join(self.root, d)
            if not os.path.isdir(base):
                continue
            n = 0

            def _rank(fn):
                a = fn.split("__")[0].lower()
                if SHOT_RE.match(fn):          # 真实画面截的优先 (一定是显示尺寸)
                    return -1
                if a.startswith("stand"):
                    return 0
                if a.startswith(("move", "fly", "chase", "jump")):
                    return 1
                if a.startswith("hit"):
                    return 2
                if a.startswith("regen"):
                    return 3
                return 4

            # 每只怪可手动勾选"参与识别"的图: _off.json 里列出**不参与**的文件名
            _off = set()
            try:
                import json as _json
                _off = set(_json.load(open(os.path.join(base, "_off.json"),
                                           encoding="utf-8")) or [])
            except Exception:  # noqa: BLE001
                _off = set()
            for f in sorted(os.listdir(base), key=lambda z: (_rank(z), z)):
                if not f.lower().endswith((".png", ".bmp")):   # BMP 也支持
                    continue
                if f in _off:                  # 用户取消勾选 -> 不参与识别
                    self.skipped += 1
                    continue
                if DEATH_RE.search(f):         # **死亡帧一律不要**
                    self.skipped += 1
                    self.bad_files.append((d or "(根目录)", f, "死亡帧"))
                    continue
                if self.max_templates and len(self.templates) >= self.max_templates:
                    break
                if self.max_per_mob and n >= self.max_per_mob:
                    break
                fp = os.path.join(base, f)
                # 一次读 BGRA: 灰度给 Canny, alpha 当掩码 (透明底必须排除)
                _bgra = imread_u(fp, cv2.IMREAD_UNCHANGED)
                if _bgra is None:
                    g = imread_u(fp, cv2.IMREAD_GRAYSCALE)
                else:
                    g = None
                if _bgra is None and g is None:
                    self.skipped += 1
                    continue
                _tpl_mask = None
                _anchor = None
                if _bgra is not None:
                    if _bgra.ndim == 3 and _bgra.shape[2] == 4:
                        g = cv2.cvtColor(cv2.cvtColor(_bgra, cv2.COLOR_BGRA2BGR),
                                         cv2.COLOR_BGR2GRAY)
                        _al = _bgra[:, :, 3]
                        if float((_al < 8).mean()) > 0.08:
                            _tpl_mask = (_al > 8).astype(np.uint8) * 255
                            try:
                                _anchor = auto_extract_anchor_feature(g, _al)
                            except Exception:      # noqa: BLE001
                                _anchor = None
                    elif _bgra.ndim == 3:
                        g = cv2.cvtColor(_bgra, cv2.COLOR_BGR2GRAY)
                    else:
                        g = _bgra
                if g is None:
                    self.skipped += 1
                    continue
                if self.min_tpl and min(g.shape[:2]) < self.min_tpl:
                    self.skipped += 1            # 太小 -> 没有辨识力 (MIMI: <20 跳过)
                    self.bad_files.append((d or "(根目录)", f, "模板太小"))
                    continue
                shot = bool(SHOT_RE.match(f))
                # 库帧 ×1.4 修正渲染尺寸; 截屏帧 ×1.0
                k = self.shot_scale if shot else self.lib_scale
                if not shot and self.scales_map:
                    _ck = self.scales_map.get(str(d)) or \
                        self.scales_map.get(self.dir_code(str(d)))
                    if _ck:
                        try:
                            k = float(_ck)
                        except (TypeError, ValueError):
                            pass
                # 自动尺度: 动作帧原生尺寸(≥50px) 走 native_scale;
                # 局部特征小图(<50px) 走 sprite_scale —— 两种库混放也能各按各的
                if self.auto_scale and not shot:
                    _w0 = g.shape[1]
                    k = (self.native_scale if _w0 >= 50
                         else self.sprite_scale)
                    self.scale_pick[f] = k
                if abs(k - 1.0) > 1e-6:
                    # 像素画放大: 大倍率必须最近邻 (CUBIC 会把边缘糊掉 -> 与实景渲染对不上)
                    _interp = (cv2.INTER_NEAREST if k >= 1.5
                               else (cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA))
                    g = cv2.resize(g, None, fx=k, fy=k, interpolation=_interp)
                if min(g.shape[:2]) < 8:
                    self.skipped += 1
                    continue
                edges = cv2.Canny(g, self.canny_lo, self.canny_hi)
                if abs(self.scale - 1.0) > 1e-6:
                    edges = cv2.resize(edges, None, fx=self.scale, fy=self.scale,
                                       interpolation=cv2.INTER_AREA)
                if edges is None or min(edges.shape[:2]) < 3:
                    self.skipped += 1
                    continue
                # 掩码按同样倍数缩放 (最近邻, 保持二值)
                _mask = None
                if self.use_mask:
                    if _tpl_mask is not None:
                        _mask = cv2.resize(_tpl_mask,
                                           (edges.shape[1], edges.shape[0]),
                                           interpolation=cv2.INTER_NEAREST)
                    else:
                        # 无 alpha (纯色底): 用"边角众色"当背景生成掩码
                        _c = imread_u(fp, cv2.IMREAD_COLOR)
                        if _c is not None:
                            if abs(k - 1.0) > 1e-6:
                                _c = cv2.resize(_c, None, fx=k, fy=k,
                                                interpolation=(cv2.INTER_CUBIC
                                                               if k > 1
                                                               else cv2.INTER_AREA))
                            _b = np.concatenate([_c[0, :], _c[-1, :],
                                                 _c[:, 0], _c[:, -1]], axis=0)
                            _u, _cnt = np.unique(_b.reshape(-1, 3), axis=0,
                                                 return_counts=True)
                            _bg = _u[np.argmax(_cnt)]
                            _df = np.abs(_c.astype(np.int16)
                                         - _bg.astype(np.int16)).max(axis=2)
                            _m0 = (_df > 18).astype(np.uint8) * 255
                            _mask = cv2.resize(_m0,
                                               (edges.shape[1], edges.shape[0]),
                                               interpolation=cv2.INTER_NEAREST)
                    if _mask is not None:
                        _mask = (_mask > 127).astype(np.uint8) * 255
                        # 掩码太稀(<8%) 说明没抠出来 -> 退回不掩(等价旧行为)
                        if float((_mask > 0).mean()) < 0.08:
                            _mask = None
                # 全零边缘图: TM_CCOEFF_NORMED 的方差为 0 -> 归一化后恒 1.0,
                # 会沿整个画面刷出 conf=1.0 的假怪 (比真怪还"准")。直接丢弃。
                if cv2.countNonZero(edges) < 4:
                    self.skipped += 1
                    self.bad_files.append((d or "(根目录)", f, "无边缘(全零)"))
                    continue
                # 颜色复核用的"模板平均色": 用同一张图的彩色版, 同倍率缩放,
                # 只统计非黑像素 (黑底/描边会把平均值拉低)
                _mean_bgr = None
                if True:      # 总是算: color_diff 要能输出才能标定阈值
                    try:
                        _c = imread_u(fp, cv2.IMREAD_COLOR)
                        if _c is not None:
                            if abs(k - 1.0) > 1e-6:
                                _c = cv2.resize(_c, None, fx=k, fy=k,
                                                interpolation=(cv2.INTER_CUBIC
                                                               if k > 1
                                                               else cv2.INTER_AREA))
                            _flat = _c.reshape(-1, 3)
                            _keep = _flat.max(axis=1) > 12
                            if _keep.sum() >= 8:
                                _mean_bgr = _flat[_keep].mean(axis=0)
                            else:
                                _mean_bgr = _flat.mean(axis=0)
                    except Exception:  # noqa: BLE001
                        _mean_bgr = None
                # 去重按**边缘图内容** (MIMI: sha1(边缘图)) —— 内容相同才算重复
                try:
                    _h = hashlib.sha1(edges.tobytes()).digest()
                except Exception:  # noqa: BLE001
                    _h = b""
                signature = (name := (d if d else os.path.splitext(f)[0]),
                             edges.shape, _h)
                if _h and signature in seen:
                    self.skipped += 1
                    self.dup_files.append((d or "(根目录)", f))
                    continue
                seen.add(signature)
                # **每只怪可单独设阈值** (MIMI 的 monster_profiles): 按目录名/编号/名字查
                thr = self.threshold
                if self.thresholds:
                    for key in (d, self.dir_code(d or ""), name):
                        if key and str(key) in self.thresholds:
                            try:
                                thr = float(self.thresholds[str(key)])
                            except Exception:  # noqa: BLE001
                                pass
                            break
                source = f + ("(截屏×1.0)" if shot else "×%g" % k)
                if not hasattr(self, "_tpl_masks"):
                    self._tpl_masks = {}
                for _si, _sm in enumerate(self.scales):
                    _e2, _m2 = edges, _mask
                    if abs(_sm - 1.0) > 1e-6:
                        _e2 = cv2.resize(edges, None, fx=_sm, fy=_sm,
                                         interpolation=cv2.INTER_AREA)
                        if _mask is not None:
                            _m2 = (cv2.resize(_mask, (_e2.shape[1], _e2.shape[0]),
                                              interpolation=cv2.INTER_NEAREST) > 127
                                   ).astype(np.uint8) * 255
                    if _e2 is None or min(_e2.shape[:2]) < 3:
                        continue
                    if cv2.countNonZero(_e2) < 4:
                        continue
                    _src = source if _si == 0 else f"{source}|s{_sm:g}"
                    _idx = len(self.templates)
                    self.templates.append((name, _e2, thr, self.scale, _src,
                                           _mean_bgr))
                    self.template_meta[_idx] = {
                        "idx": _idx, "name": name, "source": f,
                        "source_type": ("sprite" if _tpl_mask is not None
                                        else "screenshot"),
                        "has_alpha": bool(_tpl_mask is not None),
                        "anchor": _anchor, "scale": float(_sm),
                    }
                    self._tpl_masks[_idx] = _m2
                    # 同尺度的灰度/掩码/直方图 (给调色板 + 梯度闸用)
                    try:
                        _gs = None
                        if locals().get("_c") is not None:
                            _gg = cv2.cvtColor(_c[:, :, :3], cv2.COLOR_BGR2GRAY)
                            _f2 = (float(_e2.shape[1]) / max(1, _gg.shape[1]))
                            if abs(_f2 - 1.0) > 1e-6:
                                _gg = cv2.resize(_gg, (_e2.shape[1], _e2.shape[0]),
                                                 interpolation=cv2.INTER_AREA)
                            _gs = _gg
                        _mm = _m2
                        _hist = None
                        if _c is not None:
                            _cc = _c
                            if _cc.shape[1] != _e2.shape[1] or \
                                    _cc.shape[0] != _e2.shape[0]:
                                _cc = cv2.resize(_cc, (_e2.shape[1], _e2.shape[0]),
                                                 interpolation=cv2.INTER_AREA)
                            _hsv = cv2.cvtColor(_cc[:, :, :3], cv2.COLOR_BGR2HSV)
                            _sel = (_mm > 0) if _mm is not None else \
                                np.ones(_e2.shape[:2], bool)
                            if int(_sel.sum()) >= 12:
                                _hist = cv2.calcHist(
                                    [_hsv], [0, 1], _sel.astype(np.uint8),
                                    [12, 4], [0, 180, 0, 256]).astype(np.float32)
                                _hist /= max(1.0, float(_hist.sum()))
                        # 第 4 项: 同尺度彩色缩略图 (HSV 相关性用)
                        _clr = None
                        if _c is not None:
                            _cc2 = _c[:, :, :3]
                            if _cc2.shape[1] != _e2.shape[1] or \
                                    _cc2.shape[0] != _e2.shape[0]:
                                _cc2 = cv2.resize(
                                    _cc2, (_e2.shape[1], _e2.shape[0]),
                                    interpolation=cv2.INTER_AREA)
                            _clr = _cc2
                        self._tpl_meta[_idx] = (_gs, _mm, _hist, _clr)
                    except Exception:  # noqa: BLE001
                        self._tpl_meta[_idx] = (None, _m2, None, None)
                    self.loaded_files.append((name, _src, self.scale,
                                              _e2.shape[1], _e2.shape[0]))
                    n += 1

            # MIMI: 选中 2230102 时额外并入三张无 alpha 的原版野猪模板。
            if d and self.supplemental_assets:
                for rel in SUPPLEMENTAL_MOB_ASSETS.get(self.dir_code(d), ()):
                    assets_dir = find_assets_dir()
                    fp = os.path.join(assets_dir, rel.split("/", 1)[-1]) if assets_dir else ""
                    g = imread_u(fp, cv2.IMREAD_GRAYSCALE) if fp else None
                    if g is None:
                        self.skipped += 1
                        self.bad_files.append((d, os.path.basename(rel), "补充模板缺失"))
                        continue
                    if self.max_templates and len(self.templates) >= self.max_templates:
                        break
                    if self.max_per_mob and n >= self.max_per_mob:
                        break
                    if self.min_tpl and min(g.shape[:2]) < self.min_tpl:
                        self.skipped += 1
                        self.bad_files.append((d, os.path.basename(rel), "模板太小"))
                        continue
                    edges = cv2.Canny(g, self.canny_lo, self.canny_hi)
                    if abs(self.scale - 1.0) > 1e-6:
                        edges = cv2.resize(edges, None, fx=self.scale, fy=self.scale,
                                           interpolation=cv2.INTER_AREA)
                    if edges is None or min(edges.shape[:2]) < 3:
                        self.skipped += 1
                        continue
                    if cv2.countNonZero(edges) < 4:      # 同上: 全零边缘模板丢弃
                        self.skipped += 1
                        self.bad_files.append((d, os.path.basename(rel),
                                               "无边缘(全零)"))
                        continue
                    digest = hashlib.sha1(edges.tobytes()).digest()
                    signature = (d, edges.shape, digest)
                    if signature in seen:
                        self.skipped += 1
                        self.dup_files.append((d, os.path.basename(rel)))
                        continue
                    seen.add(signature)
                    thr = self.threshold
                    for key in (d, self.dir_code(d)):
                        if self.thresholds and str(key) in self.thresholds:
                            try:
                                thr = float(self.thresholds[str(key)])
                            except Exception:  # noqa: BLE001
                                pass
                            break
                    source = os.path.basename(rel) + "(MIMI补充×1.0)"
                    # 颜色复核用的平均色: 这一支以前没算 -> UnboundLocalError
                    # (用 864 素材库载入 2230102_野猪 就崩)
                    _bgr2 = None
                    try:
                        _c2 = imread_u(fp, cv2.IMREAD_COLOR)
                        if _c2 is not None:
                            if abs(self.scale - 1.0) > 1e-6:
                                _c2 = cv2.resize(_c2, None, fx=self.scale,
                                                 fy=self.scale,
                                                 interpolation=cv2.INTER_AREA)
                            _f2 = _c2.reshape(-1, 3)
                            _k2 = _f2.max(axis=1) > 12
                            _bgr2 = (_f2[_k2].mean(axis=0) if _k2.sum() >= 8
                                     else _f2.mean(axis=0))
                    except Exception:  # noqa: BLE001
                        _bgr2 = None
                    self.templates.append((d, edges, thr, self.scale, source,
                                           _bgr2))
                    self.template_meta[len(self.templates) - 1] = {
                        "idx": len(self.templates) - 1, "name": d,
                        "source": fp, "source_type": "screenshot",
                        "has_alpha": False, "anchor": None, "scale": 1.0,
                    }
                    self.loaded_files.append((d, source, self.scale,
                                              edges.shape[1], edges.shape[0]))
                    n += 1
            if n:
                self.loaded_dirs.append((d or "(根目录)", n))
                if d and d not in self.names:
                    self.names.append(d)
        self.count = len(self.templates)
        def _pair(tpl, msk, flip=False, idx=None):
            _gr = None
            try:
                if idx is not None:
                    _gr = (self._tpl_meta.get(idx) or (None,))[0]
            except Exception:  # noqa: BLE001
                _gr = None
            if flip:
                tpl = cv2.flip(tpl, 1)
                msk = cv2.flip(msk, 1) if msk is not None else None
                if _gr is not None:
                    _gr = cv2.flip(_gr, 1)
            return (tpl, msk, idx, _gr)

        _masks = getattr(self, "_tpl_masks", {}) or {}
        if self.mirror:
            self._prepared_templates = [
                (f"{name}#{_i}", name,
                 (_pair(tpl, _masks.get(_i), idx=_i),
                  _pair(tpl, _masks.get(_i), True, idx=_i)), thr, _mean)
                for _i, (name, tpl, thr, _sc, _src, _mean)
                in enumerate(self.templates)
            ]
        else:
            self._prepared_templates = [
                (f"{name}#{_i}", name,
                 (_pair(tpl, _masks.get(_i), idx=_i),), thr, _mean)
                for _i, (name, tpl, thr, _sc, _src, _mean)
                in enumerate(self.templates)
            ]
        self._pyramid_by_key = {}
        if self.pyramid:
            for _key, _name, _oriented, _thr, _mean in self._prepared_templates:
                _new = []
                for _ent in _oriented:
                    _tpl, _msk, _idx, _gr = (_ent[0], _ent[1],
                                             _ent[2] if len(_ent) > 2 else None,
                                             _ent[3] if len(_ent) > 3 else None)
                    _ct = cv2.resize(
                        _tpl, None, fx=self.pyramid_scale,
                        fy=self.pyramid_scale, interpolation=cv2.INTER_AREA)
                    _cm = None
                    if _msk is not None:
                        _cm = cv2.resize(
                            _msk, (_ct.shape[1], _ct.shape[0]),
                            interpolation=cv2.INTER_NEAREST)
                    _cg = None
                    if _gr is not None:
                        _cg = cv2.resize(
                            _gr, (_ct.shape[1], _ct.shape[0]),
                            interpolation=cv2.INTER_AREA)
                    if min(_ct.shape[:2]) >= 3:
                        _new.append((_ct, _cm, _idx, _cg))
                if _new:
                    _cth = (self.pyramid_threshold
                            if self.pyramid_threshold is not None
                            else max(0.25, float(_thr) * 0.75))
                    self._pyramid_by_key[_key] = (
                        _key, _name, tuple(_new), _cth, _mean)
        if self.verbose:
            _d = ", ".join(f"{k}×{v}" for k, v in self.loaded_dirs[:8])
            print(f"[mob] MIMI 引擎: {self.count} 张模板 ({len(self.loaded_dirs)} 种) "
                  f"阈值={self.threshold:.2f} 库帧×{self.lib_scale:g}/截屏×{self.shot_scale:g} "
                  f"缩放={self.scale} 镜像={self.mirror}"
                  + (f" | {_d}" if _d else "")
                  + (f" | 跳过死亡帧{sum(1 for b in self.bad_files if b[2]=='死亡帧')}"
                     if any(b[2] == "死亡帧" for b in self.bad_files) else "")
                  + (f" | 跳过重复{len(self.dup_files)}" if self.dup_files else "")
                  + (f" | 跳过其他{self.skipped}" if self.skipped and not self.bad_files else ""))
        return self.count

    def __bool__(self):
        return bool(self.templates)

    def close(self):
        """Release match workers without changing detector results."""
        if self._closed:
            return
        self._closed = True
        executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)

    # ---------------- 检测 (MIMI 原版: 单段全图) ----------------
    def _edges_of(self, frame):
        g = frame if frame.ndim == 2 else cv2.cvtColor(frame[:, :, :3], cv2.COLOR_BGR2GRAY)
        e = cv2.Canny(g, self.canny_lo, self.canny_hi)
        if abs(self.scale - 1.0) > 1e-6:
            e = cv2.resize(e, None, fx=self.scale, fy=self.scale,
                           interpolation=cv2.INTER_AREA)
        return e

    def _in_exclude(self, box):
        """框**大部分**落在排除区(小地图)里 -> 丢"""
        if not self.exclude:
            return False
        x, y, w, h = box
        area = max(1, w * h)
        for (x1, y1, x2, y2) in self.exclude:
            ix1, iy1 = max(x, x1), max(y, y1)
            ix2, iy2 = min(x + w, x2), min(y + h, y2)
            if max(0, ix2 - ix1) * max(0, iy2 - iy1) >= 0.5 * area:
                return True
        return False

    def _roi_of(self, frame):
        """返回 MIMI 的游戏画面 ROI；默认 (0,0,min(w,1920),min(h,1000))。"""
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = (self.roi if self.roi else
                          (0, 0, min(w, GAME_ROI_W), min(h, GAME_ROI_H)))
        if self.skip_bottom > 0:
            y2 = min(y2, int(h * (1.0 - self.skip_bottom)))
        return max(0, x1), max(0, y1), min(w, x2), min(h, y2)

    def _pick_batch(self):
        """选本轮要扫的模板 (轮转); 返回 (batch, 被跳过那一半的 key 集合)"""
        prepared = self._prepared_templates
        if self.scan_split <= 1 or len(prepared) < 4:
            return prepared, None
        k = self._rr % self.scan_split
        self._rr += 1
        batch = prepared[k::self.scan_split]
        skipped = {p[0] for i, p in enumerate(prepared)
                   if i % self.scan_split != k}
        return batch, skipped

    def _window_sums(self, band_bin, tw, th, shape):
        """窗口内边缘像素数 (ones 模板 + TM_CCORR), 按 (tw,th) 缓存"""
        key = (tw, th)
        cur = self._win_cache.get(key)
        if cur is not None and cur.shape == shape:
            return cur
        ones = np.ones((th, tw), np.float32)
        try:
            cur = cv2.matchTemplate(band_bin, ones, cv2.TM_CCORR)
        except Exception:  # noqa: BLE001
            cur = np.zeros(shape, np.float32)
        self._win_cache[key] = cur
        return cur

    # ---------------- 运行期热更新（界面改阈值要立刻生效） ----------------
    def set_threshold(self, value, clear_overrides=True):
        try:
            self.threshold = float(value)
        except (TypeError, ValueError):
            return False
        if clear_overrides:
            # 每怪覆盖会盖住全局阈值 -> 用户调了"匹配相似度"却看不到效果就是这个
            self.thresholds = {}
        return True

    def apply_cfg(self, cfg: dict):
        """把最新的 mob 配置推到运行中的检测器（不重建、不重载模板）"""
        mo = dict(cfg or {})
        if mo.get("detect_conf") not in (None, ""):
            self.set_threshold(mo.get("detect_conf"),
                               clear_overrides=not bool(
                                   mo.get("use_per_mob_thresholds", False)))
        if mo.get("confirm_frames") is not None:
            try:
                n = int(mo.get("confirm_frames"))
                self.confirm_frames = 0 if n == 1 else max(0, n)
            except (TypeError, ValueError):
                pass
        for k, attr in (("color_dist", "color_dist"), ("edge_min", "edge_min"),
                        ("mimi_color_corr_min", "color_corr_min"),
                        ("mimi_grad_min", "grad_min"),
                        ("mimi_palette_min", "palette_min")):
            if mo.get(k) is not None and hasattr(self, attr):
                try:
                    setattr(self, attr, float(mo.get(k)))
                except (TypeError, ValueError):
                    pass
        return True

    def _scan_one(self, band, tpl, msk, threshold, gray_t=None,
                  x0=0, y0=0, band_bin=None, small_gray=None):
        """一张方向模板在一个区域里找峰 -> (resp, higher_better)

        掩码度量 = 二值余弦相似度 (自己算, 不用 OpenCV 带 mask 的归一化):
            num = Σ(模板边缘 ∩ 画面边缘)          (掩码外的模板像素置 0)
            den = sqrt(模板边缘数 × 窗口内边缘数)
        这样分数才是 [0,1] 且可跨模板比较; TM_CCORR_NORMED+mask 的分母口径会导致全部 <0.3。
        """
        metric = str(self.match_metric or "").lower()
        if metric == "gray_ccoeff":
            # 麦嘟嘟口径: 灰度 TM_CCOEFF_NORMED (与背景边缘多少无关)
            _g = (small_gray if small_gray is not None
                  else getattr(self, "_small_gray", None))
            _gt = gray_t if gray_t is not None else None
            if _g is not None and _gt is not None:
                try:
                    th0, tw0 = _gt.shape[:2]
                    if band.shape[0] >= th0 and band.shape[1] >= tw0:
                        sub = _g[y0:y0 + band.shape[0], x0:x0 + band.shape[1]]
                        if sub.shape[:2] == band.shape[:2]:
                            if msk is not None and self.use_mask:
                                try:
                                    return self._masked_gray_ccoeff(
                                        sub, _gt, msk), True
                                except Exception:      # noqa: BLE001
                                    pass
                            r = cv2.matchTemplate(sub, _gt,
                                                  cv2.TM_CCOEFF_NORMED)
                            return r.astype(np.float32), True
                except Exception:  # noqa: BLE001
                    pass
        if msk is not None and metric in ("masked_cos", "masked_ccorr"):
            tb = (tpl > 0).astype(np.float32)
            if msk is not None:
                tb = tb * (msk > 0).astype(np.float32)
            ib = band_bin if band_bin is not None else self._band_bin
            try:
                num = cv2.matchTemplate(ib, tb, cv2.TM_CCORR)
            except Exception:  # noqa: BLE001
                return np.zeros((1, 1), np.float32), True
            th, tw = tpl.shape
            tpl_e = float(tb.sum())
            if tpl_e <= 0:
                return num, True
            # 模板边缘太少 -> "空对空"也能得 1.00 (岩石/天空刷满分假框的根源)
            if tpl_e < MIN_TPL_EDGES:
                return np.full(num.shape, -1.0, np.float32), True
            win = self._window_sums(ib, tw, th, num.shape)
            den = np.sqrt(tpl_e * np.maximum(win, 1.0))
            score = (num / np.maximum(den, 1e-6)).astype(np.float32)
            # 实际重合的像素太少 -> 判死 (避免"窗口里只有几个边缘"凑出高分)
            score[num < MIN_OVERLAP] = -1.0
            return score, True
        if msk is not None and metric == "masked_sqdiff":
            resp = cv2.matchTemplate(band, tpl, cv2.TM_SQDIFF_NORMED, mask=msk)
            return resp, False
        resp = cv2.matchTemplate(band, tpl, cv2.TM_CCOEFF_NORMED)
        return resp, True

    @staticmethod
    def _masked_gray_ccoeff(sub, tmpl, mask):
        """灰度 NCC 的掩码版本。

        模板透明区在实景里不存在，不能拿它去和背景做归一化相关；这里只对
        mask>0 的像素计算模板均值/方差与窗口相关，分母用同一掩码下的局部
        灰度方差。返回值仍是 [-1,1]，可直接和阈值比较。
        """
        img = np.asarray(sub, dtype=np.float32)
        t = np.asarray(tmpl, dtype=np.float32)
        m = (np.asarray(mask) > 0).astype(np.float32)
        if m.shape[:2] != t.shape[:2]:
            m = cv2.resize(m, (t.shape[1], t.shape[0]),
                           interpolation=cv2.INTER_NEAREST)
        n = float(m.sum())
        if n < 8.0 or img.shape[0] < t.shape[0] or img.shape[1] < t.shape[1]:
            return cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        tmean = float((t * m).sum() / n)
        tm = (t - tmean) * m
        tvar = float((tm * tm).sum())
        if tvar <= 1e-6:
            return np.full((img.shape[0] - t.shape[0] + 1,
                            img.shape[1] - t.shape[1] + 1),
                           -1.0, np.float32)
        num = cv2.matchTemplate(img, tm, cv2.TM_CCORR)
        si = cv2.matchTemplate(img, m, cv2.TM_CCORR)
        si2 = cv2.matchTemplate(img * img, m, cv2.TM_CCORR)
        ivar = np.maximum(si2 - (si * si) / n, 0.0)
        den = np.sqrt(ivar * tvar)
        score = num / np.maximum(den, 1e-6)
        score[den <= 1e-6] = -1.0
        return np.clip(score, -1.0, 1.0).astype(np.float32)

    def _scan_region(self, small, oriented_templates, threshold,
                     x0=0, y0=0, x1=None, y1=None,
                     band_bin=None, small_gray=None, allow_gates=True):
        """在 small[y0:, x0:] 的区域里做匹配, 返回 (sx, sy, score, th, tw, iou)。

        坐标是 **small 的绝对坐标** (内部把区域偏移加回去), 全图扫描就是 x0=y0=0。
        """
        sh, sw = small.shape[:2]
        # 只扫给定窗口 (x0,y0)-(x1,y1); 不给边界 = 全图
        band = small[y0:(sh if y1 is None else min(sh, y1)),
                     x0:(sw if x1 is None else min(sw, x1))]
        bh, bw = band.shape[:2]
        peaks = []
        for _entry in oriented_templates:
            _gray_t = None
            if isinstance(_entry, tuple):
                tpl, msk = _entry[0], _entry[1]
                _idx = _entry[2] if len(_entry) >= 3 else None
                _gray_t = _entry[3] if len(_entry) >= 4 else None
            else:
                tpl, msk, _idx, _gray_t = _entry, None, None, None
            th, tw = tpl.shape[:2]
            if th > bh or tw > bw:
                continue
            try:
                resp, _higher = self._scan_one(
                    band, tpl, msk, threshold, gray_t=_gray_t, x0=x0, y0=y0,
                    band_bin=band_bin, small_gray=small_gray)
            except Exception:  # noqa: BLE001  (某些 OpenCV 不支持带掩码的该度量)
                try:
                    resp, _higher = self._scan_one(
                        band, tpl, None, threshold, gray_t=_gray_t,
                        x0=x0, y0=y0, band_bin=band_bin,
                        small_gray=small_gray)
                except Exception:  # noqa: BLE001
                    continue
            for _ in range(self.max_per_tpl):
                _mn, _mx, _mnl, _mxl = cv2.minMaxLoc(resp)
                if _higher:
                    score, loc = _mx, _mxl
                else:
                    score, loc = 1.0 - _mn, _mnl
                if score < threshold:
                    break
                sx, sy = loc
                # 边缘复核 (对齐 MONSTER_EDGE_SIMILARITY_THRESHOLD):
                # 边缘图二值化后的 IoU —— 与 TM_CCOEFF 不是同一个量, 专门治
                # "纹理结构像但没有怪轮廓" 的假匹配 (草地/木纹/栅栏)。
                _iou = 1.0
                # 注意: 局部搜索时坐标是 band 内的, 必须从 band 取块
                _patch = band[sy:sy + th, sx:sx + tw]
                if _patch.shape[:2] == (th, tw):
                    try:
                        _a = _patch > 0
                        _b = tpl > 0
                        if msk is not None:
                            _m = msk > 0
                            _a = _a & _m
                            _b = _b & _m
                        _u = int((_a | _b).sum())
                        _iou = float((_a & _b).sum()) / _u if _u else 0.0
                    except Exception:  # noqa: BLE001
                        _iou = 1.0
                _dead = -1.0 if _higher else 1.0   # 好=大写 -1, 好=小写 1
                if self.edge_min > 0 and _iou < self.edge_min:
                    y1 = max(0, sy - th // 2)
                    y2 = min(resp.shape[0], sy + th + th // 2)
                    x1 = max(0, sx - tw // 2)
                    x2 = min(resp.shape[1], sx + tw + tw // 2)
                    resp[y1:y2, x1:x2] = _dead   # 拉黑继续找下一个峰
                    continue
                # ---------------------------------------------------------
                # 结构闸 (替代"调阈值"): 调色板 + 梯度方向
                # ---------------------------------------------------------
                _meta = self._tpl_meta.get(_idx) if _idx is not None else None
                if (_meta is not None and allow_gates
                        and self._small_bgr is not None):
                    _g_t, _m_t, _h_t = _meta[0], _meta[1], _meta[2]
                    _clr_t = _meta[3] if len(_meta) > 3 else None
                    _ok = True
                    # 同坐标取彩色块 (band 与 _small_bgr 同一坐标系)
                    # 结构闸也用整帧 small 下的绝对坐标；局部扫描时 band 有
                    # x0/y0 偏移，漏加偏移会拿错画面并误杀真实命中。
                    _pc = self._small_bgr[y0 + sy:y0 + sy + th,
                                          x0 + sx:x0 + sx + tw]
                    if _pc.shape[:2] == (th, tw) and _pc.size:
                        _msel = (_m_t > 0) if _m_t is not None else \
                            np.ones((th, tw), bool)
                        if int(_msel.sum()) < 12:
                            _msel = np.ones((th, tw), bool)
                        # --- 1) 调色板一致性 ---
                        if self.palette_min > 0 and _h_t is not None:
                            try:
                                _hsv = cv2.cvtColor(_pc[:, :, :3],
                                                    cv2.COLOR_BGR2HSV)
                                _h_p = cv2.calcHist(
                                    [_hsv], [0, 1],
                                    _msel.astype(np.uint8),
                                    [12, 4], [0, 180, 0, 256]).astype(np.float32)
                                _h_p /= max(1.0, float(_h_p.sum()))
                                _corr = float(cv2.compareHist(
                                    _h_t, _h_p, cv2.HISTCMP_CORREL))
                                if _corr < self.palette_min:
                                    _ok = False
                            except Exception:  # noqa: BLE001
                                pass
                        # --- 1b) 麦嘟嘟口径: HSV 逐像素相关性 ---
                        if _ok and self.color_corr_min > 0 and _clr_t is not None:
                            try:
                                _ref = _clr_t
                                if _ref.shape[:2] != _pc.shape[:2]:
                                    _ref = cv2.resize(
                                        _ref, (_pc.shape[1], _pc.shape[0]),
                                        interpolation=cv2.INTER_AREA)
                                _a = cv2.cvtColor(_pc[:, :, :3],
                                                  cv2.COLOR_BGR2HSV
                                                  ).astype(np.float32).reshape(-1, 3)
                                _b = cv2.cvtColor(_ref[:, :, :3],
                                                  cv2.COLOR_BGR2HSV
                                                  ).astype(np.float32).reshape(-1, 3)
                                _a -= _a.mean(0)
                                _b -= _b.mean(0)
                                _den = (np.linalg.norm(_a) * np.linalg.norm(_b)) or 1.0
                                _cc = float((_a * _b).sum() / _den)
                                if _cc < self.color_corr_min:
                                    _ok = False
                            except Exception:  # noqa: BLE001
                                pass
                        # --- 2) 梯度方向一致性 ---
                        if _ok and self.grad_min > 0 and _g_t is not None:
                            try:
                                _gp = cv2.cvtColor(_pc[:, :, :3],
                                                   cv2.COLOR_BGR2GRAY)
                                if _gp.shape[:2] != _g_t.shape[:2]:
                                    _gp = cv2.resize(
                                        _gp, (_g_t.shape[1], _g_t.shape[0]),
                                        interpolation=cv2.INTER_AREA)
                                _gx1 = cv2.Sobel(_g_t, cv2.CV_32F, 1, 0, ksize=3)
                                _gy1 = cv2.Sobel(_g_t, cv2.CV_32F, 0, 1, ksize=3)
                                _gx2 = cv2.Sobel(_gp, cv2.CV_32F, 1, 0, ksize=3)
                                _gy2 = cv2.Sobel(_gp, cv2.CV_32F, 0, 1, ksize=3)
                                _m1 = np.hypot(_gx1, _gy1)
                                _m2 = np.hypot(_gx2, _gy2)
                                _w = _msel & (_m1 > 6) & (_m2 > 6)
                                if int(_w.sum()) >= 10:
                                    _c = (_gx1[_w] * _gx2[_w]
                                          + _gy1[_w] * _gy2[_w]) / \
                                        np.maximum(1e-6, _m1[_w] * _m2[_w])
                                    if float(np.mean(_c)) < self.grad_min:
                                        _ok = False
                            except Exception:  # noqa: BLE001
                                pass
                    if not _ok:
                        resp[sy:sy + th, sx:sx + tw] = -1.0
                        continue
                peaks.append((x0 + sx, y0 + sy, float(score), th, tw, _iou))
                y1 = max(0, sy - th // 2)
                y2 = min(resp.shape[0], sy + th + th // 2)
                x1 = max(0, sx - tw // 2)
                x2 = min(resp.shape[1], sx + tw + tw // 2)
                resp[y1:y2, x1:x2] = _dead
        return peaks

    def _match_template(self, small, prepared):
        """一条模板的命中: 先局部 (上次命中处附近), 没找到再全图。"""
        key, name, oriented_templates, threshold, mean_bgr = prepared
        sh, sw = small.shape[:2]
        cnt = self._scan_n.get(key, 0) + 1
        self._scan_n[key] = cnt
        ctr = self._hit_cache.get(key)
        due_full = (self.full_every <= 1 or cnt % self.full_every == 0
                    or not ctr)
        peaks = None
        if self.local_search and ctr and not due_full:
            tw_max = max((t[0].shape[1] if isinstance(t, tuple) else t.shape[1]
                          for t in oriented_templates), default=0)
            th_max = max((t[0].shape[0] if isinstance(t, tuple) else t.shape[0]
                          for t in oriented_templates), default=0)
            if tw_max and th_max:
                pad = self.local_pad
                x0 = max(0, int(ctr[0] - tw_max / 2 - pad))
                y0 = max(0, int(ctr[1] - th_max / 2 - pad))
                x1 = min(sw, int(ctr[0] + tw_max / 2 + pad))
                y1 = min(sh, int(ctr[1] + th_max / 2 + pad))
                if x0 < x1 and y0 < y1:
                    peaks = self._scan_region(small, oriented_templates,
                                              threshold, x0, y0, x1, y1)
                    if peaks:
                        self.local_hits += 1
        if not peaks:
            self.full_scans += 1
            peaks = self._scan_region(small, oriented_templates, threshold, 0, 0)
        if peaks:
            best = max(peaks, key=lambda t: t[2])
            self._hit_cache[key] = (best[0] + best[4] // 2,
                                    best[1] + best[3] // 2)
        return [(sx, sy, sc, name, th, tw, mean_bgr, iou, key)
                for sx, sy, sc, th, tw, iou in peaks]

    def _match_template_pyramid(self, small, prepared, coarse_prepared,
                                coarse_small, coarse_bin, coarse_gray):
        """0.6x 粗检候选 -> 原 small 分辨率 ROI 精检（03 §4）。"""
        key, name, oriented_templates, threshold, mean_bgr = prepared
        _ck, _cn, coriented, cth, _cm = coarse_prepared
        cpeaks = self._scan_region(
            coarse_small, coriented, cth, 0, 0,
            band_bin=coarse_bin, small_gray=coarse_gray,
            allow_gates=False)
        peaks = []
        if cpeaks:
            scale = max(0.1, float(self.pyramid_scale))
            tw_max = max((t[0].shape[1] if isinstance(t, tuple) else t.shape[1]
                          for t in oriented_templates), default=0)
            th_max = max((t[0].shape[0] if isinstance(t, tuple) else t.shape[0]
                          for t in oriented_templates), default=0)
            _cap = max(4, int(self.max_per_tpl) * 2)
            for cp in sorted(cpeaks, key=lambda t: t[2], reverse=True):
                if len(peaks) >= _cap:
                    break
                _sx, _sy, _sc, _th, _tw, _iou = cp
                cx = (_sx + _tw / 2.0) / scale
                cy = (_sy + _th / 2.0) / scale
                x0 = max(0, int(cx - tw_max / 2.0 - self.local_pad))
                y0 = max(0, int(cy - th_max / 2.0 - self.local_pad))
                x1 = min(small.shape[1], int(cx + tw_max / 2.0 + self.local_pad))
                y1 = min(small.shape[0], int(cy + th_max / 2.0 + self.local_pad))
                if x0 < x1 and y0 < y1:
                    peaks.extend(self._scan_region(
                        small, oriented_templates, threshold,
                        x0, y0, x1, y1))
        elif self.pyramid_fallback:
            peaks = self._scan_region(small, oriented_templates, threshold,
                                      0, 0)
        if peaks:
            best = max(peaks, key=lambda t: t[2])
            self._hit_cache[key] = (best[0] + best[4] // 2,
                                    best[1] + best[3] // 2)
        return [(sx, sy, sc, name, th, tw, mean_bgr, iou, key)
                for sx, sy, sc, th, tw, iou in peaks]

    def detect(self, frame):
        if frame is None or not self.templates or self._closed:
            return []
        ox, oy, rx2, ry2 = self._roi_of(frame)
        crop = frame[oy:ry2, ox:rx2]
        if crop.size == 0:
            return []
        small = self._edges_of(crop)
        # 掩码余弦要的是"0/1 边缘图"; 每帧算一次, 供所有模板共用
        self._band_bin = (small > 0).astype(np.float32)
        # 结构闸要彩色/灰度: 同 scale 缩一份 (与 band 同坐标系)
        try:
            _bgr = crop[:, :, :3]
            if abs(self.scale - 1.0) > 1e-6:
                _bgr = cv2.resize(_bgr, None, fx=self.scale, fy=self.scale,
                                  interpolation=cv2.INTER_AREA)
            self._small_bgr = _bgr
            self._small_gray = cv2.cvtColor(_bgr, cv2.COLOR_BGR2GRAY)
        except Exception:  # noqa: BLE001
            self._small_bgr = None
            self._small_gray = None
        self._win_cache = {}
        self._pyramid_small = None
        self._pyramid_bin = None
        self._pyramid_gray = None
        if self.pyramid and self._pyramid_by_key:
            try:
                self._pyramid_small = cv2.resize(
                    small, None, fx=self.pyramid_scale,
                    fy=self.pyramid_scale, interpolation=cv2.INTER_AREA)
                self._pyramid_bin = (
                    self._pyramid_small > 0).astype(np.float32)
                if self._small_gray is not None:
                    self._pyramid_gray = cv2.resize(
                        self._small_gray,
                        (self._pyramid_small.shape[1],
                         self._pyramid_small.shape[0]),
                        interpolation=cv2.INTER_AREA)
            except Exception:  # noqa: BLE001
                self._pyramid_small = None
        inv = 1.0 / self.scale
        raw = []
        # 只取一次引用: close() 可能在中途把 self._executor 置 None/shutdown,
        # 两次读会拿到 None -> AttributeError 或 "cannot schedule new futures"
        ex = self._executor
        lock = _CV_THREAD_LOCK if ex is not None else None
        if lock is not None:
            lock.acquire()
        previous_threads = cv2.getNumThreads()
        try:
            # The outer template pool parallelizes this workload much better
            # than letting every matchTemplate call fan out across all cores.
            if ex is not None:
                cv2.setNumThreads(1)
            batch, skipped = self._pick_batch()
            _pairs = None
            if self._pyramid_small is not None:
                _pairs = []
                for item in batch:
                    cp = self._pyramid_by_key.get(item[0])
                    _pairs.append((item, cp))
            if ex is not None:
                if _pairs is not None:
                    chunks = list(ex.map(
                        lambda pair: (
                            self._match_template_pyramid(
                                small, pair[0], pair[1], self._pyramid_small,
                                self._pyramid_bin, self._pyramid_gray)
                            if pair[1] is not None
                            else self._match_template(small, pair[0])),
                        _pairs))
                else:
                    chunks = list(ex.map(
                        lambda item: self._match_template(small, item),
                        batch,
                    ))
                peaks = [peak for chunk in chunks for peak in chunk]
            else:
                if _pairs is not None:
                    peaks = [
                        peak
                        for pair in _pairs
                        for peak in (
                            self._match_template_pyramid(
                                small, pair[0], pair[1], self._pyramid_small,
                                self._pyramid_bin, self._pyramid_gray)
                            if pair[1] is not None
                            else self._match_template(small, pair[0]))
                    ]
                else:
                    peaks = [
                        peak
                        for item in batch
                        for peak in self._match_template(small, item)
                    ]
            for sx, sy, score, name, th, tw, mean_bgr, _iou, _key in peaks:
                raw.append((ox + sx * inv, oy + sy * inv, tw * inv, th * inv,
                            score, name, mean_bgr, _iou, _key))
        finally:
            if ex is not None:
                cv2.setNumThreads(previous_threads)
            if lock is not None:
                lock.release()
        # ---- 多模板投票预准备: 每只怪加载了几张模板 / 每个峰的 key ----
        _tpl_per_name = {}
        for _pk in getattr(self, "_prepared_templates", []):
            _tpl_per_name[_pk[1]] = _tpl_per_name.get(_pk[1], 0) + 1
        _raw_votes = []
        for _rp in raw:
            try:
                _rx, _ry, _rw, _rh = _rp[0], _rp[1], _rp[2], _rp[3]
                _rkey = _rp[8] if len(_rp) > 8 else None
            except Exception:  # noqa: BLE001
                continue
            _raw_votes.append((_rx + _rw / 2.0, _ry + _rh / 2.0, _rkey, _rp[5]))
        # NMS (MIMI 原值: IoU>=0.20 或 中心距<18px)
        out = []
        for lf, tp, wf, hf, score, name, mean_bgr, edge_iou, _key in sorted(
                raw, key=lambda t: t[4], reverse=True):
            left, top, w, h = int(lf), int(tp), int(wf), int(hf)
            if self._in_exclude((left, top, w, h)):
                continue
            right, bottom = left + w, top + h
            dup = False
            for o in out:
                ox, oy, ow, oh = o["box"]
                ox1, oy1, ox2, oy2 = ox, oy, ox + ow, oy + oh
                ix1, iy1 = max(left, ox1), max(top, oy1)
                ix2, iy2 = min(right, ox2), min(bottom, oy2)
                inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
                union = w * h + ow * oh - inter
                gap = ((left + right - ox1 - ox2) ** 2
                       + (top + bottom - oy1 - oy2) ** 2) ** 0.5 / 2.0
                if ((union and inter / union >= self.nms_iou)
                        or gap < self.nms_gap):
                    dup = True
                    break
            if dup:
                continue
            # ---- 投票: 同一点必须有多张不同姿态模板作证 ----
            if self.vote_min > 1 and _tpl_per_name.get(name, 0) >= self.vote_min:
                _cx = left + w / 2.0
                _cy = top + h / 2.0
                _keys = set()
                for _vx, _vy, _vk, _vn in _raw_votes:
                    if _vn != name:
                        continue
                    if abs(_vx - _cx) <= self.vote_r \
                            and abs(_vy - _cy) <= self.vote_r:
                        _keys.add(_vk)
                if len(_keys) < self.vote_min:
                    continue
            # 颜色复核 (对齐 MONSTER_COLOR_CORR_THRESHOLD):
            # 命中处"非黑像素的平均色" 与模板平均色的最大通道差
            color_diff = None
            spread = None
            if mean_bgr is not None:
                try:
                    px = frame[top:top + h, left:left + w]
                    if px.size:
                        flat = px.reshape(-1, 3)
                        keep = flat.max(axis=1) > 12      # 忽略黑底/描边
                        if keep.sum() >= 8:
                            _sub = flat[keep]
                            color_diff = float(np.abs(_sub.mean(axis=0)
                                                      - np.asarray(mean_bgr)).max())
                            # 颜色纯度 = 非黑像素里"各通道极差"的最大值;
                            # 云/雾/灰岩这类中性色极差小, 真怪通常饱和度高
                            _mx = _sub.max(axis=0).astype(int)
                            _mn = _sub.min(axis=0).astype(int)
                            spread = float((_mx - _mn).max())
                except Exception:  # noqa: BLE001
                    color_diff = None
            if (self.color_dist > 0 and color_diff is not None
                    and color_diff > self.color_dist):
                continue
            if (self.min_color_spread > 0 and spread is not None
                    and spread < self.min_color_spread):
                continue        # 颜色太"灰" -> 云/雾/石头, 不是怪
            out.append({"name": name, "x": left, "y": top, "w": w, "h": h,
                        "box": (left, top, w, h), "conf": score,
                        "edge_iou": round(float(edge_iou), 3),
                        "spread": (None if spread is None else round(spread, 1)),
                        "tpl_key": _key,
                        "_seen_t": time.monotonic(),   # V4/05 目标新鲜度基准
                        "_carry_n": 0,
                        "color_diff": (None if color_diff is None
                                       else round(float(color_diff), 1))})
        # 未扫那半: 用上一帧结果补 (有时候效), 让同一种怪的姿势帧轮转不失明
        if skipped:
            import time as _t
            now_m = _t.monotonic()
            if self._prev_out and (now_m - self._prev_t) <= self.stale_s:
                for d in self._prev_out:
                    if d.get("tpl_key") not in skipped:
                        continue
                    bx, by, bw2, bh2 = d["box"]
                    dup = False
                    for o in out:
                        ox1, oy1, ow, oh = o["box"]
                        ix = max(0, min(bx + bw2, ox1 + ow) - max(bx, ox1))
                        iy = max(0, min(by + bh2, oy1 + oh) - max(by, oy1))
                        if ix * iy > 0.5 * max(1, min(bw2 * bh2, ow * oh)):
                            dup = True
                            break
                    if not dup:
                        nd = dict(d)
                        nd["_carry_n"] = int(d.get("_carry_n", 0) or 0) + 1
                        out.append(nd)
                        self.carry_hits += 1
        if self.confirm_frames >= 2:
            out = self._confirm(out)
        self._prev_out = list(out)
        import time as _t2
        self._prev_t = _t2.monotonic()
        return out

    def _confirm(self, dets):
        """连续帧确认 (对齐 MONSTER_TEMPLATE_CONFIRM_FRAMES)。

        误报是闪的, 真怪是持续的; 扫描间隔 >0.2s 时不做确认 (避免降频后瞎一阵)。
        """
        import time as _t
        now = _t.monotonic()
        gap = now - self._last_t
        self._last_t = now
        prev = [] if gap > self.confirm_gap_s else self._hist
        out, cur = [], []
        for d in dets:
            cx = d["x"] + d["w"] / 2.0
            cy = d["y"] + d["h"] / 2.0
            cur.append((cx, cy))
            seen = any((cx - px) ** 2 + (cy - py) ** 2 <= 40.0 ** 2
                       for px, py in prev)
            if seen or gap > self.confirm_gap_s:
                out.append(d)
        self._hist = cur
        return out

    def probe(self, frame, max_tpl=12):
        """诊断: (怪名, 来源, 最高分, 阈值, 位置)，不伪造粗筛/细复核。"""
        out = []
        if frame is None or not self.templates:
            return out
        ox, oy, rx2, ry2 = self._roi_of(frame)
        crop = frame[oy:ry2, ox:rx2]
        if crop.size == 0:
            return out
        small = self._edges_of(crop)
        sh, sw = small.shape[:2]
        inv = 1.0 / self.scale
        for name, tpl, thr, _sc, src, _mean in self.templates[:max_tpl]:
            th, tw = tpl.shape[:2]
            if th > sh or tw > sw:
                out.append((name, src, 0.0, thr, None))
                continue
            best, pos = 0.0, None
            for t in ((tpl, cv2.flip(tpl, 1)) if self.mirror else (tpl,)):
                try:
                    r = cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED)
                except Exception:  # noqa: BLE001
                    continue
                _mn, sc, _ml, loc = cv2.minMaxLoc(r)
                if float(sc) > best:
                    best, pos = float(sc), (int(ox + loc[0] * inv), int(oy + loc[1] * inv))
            out.append((name, src, best, thr, pos))
        return out
