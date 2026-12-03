# -*- coding: utf-8 -*-
"""KingsmanUI() 里 1.9s 花在哪 (cumulative, 只看我们自己的函数)"""
import cProfile
import io as _io
import os
import pstats
import queue
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

import _guard  # noqa: E402,F401

_guard.install()

from ui.app import KingsmanUI  # noqa: E402

pr = cProfile.Profile()
pr.enable()
app = KingsmanUI(queue.Queue())
pr.disable()

st = pstats.Stats(pr)
buf = _io.StringIO()
st.stream = buf
st.sort_stats("cumulative")
st.print_stats(60)
out = buf.getvalue()
keep = []
for line in out.splitlines():
    if "engine" in line and "ui\\" in line or "engine" in line and "farm\\" in line:
        keep.append(line)
print("\n".join(keep[:26]))
app.root.destroy()
