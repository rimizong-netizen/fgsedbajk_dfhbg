import io
import marshal
import os
import struct
import zlib

P = "ShapeMonitor.exe"
MAGIC = b"MEI\014\013\012\013\016"
d = open(P, "rb").read()
i = d.rfind(MAGIC)
print("cookie @", i, "/", len(d))
tail = d[i + len(MAGIC):]
pkg_len, toc_off, toc_len, pyver = struct.unpack(">IIII", tail[:16])
print("pkg_len=%d toc_off=%d toc_len=%d pyver=%d" % (pkg_len, toc_off, toc_len, pyver))
start = i + len(MAGIC) - pkg_len
toc = d[start + toc_off:start + toc_off + toc_len]
entries, pos = [], 0
while pos < len(toc):
    elen, dpos, clen, ulen = struct.unpack(">IIII", toc[pos:pos + 16])
    if elen < 18 or elen > 8192:
        print("TOC 解析中断", pos, elen)
        break
    typ = toc[pos + 16:pos + 17].decode("latin-1", "replace")
    name = toc[pos + 18:pos + elen].rstrip(b"\0").decode("latin-1", "replace")
    entries.append((typ, name, dpos, clen, ulen))
    pos += elen
print("条目:", len(entries))

# 找 PYZ 并解析模块名
pyz = [e for e in entries if e[1].endswith(".pyz") or e[1] == "PYZ.pyz"]
print("PYZ 条目:", [(e[1], e[3]) for e in pyz])
if pyz:
    typ, name, dpos, clen, ulen = pyz[0]
    blob = d[start + dpos:start + dpos + clen]
    try:
        raw = zlib.decompress(blob) if clen != ulen else blob
    except Exception as e:                              # noqa: BLE001
        raw = blob
        print("解压失败(用原样):", e)
    j = raw.find(b"PYZ\0")
    print("PYZ 头位置:", j, "| 前 12 字节:", raw[j:j + 12].hex() if j >= 0 else raw[:12].hex())
    if j >= 0:
        pyz_base = j
        tocoff = struct.unpack("!i", raw[pyz_base + 8:pyz_base + 12])[0]
        try:
            obj = marshal.loads(raw[pyz_base + tocoff:])
            names = []
            if isinstance(obj, list):
                for e in obj:
                    names.append(e[0] if isinstance(e, tuple) else e)
            elif isinstance(obj, dict):
                names = list(obj)
            print("模块数:", len(names))
            app = [n for n in names if isinstance(n, str) and
                   not n.startswith(("PySide6", "shiboken6", "cv2", "numpy", "PIL",
                                     "onnxruntime", "psutil", "yaml", "encodings",
                                     "importlib", "collections", "email", "http",
                                     "urllib", "xml", "unittest", "asyncio", "ctypes",
                                     "sqlite3", "tkinter", "logging", "concurrent",
                                     "multiprocessing", "json", "zipfile", "setuptools",
                                     "pkg_resources", "cryptography", "OpenSSL",
                                     "charset_normalizer", "certifi", "idna"))]
            print("\n=== 应用自己的模块 (%d) ===" % len(app))
            for n in sorted(app)[:120]:
                print("   ", n)
        except Exception as e:                          # noqa: BLE001
            print("TOC 反序列化失败:", e)
            print("原始前 200 字节:", raw[pyz_base + tocoff:pyz_base + tocoff + 200])