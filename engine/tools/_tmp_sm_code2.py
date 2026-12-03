import dis
import types

from PyInstaller.archive.readers import CArchiveReader

a = CArchiveReader("ShapeMonitor.exe")
z = a.open_embedded_archive("PYZ.pyz")

TARGETS = [
    "shape_tracking_trajectory", "onnx_shape_runtime", "onnx_trajectory_features",
    "live_shape_backend", "movement", "jitter", "frame_capture", "dml_device",
    "shape_license", "license_trust", "shape_distractors", "random_launch",
    "monitor_statistics", "shape_video_check", "runtime_diagnostics",
]


def walk(code, out, prefix=""):
    out["funcs"].append(prefix + getattr(code, "co_name", "?"))
    for c in getattr(code, "co_consts", ()) or ():
        if isinstance(c, str):
            out["strings"].append(c)
        elif isinstance(c, (int, float)) and not isinstance(c, bool):
            out["numbers"].append(c)
        elif isinstance(c, types.CodeType):
            walk(c, out, prefix + getattr(code, "co_name", "?") + ".")


for m in TARGETS:
    if m not in z.toc:
        print(f"\n### {m}: 不在 PYZ")
        continue
    code = z.extract(m)
    print(f"\n{'='*72}\n### {m}")
    out = {"funcs": [], "strings": [], "numbers": []}
    walk(code, out)
    fn = [f for f in out["funcs"] if not f.startswith("<")]
    print("  函数(%d): %s" % (len(fn), ", ".join(fn[:24])))
    ss = [s for s in dict.fromkeys(out["strings"]) if len(s) >= 2]
    print("  字符串(%d):" % len(ss))
    for s in ss[:45]:
        print("     ", repr(s)[:120])
    nums = sorted(set(n for n in out["numbers"]
                      if isinstance(n, (int, float)) and abs(n) < 1e6))
    print("  数字常量(%d): %s" % (len(nums), nums[:45]))