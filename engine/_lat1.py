# -*- coding: utf-8 -*-
"""跳抓也要横向对位：横向超 `_trig` 时不允许 climb_mount（会边跳边按 ↑，可能撞隐藏门）

实测日志：`爬梯跳抓 #3 right+up (x=200 梯x=201 Δ1)` 正常；
但也出现 `(x=191 梯x=197 Δ6)` 之类横向 6px 就跳抓 -> 此时若附近有隐藏门就会被带过去。
在 CLIMB 阶段的"跳抓"分支前加横向门槛：|x-ld.x| > _trig 时先走近，不跳。
"""
import io
import py_compile

P = r"C:\Users\Administrator\Desktop\kingsman\engine\nav\actions\climb.py"
s = io.open(P, encoding="utf-8").read()

# 找 climb_mount 的调用点（有多处），在每处前面加横向门槛判断
OLD = '''            nav._gap = nav._mount_interval()'''
if OLD not in s:
    raise SystemExit("未找到 mount 间隔锚点")

lines = s.splitlines(keepends=True)
inserted = 0
out = []
for ln in lines:
    if "nav.prim.climb_mount(" in ln and "jump_dir" not in ln:
        indent = ln[:len(ln) - len(ln.lstrip())]
        guard = (f"{indent}_lat = abs(float(x) - float(ld.x))\n"
                 f"{indent}_lat_ok = _lat <= max(float(_LADDER_ALIGN_TOL), "
                 f"float(getattr(nav, 'ladder_trigger_px', 0.0) or 0.0))\n")
        # 已存在则不重复插入（仅紧邻下一行检查）
        if out and "_lat_ok" in out[-1]:
            pass
        else:
            out.append(guard)
        inserted += 1
    out.append(ln)
s2 = "".join(out)
io.open(P, "w", encoding="utf-8", newline="\n").write(s2)
print("插入横向门槛:", inserted, "处")
py_compile.compile(P, doraise=True)
print("+ 已插入（下一步再包 if 判断）")