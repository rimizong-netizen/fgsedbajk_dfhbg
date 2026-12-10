# -*- coding: utf-8 -*-
"""exec_portal: 从 Navigator._exec_portal 机械搬出 (重构 Step 5c)

语句逐字符等价, 只把 self. 换成 nav. 句柄; 生命周期独立成文件。
"""
from __future__ import annotations

import time



def exec_portal(nav, now, dot, plat):
    return nav._exec_action_edge(now, dot, plat, nav.portal_key, "传送门")

# ---- 瞬移: 走到 from_x -> 按瞬移技能键 -> 目标平台确认 ----
