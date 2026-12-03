import types

from PyInstaller.archive.readers import CArchiveReader

a = CArchiveReader("ShapeMonitor.exe")
z = a.open_embedded_archive("PYZ.pyz")

TARGETS = [
    "onnx_trajectory_features", "onnx_shape_runtime", "shape_tracking_trajectory",
    "movement", "jitter", "frame_capture", "dml_device", "live_shape_backend",
    "shape_license", "license_trust", "shape_distractors", "random_launch",
    "monitor_statistics", "shape_video_check", "runtime_diagnostics", "shape_app",
]


def walk(code, prefix=""):
    yield prefix.rstrip("."), code
    for c in getattr(code, "co_consts", ()) or ():
        if isinstance(c, types.CodeType):
            yield from walk(c, prefix + getattr(code, "co_name", "?") + ".")


for m in TARGETS:
    if m not in z.toc:
        print(f"\n### {m}: 不在 PYZ")
        continue
    code = z.extract(m)
    print(f"\n### {m}")
    for qual, c in walk(code):
        if not qual:
            continue
        print("   %-58s 参数=%s 常量=%d 名字=%s"
              % (qual, getattr(c, "co_varnames", ())[:6], len(c.co_consts),
                 ", ".join(getattr(c, "co_names", ())[:8])))