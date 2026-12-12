# -*- coding: utf-8 -*-
"""G15-2 dot_track 单源化：路线坐标与平台不再走"底图对齐(align_base)+snap_point"

旧路径：
    dx,dy,asc = align_base(crop, route_base);  rx = dot - dx; ry = dot - dy
    rx,ry = route_map.to_route(...); plat = snap_point(rx,ry)
新路径（单源）：
    rx,ry = loop._world_route_from_crop(dot_x, dot_y)        # canvas -> 路线
    plat  = loop._world_plat_of(rx, ry)                      # 官方台沿归属（W6）
配套：_dot_asc 置 1.0（旧门禁用不到，保持日志兼容）
"""
import io
import os
import py_compile
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
P = os.path.join(ROOT, "farm", "dot_track.py")
s = io.open(P, encoding="utf-8").read()

OLD = """    if host.route_map is None or host.patrol_on or host._dot is None:
        return host._dot_route, host._dot_plat   # 非路线模式: 不换算路线坐标"""
NEW = """    if host.route_map is None or host.patrol_on or host._dot is None:
        return host._dot_route, host._dot_plat   # 非路线模式: 不换算路线坐标

    # ★ 单源：路线坐标 = 官方 canvas 坐标换算（不再用底图对齐 / snap_point）
    if getattr(host, "_single_src", False):
        try:
            rx, ry = host._world_route_from_crop(host._dot[0], host._dot[1])
            plat = host._world_plat_of(rx, ry)
            host._dot_asc = 1.0
            host._dot_rx, host._dot_ry = rx, ry
            host._dot_route = (rx, ry)
            _nav2 = getattr(host, "nav", None)
            _air2 = bool(_nav2 is not None and
                         (getattr(_nav2, "mid_air", False)
                          or getattr(_nav2, "airborne", False)))
            host._dot_plat = (getattr(host, "_dot_plat", None) or plat) if _air2 else plat
            try:
                _wu = getattr(host, "_world_update_px", None)
                if callable(_wu):
                    _wu(host._dot[0], host._dot[1])
            except Exception:                      # noqa: BLE001
                pass
            return host._dot_route, host._dot_plat
        except Exception:                          # noqa: BLE001
            pass"""
assert OLD in s, "主路径锚点未匹配"
s = s.replace(OLD, NEW, 1)
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
py_compile.compile(P, doraise=True)
print("+ dot_track: 单源路线坐标（不依赖底图对齐）")

sys.path.insert(0, ROOT)
import importlib
importlib.import_module("farm.dot_track")
print("compile+import OK")

# 配置开关
P2 = os.path.join(ROOT, "config", "farm.yaml")
y = io.open(P2, encoding="utf-8").read()
if "single_source:" not in y:
    y = y.replace("  kalman: true            # 完整 Kalman(InputAwareHorizontalKalman) 替代死区稳定器",
                  "  kalman: true            # 完整 Kalman(InputAwareHorizontalKalman) 替代死区稳定器\n"
                  "  single_source: true     # 单源模式: 坐标/平台/门禁/规划全部走官方图，停用底图对齐等旧路径")
    io.open(P2, "w", encoding="utf-8", newline="\n").write(y)
    print("+ farm.yaml: world.single_source=true")