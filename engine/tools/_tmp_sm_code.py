import io
import marshal
import sys
import types

from PyInstaller.archive.readers import CArchiveReader

a = CArchiveReader("ShapeMonitor.exe")
z = a.open_embedded_archive("PYZ.pyz")
mods = sorted(z.toc)

TARGETS = [
    "shape_tracking_trajectory", "onnx_shape_runtime", "onnx_trajectory_features",
    "live_shape_backend", "movement", "jitter", "frame_capture", "dml_device",
    "shape_license", "license_trust", "shape_distractors", "random_launch",
    "monitor_statistics", "shape_video_check", "runtime_diagnostics",
    "shape_monitor", "shape_app",
]


def walk(code, out, depth=0, prefix=""):
    """把 code 对象里的名字/字符串/数字收集起来"""
    name = getattr(code, "co_name", "?")
    out["funcs"].append(prefix + name)
    for c in getattr(code, "co_consts", ()) or ():
        if isinstance(c, str):
            out["strings"].append(c)
        elif isinstance(c, (int, float)) and not isinstance(c, bool):
            out["numbers"].append(c)
        elif isinstance(c, types.CodeType):
            walk(c, out, depth + 1, prefix + name + ".")


for m in TARGETS:
    if m not in z.toc:
        print(f"\n### {m}: 不在 PYZ")
        continue
    try:
        data = z.extract(m)
    except Exception as e:                              # noqa: BLE001
        print(f"\n### {m}: extract 失败 {e!r}")
        continue
    pyc = data if isinstance(data, (bytes, bytearray)) else bytes(data)
    # pyc 头 16 字节（3.7+）：magic4 + flags4 + mtime4 + size4
    body = pyc[16:] if len(pyc) > 16 else pyc
    print(f"\n{'='*70}\n### {m}  (pyc {len(pyc)} B)")
    try:
        code = marshal.loads(body)
    except Exception as e:                              # noqa: BLE001
        print("  marshal 失败:", repr(e)[:120])
        # 退化成字符串扫描
        import re
        ss = [s.decode("latin-1") for s in
              re.findall(rb"[\x20-\x7e]{6,60}", body)]
        cn = []
        for s in re.findall(rb"(?:[\xe4-\xe9][\x80-\xbf][\x80-\xbf]){2,}", body):
            try:
                cn.append(s.decode("utf-8"))
            except Exception:                            # noqa: BLE001
                pass
        print("  ASCII 样本:", ss[:20])
        print("  中文样本:", cn[:20])
        continue
    out = {"funcs": [], "strings": [], "numbers": []}
    walk(code, out)
    fn = [f for f in out["funcs"] if not f.startswith("<")]
    print("  函数(%d):" % len(fn))
    for f in fn[:40]:
        print("    ", f)
    ss = [s for s in dict.fromkeys(out["strings"]) if len(s) >= 2]
    print("  字符串(%d):" % len(ss))
    for s in ss[:50]:
        print("    ", repr(s)[:110])
    nums = sorted(set(n for n in out["numbers"] if isinstance(n, (int, float))))
    print("  数字常量(%d): %s" % (len(nums), nums[:40]))