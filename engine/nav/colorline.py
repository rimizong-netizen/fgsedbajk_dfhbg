# -*- coding: utf-8 -*-
"""颜色线导航 (color-line route following) —— 移植麦嘟嘟/上游的路线模型

上游的做法 (config_default.yaml + common.py):
    route: 角色沿一张**颜色编码**的路线图走, 每帧在角色周围 search_range 像素内
           找"最近的路线颜色像素", 按那个颜色对应的指令按键。
    color_code: "<左右指令, 上下指令, 动作>"
        "255,0,0"   left  none none     红     向左走
        "0,0,255"   right none none     蓝     向右走
        "255,127,0" left  none jump     橙     左 + 跳
        "0,255,255" right none jump     青     右 + 跳
        "127,255,0" none  down jump     黄绿   下跳
        "255,0,255" none  none jump     品红   原地跳
        "0,255,127" stop  stop stop     浅绿   停 (到达)
        "255,255,0" none  none goal     黄     终点
    color_code_up_down:
        "127,127,127" none up   none    灰     爬梯向上
        "255,255,127" none down none    浅黄   向下

为什么这套比"平台图 + A*"稳:
    · 不依赖平台归属 —— 屏幕上哪条线离我近就走哪条, 平台边界抖动无关;
    · 撞飞了有 rescue_range 找回来, 走过头有"回正线";
    · 路线是**看得到的图**, 画歪了肉眼就能发现 (平台图看不出来)。

我们这边的落地方式:
    · 不手画 PNG —— 用 route.json **自动生成**路线图 (build_route_png),
      这样 45 张现成的路线不用重画就能跑这套模型;
    · 运行时: ColorLineNav.step(frame, dot) -> (dx, dy, action, color)

坐标: 路线图与"小地图裁剪图"同一坐标系 (route 的 coord_size / minimap_rect),
      由调用方把黄点换算进来。
"""
from __future__ import annotations

import os

import numpy as np

# ---- 颜色码 (RGB, 与上游完全一致) --------------------------------------
# 值: (dx, dy, action)  dx: -1 左 / 0 无 / 1 右   dy: -1 上 / 0 无 / 1 下
COLOR_CODE = {
    (255, 0, 0):     (-1, 0, ""),        # 红  左走
    (0, 0, 255):     (1, 0, ""),         # 蓝  右走
    (255, 127, 0):   (-1, 0, "jump"),    # 橙  左 + 跳
    (0, 255, 255):   (1, 0, "jump"),     # 青  右 + 跳
    (127, 255, 0):   (0, 1, "jump"),     # 黄绿 下跳
    (255, 0, 255):   (0, 0, "jump"),     # 品红 原地跳
    (0, 255, 127):   (0, 0, "stop"),     # 浅绿 停
    (255, 255, 0):   (0, 0, "goal"),     # 黄  终点
    (255, 0, 127):   (0, -1, "teleport"),   # 粉  上 + 传送
    (127, 0, 255):   (0, 1, "teleport"),    # 紫  下 + 传送
    (0, 127, 0):     (-1, 0, "teleport"),   # 深绿 左 + 传送
    (139, 69, 19):   (1, 0, "teleport"),    # 棕  右 + 传送
    # 上下 (color_code_up_down)
    (127, 127, 127): (0, -1, ""),        # 灰   爬梯向上
    (255, 255, 127): (0, 1, ""),         # 浅黄 向下
}

# 语义名 -> RGB (生成路线图时用, 别在别处硬编码数字)
C_LEFT = (255, 0, 0)
C_RIGHT = (0, 0, 255)
C_JUMP_LEFT = (255, 127, 0)
C_JUMP_RIGHT = (0, 255, 255)
C_DROP = (127, 255, 0)
C_JUMP = (255, 0, 255)
C_STOP = (0, 255, 127)
C_GOAL = (255, 255, 0)
C_UP = (127, 127, 127)
C_DOWN = (255, 255, 127)


def _size(rm):
    """路线坐标空间 (w, h)"""
    if getattr(rm, "coord_size", None):
        w, h = rm.coord_size
        return int(w), int(h)
    if getattr(rm, "minimap_rect", None):
        return int(rm.minimap_rect[2]), int(rm.minimap_rect[3])
    # 兜底: 按所有平台/梯子范围推
    xs, ys = [], []
    for p in rm.platforms:
        xs += [p.x0, p.x1]
        ys.append(p.y)
    for l in rm.ladders:
        xs.append(l.x)
        ys += [l.y0, l.y1]
    return (max(xs) + 8 if xs else 256), (max(ys) + 8 if ys else 128)


def build_route_png(rm, path=None):
    """route.json -> 颜色编码路线图 (RGB ndarray)"""
    import cv2

    W, H = _size(rm)
    img = np.zeros((H, W, 3), np.uint8)          # 黑底 = 无指令
    plats = {p.id: p for p in rm.platforms}

    # ---- 收集每条平台的"出边" (walk/jump/drop/梯子) ----
    outs = {}                                    # pid -> [(x, kind, to_x, to_y)]
    for e in getattr(rm, "links", []) or []:
        kind = str(getattr(e, "kind", "")).lower()
        if kind not in ("walk", "jump", "drop"):
            continue
        fp = getattr(e, "from_p", None)
        if fp in plats:
            outs.setdefault(fp, []).append((int(e.from_x), kind,
                                            int(e.to_x), None, e))
    for ld in getattr(rm, "ladders", []) or []:
        for pid, other in ((ld.down, ld.up), (ld.up, ld.down)):
            if pid in plats:
                outs.setdefault(pid, []).append((int(ld.x), "ladder", int(ld.x),
                                                 None, ld))

    # ---- 1) 平台整段涂色: 朝最近的出边走 ----
    for p in rm.platforms:
        cx = (int(p.x0) + int(p.x1)) // 2
        edges = outs.get(p.id) or []
        if not edges:
            col = C_STOP                          # 没有任何出边 = 巡逻端点
        else:
            ex = min(edges, key=lambda t: abs(t[0] - cx))[0]
            right = ex >= cx
            col = C_RIGHT if right else C_LEFT
            _k = min(edges, key=lambda t: abs(t[0] - cx))[1]
            if _k == "jump":
                col = C_JUMP_RIGHT if right else C_JUMP_LEFT
        cv2.line(img, (int(p.x0) + 1, int(p.y)), (int(p.x1) - 1, int(p.y)),
                 col, 1, cv2.LINE_8)

    # ---- 2) 连接段 (平接/跳): 从 from 端到 to 端 ----
    for e in getattr(rm, "links", []) or []:
        kind = str(getattr(e, "kind", "")).lower()
        if kind not in ("walk", "jump"):
            continue
        fp, tp = plats.get(getattr(e, "from_p", None)), plats.get(getattr(e, "to_p", None))
        if fp is None or tp is None:
            continue
        rt = C_RIGHT if int(e.to_x) >= int(e.from_x) else C_LEFT
        if kind == "jump":
            rt = C_JUMP_RIGHT if int(e.to_x) >= int(e.from_x) else C_JUMP_LEFT
        cv2.line(img, (int(e.from_x), int(fp.y)), (int(e.to_x), int(tp.y)),
                 rt, 1, cv2.LINE_8)

    # ---- 3) 梯子: 竖直灰线 (向上) ----
    for ld in getattr(rm, "ladders", []) or []:
        y0, y1 = sorted((int(ld.y0), int(ld.y1)))
        cv2.line(img, (int(ld.x), y1), (int(ld.x), y0), C_UP, 1, cv2.LINE_8)

    # ---- 4) 下跳边: 起点边缘 3px 黄绿短线 ----
    for e in getattr(rm, "links", []) or []:
        if str(getattr(e, "kind", "")).lower() != "drop":
            continue
        fp = plats.get(getattr(e, "from_p", None))
        if fp is None:
            continue
        cv2.line(img, (int(e.from_x), int(fp.y)),
                 (int(e.from_x), int(fp.y) + 3), C_DROP, 1, cv2.LINE_8)

    # ---- 5) 站桩点 = 终点黄点 ----
    sts = list(getattr(rm, "stations", []) or [])
    if sts:
        for st in sts:
            p = plats.get(getattr(st, "platform", None))
            if p is not None:
                cv2.circle(img, (int(st.x), int(st.y)), 2, C_GOAL, -1)
    else:
        for p in rm.platforms:
            if (outs.get(p.id) or []) == []:
                cv2.circle(img, (int(p.x1) - 2, int(p.y)), 2, C_GOAL, -1)

    if path:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        cv2.imencode(".png", img[:, :, ::-1])[1].tofile(path)   # 存成 RGB->BGR 的 png
    return img


class ColorLineNav:
    """按颜色线走: 每帧找角色周围最近的路线颜色像素 -> 指令"""

    def __init__(self, route_img, search_range=10, rescue_range=40,
                 verbose=True):
        self.img = np.ascontiguousarray(route_img[:, :, ::-1])   # RGB->BGR 便于 cv2
        self.rgb = np.ascontiguousarray(route_img)
        self.search_range = int(search_range)
        self.rescue_range = int(rescue_range)
        self._lut = {}
        for rgb, cmd in COLOR_CODE.items():
            self._lut[tuple(int(v) for v in rgb)] = cmd
        self._colors = np.array(list(self._lut.keys()), np.int16)
        self._cmds = list(self._lut.values())
        self._verbose = verbose
        # 每色一个掩膜 (整图只算一次, 运行时只查窗口)
        self._masks = [(rgb, np.all(self.rgb == np.array(rgb, np.uint8), axis=-1))
                       for rgb in self._lut]
        if verbose:
            n = int(sum(int(m.sum()) for _c, m in self._masks))
            print(f"[colorline] 路线图像 {self.rgb.shape[1]}x{self.rgb.shape[0]}, "
                  f"{n} 个指令像素, {len(self._lut)} 种颜色码, "
                  f"search={self.search_range} rescue={self.rescue_range}")

    # ------------------------------------------------------------------
    def command_at(self, x, y, radius=None):
        """(x,y) 周围 radius 内最近的颜色 -> (dx, dy, action, color, dist)"""
        r = int(radius if radius is not None else self.search_range)
        H, W = self.rgb.shape[:2]
        x0, x1 = max(0, int(x) - r), min(W, int(x) + r + 1)
        y0, y1 = max(0, int(y) - r), min(H, int(y) + r + 1)
        if x1 <= x0 or y1 <= y0:
            return None
        best = None
        for rgb, mask in self._masks:
            sub = mask[y0:y1, x0:x1]
            if not sub.any():
                continue
            ys, xs = np.nonzero(sub)
            dx = (xs + x0) - x
            dy = (ys + y0) - y
            d2 = dx * dx + dy * dy
            i = int(np.argmin(d2))
            _d = float(np.sqrt(d2[i]))
            if best is None or _d < best[3]:
                best = (rgb, int(x + dx[i]), int(y + dy[i]), _d)
        if best is None:
            return None
        rgb, px, py, dist = best
        cdx, cdy, act = self._lut[tuple(rgb)]
        return {"dx": cdx, "dy": cdy, "action": act, "color": rgb,
                "px": px, "py": py, "dist": dist}

    def step(self, x, y):
        """-> dict(dx,dy,action,color,dist,rescue) / None=附近没有路线"""
        hit = self.command_at(x, y, self.search_range)
        if hit is not None:
            hit["rescue"] = False
            return hit
        hit = self.command_at(x, y, self.rescue_range)
        if hit is not None:
            hit["rescue"] = True
        return hit

    def keys_of(self, cmd):
        """指令 -> 要按的键 (left/right/up/down/jump/teleport)"""
        if not cmd:
            return []
        out = []
        if cmd["dx"] < 0:
            out.append("left")
        elif cmd["dx"] > 0:
            out.append("right")
        if cmd["dy"] < 0:
            out.append("up")
        elif cmd["dy"] > 0:
            out.append("down")
        if cmd.get("action") in ("jump", "teleport"):
            out.append(cmd["action"])
        return out


def load_or_build(rm, cache_path=None):
    """优先读缓存 png; 没有就用 route.json 生成并写回"""
    import cv2
    if cache_path and os.path.isfile(cache_path):
        bgr = cv2.imdecode(np.fromfile(cache_path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if bgr is not None:
            return bgr[:, :, ::-1]
    img = build_route_png(rm, cache_path)
    return img
