# -*- coding: utf-8 -*-
"""地图自动识别 —— "我在哪张图, 就用哪张图" (ORB 特征匹配小地图底图)

为什么要: 挂机地图不是固定的 —— 人在哪张图, 路线/怪物清单就该跟着换。
以前只能手改 farm.yaml 的 route.file + mob.map, 换图必忘、忘了就白跑。

判据 (2026-10-22 实测): 同一张图的小地图 ORB 特征几乎全中 (地铁图: 24 个好匹配),
其它图最多 3 个 -> 用「好匹配数 >= min_good 且 第一名 >= margin × 第二名」判身份。

- 候选 = `routes/<名>.json` 且有同名底图 `routes/<名>_base.png` (没底图无法识别;
  在路线页「保存 (含底图)」一次即可为一张图建指纹)
- 描述子按 (路径, mtime, 尺寸) 缓存; 底图改了自动重建
- 底图内容相同的两张路线 (同一张图存了两份) 只留平台更多的那份
"""
from __future__ import annotations

import os

import cv2


class MapIdentifier:
    def __init__(self, routes_dir: str = "routes", min_good: int = 8,
                 margin: float = 2.0, nfeatures: int = 800, verbose: bool = False):
        self.routes_dir = routes_dir
        self.min_good = int(min_good)
        self.margin = float(margin)
        self.verbose = bool(verbose)
        self._orb = cv2.ORB_create(nfeatures=int(nfeatures), fastThreshold=10)
        self._bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
        self._items: list = []        # [(name, kp, des, n_platforms)]
        self._cache: dict = {}        # path -> (mtime, size, kp, des)
        self.reload()

    # ---------------- 载入 ----------------
    @staticmethod
    def _platform_count(json_path: str) -> int:
        import json
        try:
            with open(json_path, encoding="utf-8-sig") as f:
                return len((json.load(f) or {}).get("platforms") or [])
        except Exception:  # noqa: BLE001
            return 0

    @staticmethod
    def _same_fp(a: bytes, b: bytes, tol: int = 24) -> bool:
        """两张底图是否同一张 (16x16 二值指纹汉明距离 <= tol 位)"""
        if not a or not b or len(a) != len(b):
            return False
        return sum(bin(x ^ y).count("1") for x, y in zip(a, b)) <= tol

    @staticmethod
    def _fingerprint(img) -> bytes:
        """16x16 均值二值指纹 (256 bit) —— 用来认"同一张底图的别名"。

        同一张地图存两次, 裁出来的底图差几个像素, ORB 描述子哈希对不上,
        但缩略图二值指纹几乎一样 (汉明距离通常 < 20)。
        """
        import numpy as np
        try:
            small = cv2.resize(img, (16, 16), interpolation=cv2.INTER_AREA)
            bits = (small >= float(small.mean())).astype(np.uint8)
            return np.packbits(bits.reshape(-1)).tobytes()
        except Exception:  # noqa: BLE001
            return b""

    def reload(self) -> int:
        """扫描 routes/ 重建指纹表 -> 可用候选数"""
        self._items = []
        self._fp = {}
        self._nplat = {}
        d = self.routes_dir
        if not os.path.isdir(d):
            return 0
        seen_hash: dict = {}
        for fn in sorted(os.listdir(d)):
            if not fn.endswith("_base.png"):
                continue
            name = fn[:-len("_base.png")]
            jp = os.path.join(d, name + ".json")
            if not os.path.isfile(jp):
                continue                       # 只有底图没有路线 -> 跳过
            bp = os.path.join(d, fn)
            try:
                st = os.stat(bp)
            except OSError:
                continue
            ck = self._cache.get(bp)
            if ck is None or ck[0] != st.st_mtime or ck[1] != st.st_size:
                img = cv2.imread(bp, cv2.IMREAD_GRAYSCALE) if bp.isascii() else None
                if img is None:                # 中文路径: cv2.imread 打不开, 走 numpy
                    import numpy as np
                    from core.imgio import imread_u
                    img = imread_u(bp, cv2.IMREAD_GRAYSCALE)
                if img is None:
                    continue
                kp, des = self._orb.detectAndCompute(img, None)
                self._cache[bp] = (st.st_mtime, st.st_size, kp, des,
                                   self._fingerprint(img))
                ck = self._cache[bp]
            _mt, _sz, kp, des, _fp = ck
            if des is None or len(kp) < 12:
                continue
            h = hash(des.tobytes())
            n_plat = self._platform_count(jp)
            if h in seen_hash:
                # 同一张底图存了两份路线: 只留平台更全的那份
                i = seen_hash[h]
                if n_plat <= self._items[i][3]:
                    continue
                _old_name = self._items[i][0]
                self._items[i] = (name, kp, des, n_plat)
                # 替换后必须同步指纹/平台数, 否则该名字的 _fp 为空 ->
                # "同底图别名合并" 与 margin 判定全部失效
                self._fp[name] = _fp
                self._nplat[name] = n_plat
                self._fp.pop(_old_name, None)
                self._nplat.pop(_old_name, None)
                continue
            seen_hash[h] = len(self._items)
            self._items.append((name, kp, des, n_plat))
            self._fp[name] = _fp
            self._nplat[name] = n_plat
        if self.verbose:
            print(f"[mapid] 指纹库: {len(self._items)} 张图 "
                  f"({', '.join(x[0] for x in self._items[:8])}"
                  f"{' ...' if len(self._items) > 8 else ''})")
        return len(self._items)

    @property
    def ready(self) -> bool:
        return bool(self._items)

    # ---------------- 识别 ----------------
    def identify_crop(self, crop) -> dict:
        """小地图裁剪(BGR 或灰度) -> {name, good, second, scores}

        name=None = 认不出 (没有底图库 / 分数不够 / 差距不够大)
        """
        out = {"name": None, "good": 0, "second": 0, "scores": []}
        if crop is None or not self._items:
            return out
        g = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if min(g.shape[:2]) < 20:
            return out
        kp1, des1 = self._orb.detectAndCompute(g, None)
        if des1 is None or len(kp1) < 12:
            return out
        scores = []
        for name, _kp2, des2, _np in self._items:
            try:
                ms = self._bf.knnMatch(des1, des2, k=2)
            except cv2.error:
                scores.append((0, name))
                continue
            good = 0
            for pair in ms:
                if len(pair) == 2:
                    m, n = pair
                    if m.distance < 0.75 * n.distance:
                        good += 1
            scores.append((good, name))
        # 同一张底图的多个名字合并成一条: 取最高分, 名字取平台更多的那份
        # (否则分数会在两个别名之间来回翻 -> 反复报"≠ 本图"甚至触发换图)
        merged = []
        for sc, nm in scores:
            fp = (self._fp or {}).get(nm) or b""
            for m in merged:
                if self._same_fp(fp, m[0]):
                    if sc > m[1]:
                        m[1] = sc
                    if ((self._nplat or {}).get(nm, 0)
                            > (self._nplat or {}).get(m[2], 0)):
                        m[2] = nm
                    break
            else:
                merged.append([fp, sc, nm])
        scores = [(sc, nm) for _fp, sc, nm in merged]
        scores.sort(reverse=True)
        out["scores"] = scores[:5]
        if not scores:
            return out
        best = scores[0][0]
        bfp = (self._fp or {}).get(scores[0][1]) or b""
        second = 0
        for sc, nm in scores[1:]:
            fp = (self._fp or {}).get(nm) or b""
            # 同一张底图的别名不算竞争对手 (否则 margin 永远过不了)
            if self._same_fp(bfp, fp):
                continue
            second = sc
            break
        out["good"], out["second"] = best, second
        if best >= self.min_good and best >= self.margin * max(second, 1):
            out["name"] = scores[0][1]
        return out

    def identify_frame(self, frame, decision) -> dict:
        """整帧 + Decision(锚点/ROI) -> 同上 (小地图裁剪与 MapGate 同一变换)"""
        try:
            if frame is None or decision is None or decision.box is None:
                return {"name": None, "good": 0, "second": 0, "scores": []}
            x, y, _, _ = decision.box
            wx, wy, w, h = decision.ext.roi_px("minimap", x, y)
            fh, fw = frame.shape[:2]
            if wx < 0 or wy < 0 or wx + w > fw or wy + h > fh:
                return {"name": None, "good": 0, "second": 0, "scores": []}
            return self.identify_crop(frame[wy:wy + h, wx:wx + w])
        except Exception:  # noqa: BLE001
            return {"name": None, "good": 0, "second": 0, "scores": []}
