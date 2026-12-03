# -*- coding: utf-8 -*-
"""删页影响面: 哪些参数变量现在没有任何界面控件在改它 (能力缺口清单)"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

alive_ui = ["ui/pages_center.py", "ui/pages_monitor.py", "ui/pages_mob.py",
            "ui/pages_combat.py", "ui/pages_log.py", "ui/pages_adv.py",
            "ui/pages_settings.py", "ui/pages_mapdiag.py", "ui/pages.py",
            "ui/preview.py", "ui/route_editor.py", "ui/mapview.py",
            "ui/widgets.py", "ui/params.py"]

params_src = io.open("ui/params.py", encoding="utf-8").read()
vars_ = re.findall(r"self\.(v_\w+)\s*=\s*tk\.", params_src)
print(f"params.py 创建了 {len(vars_)} 个 v_* 变量")

alive_blob = {}
for p in alive_ui:
    if os.path.exists(p):
        alive_blob[p] = io.open(p, encoding="utf-8").read()
allblob = "\n".join(alive_blob.values())

# 只统计"在页面构建代码里被引用", 排除 params.py 自己 (它只做 get/set 存取)
widget_files = {p: s for p, s in alive_blob.items() if p != "ui/params.py"}
wblob = "\n".join(widget_files.values())

orphan = []
for v in sorted(set(vars_)):
    used_in_params = len(re.findall(rf"self\.{v}\b", params_src))
    used_in_widgets = len(re.findall(rf"self\.{v}\b", wblob))
    if used_in_widgets == 0:
        orphan.append((v, used_in_params))

print(f"\n=== 没有任何界面控件引用的参数变量: {len(orphan)} 个 ===")
for v, n in orphan:
    print(f"  {v:22} (params.py 里存取 {n} 次)")
