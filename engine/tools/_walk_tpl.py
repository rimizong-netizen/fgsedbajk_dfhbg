import os
import sys
import cv2
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from core.imgio import imread_u, imwrite_u

d = sys.argv[1]
rows = []
for root, _dirs, files in os.walk(d):
    for f in sorted(files):
        if not f.lower().endswith((".png", ".jpg", ".bmp")):
            continue
        p = os.path.join(root, f)
        rel = os.path.relpath(p, d)
        img = imread_u(p, cv2.IMREAD_UNCHANGED)
        if img is None:
            rows.append((rel, "-", "-", "读不到"))
            continue
        h, w = img.shape[:2]
        ch = 1 if img.ndim == 2 else img.shape[2]
        rows.append((rel, f"{w}x{h}", str(ch), f"{os.path.getsize(p)//1024}KB"))
print(f"  共 {len(rows)} 张：")
for rel, size, ch, extra in rows:
    print(f"  {rel:<46}{size:<12}{ch:<6}{extra}")