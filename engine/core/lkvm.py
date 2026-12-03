"""LKVM v1 共享内存帧源（只读 attach，不创建/不写/不 unlink）

协议（实测自 UnifiedMonitor v1.2.3，与其 64 字节头一致）：
    偏移 0   magic        4s    b"LKVM"
    偏移 4   version      u32   必须 1
    偏移 8   slot_size    u32   单块容量
    偏移 12  active_slot  u32   刚写完的那块（0/1）
    偏移 16  width        u32
    偏移 20  height       u32
    偏移 24  fmt_code     u32   0=YUY2 1=BGR 2=NV12 3=BGRA 4=RGB 5=RGBA
                                6=UYVY 7=I420 8=NV21 9=YV12 10=YVYU
    偏移 28  data_len     u32   本帧有效字节
    偏移 32  seq          u64   帧序号（生产者重启会回退 -> 自动重置）
    偏移 40  timestamp_ns u64   time.perf_counter_ns()
    偏移 48  writer_pid   u32
    偏移 52  保留 12 字节
    偏移 64  slot0（slot_size 字节）
    偏移 64+slot_size  slot1

抗撕裂：先读头 H1 -> 拷贝 slot -> 再读头 H2；
    H2[:48] == H1[:48]                         -> Case A（期间没换帧）
    或 seq2 == seq1+1 且 slot2 == 1-slot1       -> Case B（刚换到另一块，两块都完整）
其余情况丢弃本次（下次再取）。
"""
from __future__ import annotations

import ctypes
import struct
import threading
import time

import numpy as np

MAGIC = b"LKVM"
HEADER_SIZE = 64
_HDR = struct.Struct("<4sIIIIIII Q Q I 12x")     # 64 字节
assert _HDR.size == HEADER_SIZE, _HDR.size

FORMATS = {
    0: ("YUY2", 2, "422"), 1: ("BGR", 3, "24bpp"), 2: ("NV12", 2, "420"),
    3: ("BGRA", 4, "32bpp"), 4: ("RGB", 3, "24bpp"), 5: ("RGBA", 4, "32bpp"),
    6: ("UYVY", 2, "422"), 7: ("I420", 2, "420"), 8: ("NV21", 2, "420"),
    9: ("YV12", 2, "420"), 10: ("YVYU", 2, "422"),
}
FILE_MAP_READ = 0x0004
_NAME_RE = None


_BS = chr(92)
_DBG = bool(__import__("os").environ.get("LKVM_DEBUG"))


def normalize_name(name: str) -> str:
    r"""guide 要求：^[A-Za-z0-9_.\-]{1,128}$，且不要 Global\ 前缀"""
    import re as _re
    global _NAME_RE
    if _NAME_RE is None:
        _NAME_RE = _re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
    n = str(name or "").strip()
    if n.startswith("Global\\"):
        n = n[len("Global\\"):]
    if not _NAME_RE.match(n):
        raise ValueError(f"共享内存名不合法: {n!r}"
                         f"（仅允许字母数字 _ . - ，最长 128）")
    return n


def frame_bytes(w: int, h: int, fmt: int) -> int:
    name, bpp, layout = FORMATS.get(fmt, ("?", 4, "32bpp"))
    if layout == "420":
        return w * h * 3 // 2
    if layout == "422":
        return w * h * 2
    return w * h * bpp


class _MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", ctypes.c_uint32),
                ("RegionSize", ctypes.c_size_t),
                ("State", ctypes.c_uint32),
                ("Protect", ctypes.c_uint32),
                ("Type", ctypes.c_uint32)]


# --------------------------------------------------------------------------- #
# UM 同款: 名字解析 / 自动发现 / 状态探测
# --------------------------------------------------------------------------- #
def resolve_name(raw: str) -> str:
    # UM 的 normalize/resolve_shm_name 语义: 裸名 | Local\name | Global\name
    n = str(raw or "").strip()
    while n[:1] == _BS:
        n = n[1:]
    low = n.lower()
    for pre in ("global", "local"):
        if low.startswith(pre + _BS):
            n = n[len(pre) + 1:]
            low = n.lower()
            break
    return normalize_name(n)


_DIR_ROOT = ("Sessions", "BaseNamedObjects")  # 用 _BS 拼


def _nt_directory_objects(root: str, max_items: int = 20000):
    """枚举内核对象目录（批量取，等价 UM 的 NtQueryDirectoryObject 用法）

    实测要点（本机证过）：
      · ReturnSingleEntry=False + RestartScan=True -> 一次返回整批
      · 条目是**固定 32 字节**步长（两个 UNICODE_STRING）
      · 字符串 Buffer 指向同一返回缓冲区的尾部区域
      · 遇到全零条目即结束
    """
    import ctypes
    from ctypes import wintypes

    nt = ctypes.WinDLL("ntdll", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT),
                    ("MaximumLength", wintypes.USHORT),
                    ("Buffer", ctypes.c_void_p)]

    class OBJECT_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Length", wintypes.ULONG),
                    ("RootDirectory", wintypes.HANDLE),
                    ("ObjectName", ctypes.POINTER(UNICODE_STRING)),
                    ("Attributes", wintypes.ULONG),
                    ("SecurityDescriptor", ctypes.c_void_p),
                    ("SecurityQualityOfService", ctypes.c_void_p)]

    nt.NtOpenDirectoryObject.argtypes = [ctypes.POINTER(wintypes.HANDLE),
                                         wintypes.ULONG,
                                         ctypes.POINTER(OBJECT_ATTRIBUTES)]
    nt.NtOpenDirectoryObject.restype = ctypes.c_long
    nt.NtQueryDirectoryObject.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                          wintypes.ULONG, wintypes.BOOLEAN,
                                          wintypes.BOOLEAN,
                                          ctypes.POINTER(wintypes.ULONG),
                                          ctypes.POINTER(wintypes.ULONG)]
    nt.NtQueryDirectoryObject.restype = ctypes.c_long
    nt.NtClose.argtypes = [wintypes.HANDLE]

    if not root.startswith(_BS):
        root = _BS + root          # 内核对象路径必须有前导反斜杠
    ubuf = ctypes.create_unicode_buffer(root)
    us = UNICODE_STRING(len(root) * 2, (len(root) + 1) * 2,
                        ctypes.cast(ubuf, ctypes.c_void_p))
    oa = OBJECT_ATTRIBUTES(ctypes.sizeof(OBJECT_ATTRIBUTES), None,
                           ctypes.pointer(us), 0x40, None, None)
    h = wintypes.HANDLE()
    _st_open = nt.NtOpenDirectoryObject(ctypes.byref(h), 0x0001,
                                ctypes.byref(oa)) & 0xFFFFFFFF
    if _DBG:
        print(f'    [dbg] open root={root!r} st=0x{_st_open:08X}')
    if _st_open != 0:
        return []

    names = []
    try:
        for size in (1 << 20, 8 << 20, 32 << 20):
            raw = ctypes.create_string_buffer(size)
            ctx = wintypes.ULONG(0)
            ret = wintypes.ULONG(0)
            st = nt.NtQueryDirectoryObject(h, ctypes.byref(raw), size, False,
                                           True, ctypes.byref(ctx),
                                           ctypes.byref(ret))
            st_u = st & 0xFFFFFFFF            # c_long 是**有符号**，必须先归一化
            if _DBG:
                print(f'    [dbg] size={size} st=0x{st_u:08X} ret={ret.value} ctx={ctx.value}')
            if st_u == 0xC0000023:            # STATUS_BUFFER_TOO_SMALL -> 换更大缓冲
                continue
            if st_u not in (0, 0x00000105):   # 0 / STATUS_MORE_ENTRIES
                break
            base = ctypes.addressof(raw)
            off = 0
            while off + 32 <= ret.value and len(names) < max_items:
                nlen = int.from_bytes(ctypes.string_at(base + off, 2), "little")
                tlen = int.from_bytes(ctypes.string_at(base + off + 16, 2),
                                      "little")
                if not nlen and not tlen:
                    break
                nptr = int.from_bytes(ctypes.string_at(base + off + 8, 8),
                                      "little")
                if nlen and base <= nptr < base + size:
                    try:
                        names.append(ctypes.wstring_at(nptr, nlen // 2))
                    except Exception:              # noqa: BLE001
                        pass
                off += 32
            break
    finally:
        try:
            nt.NtClose(h)
        except Exception:                          # noqa: BLE001
            pass
    return names


def _current_session() -> int:
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.ProcessIdToSessionId.argtypes = [wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
        k32.GetCurrentProcessId.restype = wintypes.DWORD
        sid = wintypes.DWORD(0)
        if k32.ProcessIdToSessionId(k32.GetCurrentProcessId(),
                                    ctypes.byref(sid)):
            return int(sid.value)
    except Exception:                              # noqa: BLE001
        pass
    return 0


def _peek_header(name: str):
    """只读 64 字节头，判断是不是 LKVM v1 段"""
    try:
        rd = LkvmReader(name)
        if not rd.open():
            return None
        info = dict(rd.info or {})
        rd.close()
        return info
    except Exception:                              # noqa: BLE001
        return None


def discover_streams(keyword: str = "", limit: int = 32, deep: bool = True):
    """UM 的 discover_shm_streams：扫本会话对象目录，挑出 LKVM v1 段

    返回 [{name,width,height,fmt,seq,writer_pid,alive,age_ms,stalled}]
    deep=False 只试名字里像 lkvm/kvm 的对象（快）；deep=True 全部试一遍（准，但多几十毫秒）
    """
    sid = _current_session()
    roots = []
    if sid:
        roots.append("Sessions" + _BS + str(sid) + _BS + "BaseNamedObjects")
    roots.append("BaseNamedObjects")
    names, seen = [], set()
    for root in roots:
        try:
            for nm in _nt_directory_objects(root):
                if nm in seen:
                    continue
                seen.add(nm)
                names.append(nm)
        except Exception:                          # noqa: BLE001
            continue
    head = [n for n in names if "lkvm" in n.lower() or "kvm" in n.lower()]
    tail = [n for n in names if n not in set(head)]
    cands = head + (tail if deep else [])
    out = []
    for nm in cands:
        if keyword and keyword.lower() not in nm.lower():
            continue
        info = _peek_header(nm)
        if not info or info.get("version") != 1:
            continue
        out.append({"name": nm, "width": info.get("width"),
                    "height": info.get("height"), "fmt": info.get("fmt"),
                    "seq": info.get("seq"),
                    "writer_pid": info.get("writer_pid"),
                    "alive": info.get("alive"),
                    "age_ms": info.get("age_ms"),
                    "stalled": info.get("stalled")})
        if len(out) >= limit:
            break
    return out


def pick_active(streams: list):
    """自动选择"活跃"的源：seq 最大且 writer 还活着"""
    cand = [s for s in streams if s.get("seq")]
    if not cand:
        return streams[0] if streams else None
    cand.sort(key=lambda s: (bool(s.get("alive")), int(s.get("seq") or 0)),
              reverse=True)
    return cand[0]


def probe_status(name: str = "") -> dict:
    """UM 的 probe_shm_status：返回 ready / message（沿用 UM 的文案）"""
    if not name:
        streams = discover_streams()
        if not streams:
            return {"ready": False, "name": "",
                    "message": ("未扫描到活跃的 LKVM v1 共享内存源"
                                "（本机没有段：先点「▶ 接收端(本机)」，"
                                "再让游戏机发送端连上）")}
        best = pick_active(streams)
        name = best["name"]
        if not best.get("seq"):
            return {"ready": False, "name": name,
                    "message": "尚未写入有效画面帧 (seq=0)"}
    else:
        name = resolve_name(name)
    rd = LkvmReader(name)
    if not rd.open():
        return {"ready": False, "name": name,
                "message": f"共享内存未开启或无写入信号（{name}）"}
    info = dict(rd.info or {})
    rd.close()
    if not info.get("writer_pid"):
        return {"ready": False, "name": name,
                "message": ("段已存在但无写入进程（writer_pid=0）："
                            "检查游戏机发送端是否已连上本机接收端")}
    if not info.get("seq"):
        return {"ready": False, "name": name,
                "message": "接收端已建段，等第一帧（游戏机发送端还没开始推流）"}
    if info.get("stalled"):
        return {"ready": False, "name": name,
                "message": "检测到对方程序已停止向共享内存写入新画面",
                "age_ms": info.get("age_ms")}
    return {"ready": True, "name": name, "age_ms": info.get("age_ms"),
            "message": "共享内存已开启并正在写入"}


PAGE_READWRITE = 0x04
FILE_MAP_WRITE = 0x0002
FILE_MAP_ALL_ACCESS = 0x000F001F
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_ALREADY_EXISTS = 183


def _align_slot(n: int) -> int:
    """slot 容量按 4096 对齐（与 UnifiedMonitor 指南一致）"""
    return max(6144, ((int(n) + 4095) // 4096) * 4096)


def _pid_alive(pid: int) -> bool:
    """写入端 pid 是否还活着（PROCESS_QUERY_LIMITED_INFORMATION）"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int,
                                    ctypes.c_uint32]
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        k32.CloseHandle(ctypes.c_void_p(h))
        return True
    except Exception:                              # noqa: BLE001
        return False


class LkvmWriter:
    """LKVM v1 写入端（CreateFileMapping + MapViewOfFile，双缓冲防撕裂）

    用法:
        w = LkvmWriter("LocalKVM_Frame_v1")
        if w.open(1920, 1080):        # fmt 固定 BGR(1)
            w.publish(frame)          # frame: HxWx3 uint8 (BGR)
        w.close()                     # 会先把 writer_pid 写 0
    """

    def __init__(self, name: str = "LocalKVM_Frame_v1", *,
                 fmt_code: int = 1, ts_mode: str = "perf", log=print):
        self.name = normalize_name(name)
        self.fmt = int(fmt_code)
        self.ts_mode = str(ts_mode or "perf").lower()
        self.log = log
        self._k32 = None
        self._h = None            # 映射句柄
        self._ptr = None          # ctypes 视图基址
        self.w = self.h = 0
        self.slot = 0
        self.seq = 0
        self.active = 1           # 首次写入落到 slot0（与官方 demo 一致）
        self.pid = 0
        self.error = ""
        self.published = 0

    # ---------------------------------------------------------------- 打开
    def open(self, width: int, height: int, *, force: bool = False) -> bool:
        import os
        try:
            w, h = int(width), int(height)
            if w < 64 or h < 64:
                self.error = f"分辨率太小 {w}x{h}"
                return False
            bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
            need = w * h * bpp
            slot = _align_slot(need)
            size = HEADER_SIZE + 2 * slot

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateFileMappingW.restype = ctypes.c_void_p
            k32.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_uint32,
                                               ctypes.c_uint32, ctypes.c_uint32,
                                               ctypes.c_wchar_p]
            k32.MapViewOfFile.restype = ctypes.c_void_p
            k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.c_uint32, ctypes.c_uint32,
                                          ctypes.c_size_t]
            handle = k32.CreateFileMappingW(
                INVALID_HANDLE_VALUE, None, PAGE_READWRITE, 0, size, self.name)
            err = ctypes.get_last_error()
            if not handle:
                self.error = f"CreateFileMappingW 失败 err={err}"
                return False
            if err == ERROR_ALREADY_EXISTS and not force:
                # 已有同名段: 判断是"活的写入端"还是"残留"（pid=0/进程已死/从未发布）
                other = LkvmReader(self.name)
                info, pid = {}, -1
                if other.open():
                    info = dict(other.info or {})
                    pid = int(info.get("writer_pid") or 0)
                other.close()
                alive = bool(pid > 0 and _pid_alive(pid))
                slot_ok = (int(info.get("slot_size") or 0) >= slot)
                if alive and slot_ok:
                    k32.CloseHandle(ctypes.c_void_p(handle))
                    self.error = (f"共享内存 {self.name} 已存在活跃写入端"
                                  f"（writer_pid={pid}）；如需接管设 force=true，"
                                  f"或先停掉 lkvm_net recv")
                    return False
                # 残留/僵死/空段 -> 接管（沿用已有 slot 容量，避免超出映射长度）
                if not slot_ok and int(info.get("slot_size") or 0) > 0:
                    k32.CloseHandle(ctypes.c_void_p(handle))
                    self.error = (f"已有段 slot_size={info.get('slot_size')} "
                                  f"< 需要 {slot}，无法接管；先关掉占用方")
                    return False
                if info.get("slot_size"):
                    slot = int(info["slot_size"])
                    size = HEADER_SIZE + 2 * slot
                self.log(f"[shm] 接管残留共享内存 {self.name}"
                         f"（原 writer_pid={pid}，slot={slot}）")
            ptr = k32.MapViewOfFile(ctypes.c_void_p(handle),
                                    FILE_MAP_ALL_ACCESS, 0, 0, 0)
            if not ptr:
                self.error = (f"MapViewOfFile 失败 err="
                              f"{ctypes.get_last_error()}")
                k32.CloseHandle(ctypes.c_void_p(handle))
                return False

            self._k32 = k32
            self._h = handle
            self._ptr = ptr
            self.w, self.h, self.slot = w, h, slot
            self.seq = 0
            self.active = 1
            self.pid = int(os.getpid())   # published 累计值不因 resize 归零
            self._write_header(empty=True)
            self.error = ""
            return True
        except Exception as e:                     # noqa: BLE001
            self.error = f"打开失败: {e!r}"
            return False

    # ---------------------------------------------------------------- 头
    def _ts(self) -> int:
        if self.ts_mode == "time":
            return int(time.time_ns())
        return int(time.perf_counter_ns())

    def _write_header(self, *, empty: bool = False) -> None:
        if self._ptr is None:
            return
        bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
        dlen = 0 if empty else self.w * self.h * bpp
        w = 0 if empty else self.w
        hh = 0 if empty else self.h
        raw = _HDR.pack(MAGIC, 1, self.slot, self.active & 1, w, hh, self.fmt,
                        dlen, self.seq, self._ts(),
                        0 if empty else self.pid)
        ctypes.memmove(self._ptr, raw, HEADER_SIZE)

    # ---------------------------------------------------------------- 发布
    def publish(self, frame) -> int:
        """frame: HxWx3(BGR) / HxWx4(BGRA) / 连续 bytes；返回新的 seq"""
        if self._ptr is None:
            return 0
        if frame is None:
            return self.seq
        if isinstance(frame, (bytes, bytearray, memoryview)):
            buf = bytes(frame)
            h = w = 0
        else:
            arr = np.ascontiguousarray(frame)
            h, w = int(arr.shape[0]), int(arr.shape[1])
            ch = int(arr.shape[2]) if arr.ndim == 3 else 1
            if ch == 4 and self.fmt != 3:
                arr = arr[:, :, :3]
                ch = 3
            fmt = 1 if ch == 3 else (3 if ch == 4 else self.fmt)
            if fmt != self.fmt:
                # 帧格式与段落不一致 -> 只取前 3 通道，保持段为 BGR
                if ch >= 3:
                    arr = np.ascontiguousarray(arr[:, :, :3])
                    fmt = 1
            self.fmt = fmt
            bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
            need = w * h * bpp
            if (w, h) != (self.w, self.h) or need > self.slot:
                if not self.resize(w, h):
                    return self.seq
            # 零拷贝: 直接从 ndarray 缓冲区 memmove（不再 tobytes() 复制 6MB）
            bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
            dlen = min(int(w) * int(h) * bpp, self.slot)
            nxt = 1 - (self.active & 1) if self.seq > 0 else 0
            off = HEADER_SIZE + nxt * self.slot
            ctypes.memmove(self._ptr + off, arr.ctypes.data, dlen)
            self.seq += 1
            self.active = nxt
            self.w, self.h = w, h
            self._write_header()
            self.published += 1
            return self.seq

        bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
        dlen = len(buf)
        if dlen > self.slot:
            dlen = self.slot
        if w and h:
            self.w, self.h = w, h

        nxt = 1 - (self.active & 1) if self.seq > 0 else 0
        off = HEADER_SIZE + nxt * self.slot
        ctypes.memmove(self._ptr + off, buf, dlen)

        self.seq += 1
        self.active = nxt
        self._write_header()
        self.published += 1
        return self.seq

    # ---------------------------------------------------------------- 重建
    def resize(self, width: int, height: int) -> bool:
        """分辨率变化: 关掉旧映射、按新尺寸重建（读取端会短暂读不到，随后重连）"""
        if (int(width), int(height)) == (self.w, self.h):
            return True
        old = (self.w, self.h)
        self.close(silent=True)
        if not self.open(width, height):
            self.error = f"重建失败（{old[0]}x{old[1]} -> {width}x{height}）: {self.error}"
            return False
        self.log(f"[shm] 分辨率变化 {old[0]}x{old[1]} -> {width}x{height}，"
                 f"已重建共享内存 {self.name}")
        return True

    # ---------------------------------------------------------------- 关闭
    def close(self, silent: bool = False):
        if self._ptr is None:
            return
        try:
            self._write_header(empty=True)      # writer_pid=0（读取端立刻知道写入端没了）
        except Exception:                        # noqa: BLE001
            pass
        try:
            self._k32.UnmapViewOfFile(ctypes.c_void_p(self._ptr))
        except Exception:                        # noqa: BLE001
            pass
        try:
            self._k32.CloseHandle(ctypes.c_void_p(self._h))
        except Exception:                        # noqa: BLE001
            pass
        self._ptr = None
        self._h = None
        if not silent:
            self.log(f"[shm] 已关闭 LKVM v1 共享内存输出 {self.name} "
                     f"（累计发布 {self.published} 帧）")

    # ---------------------------------------------------------------- 状态
    @property
    def ready(self) -> bool:
        return self._ptr is not None

    def describe(self) -> str:
        if not self.ready:
            return f"{self.name} 未开启"
        bpp = FORMATS.get(self.fmt, ("BGR", 3, "24bpp"))[1]
        return (f"{self.name} {self.w}x{self.h} "
                f"{FORMATS.get(self.fmt, ('?', 0, '?'))[0]} "
                f"slot={self.slot} dlen={self.w * self.h * bpp}")


class LkvmReader:
    """只读读取器（attach-only）"""

    def __init__(self, name: str, log=print):
        self.name = normalize_name(name)
        self.log = log
        self.hmap = None
        self.view = None
        self.size = 0
        self.last_seq = 0
        self.info: dict = {}
        self.error = ""
        self._k32 = None

    # ---------------- 生命周期 ----------------
    def open(self) -> bool:
        if self.view is not None:
            return True
        if not self.name:
            self.error = "共享内存名称为空"
            return False
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenFileMappingW.restype = ctypes.c_void_p
        k.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int,
                                       ctypes.c_wchar_p]
        h = k.OpenFileMappingW(FILE_MAP_READ, 0, self.name)
        if not h:
            self.error = (f"打不开共享内存「{self.name}」"
                          f"(写入端没启动 / 名字不对 / 32/64 位不一致)")
            return False
        k.MapViewOfFile.restype = ctypes.c_void_p
        k.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                    ctypes.c_uint32, ctypes.c_uint32,
                                    ctypes.c_size_t]
        view = k.MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0)
        if not view:
            k.CloseHandle(ctypes.c_void_p(h))
            self.error = "MapViewOfFile 失败"
            return False
        self._k32, self.hmap, self.view = k, h, view
        k.VirtualQuery.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MBI),
                                   ctypes.c_size_t]
        mbi = _MBI()
        self.size = int(mbi.RegionSize) if k.VirtualQuery(
            view, ctypes.byref(mbi), ctypes.sizeof(mbi)) else 0
        if self._parse() is None:
            self.error = "协议头校验失败（不是 LKVM v1 双缓冲段）"
            self.close()
            return False
        self.error = ""
        return True

    def close(self):
        k = self._k32
        try:
            if k is not None and self.view:
                k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
                k.UnmapViewOfFile(self.view)
        except Exception:                          # noqa: BLE001
            pass
        try:
            if k is not None and self.hmap:
                k.CloseHandle.argtypes = [ctypes.c_void_p]
                k.CloseHandle(ctypes.c_void_p(self.hmap))
        except Exception:                          # noqa: BLE001
            pass
        self.view = self.hmap = None
        self.size = 0

    @property
    def ready(self) -> bool:
        return self.view is not None and bool(self.info)

    # ---------------- 头部 ----------------
    def _bytes(self, off: int, n: int) -> bytes:
        if self.view is None or n <= 0:
            return b""
        if self.size and off + n > self.size:
            n = max(0, self.size - off)
        if n <= 0:
            return b""
        return ctypes.string_at(self.view + off, n)

    def _parse(self):
        raw = self._bytes(0, HEADER_SIZE)
        if len(raw) < HEADER_SIZE or raw[:4] != MAGIC:
            return None
        (magic, ver, slot, active, w, h, fmt, dlen,
         seq, ts_ns, pid) = _HDR.unpack_from(raw, 0)
        # guide: 头创建时先写 w=h=0、seq=0（"还没有帧"），w/h 只在 seq>=1 时才必须合法
        if ver != 1 or slot < 64 or active not in (0, 1):
            return None
        # 空段（打开后还没发布过帧）: w=h=0 且 data_len=0 -> 当作"还没有帧"
        if (w == 0 or h == 0) and int(dlen) == 0:
            return {"version": ver, "slot_size": slot, "active_slot": active,
                    "width": 0, "height": 0, "fmt_code": fmt,
                    "fmt": FORMATS.get(fmt, ("?", 0, "?"))[0],
                    "data_len": 0, "seq": seq, "timestamp_ns": ts_ns,
                    "writer_pid": pid, "alive": bool(pid),
                    "age_ms": -1.0, "stalled": False,
                    "mapping_size": self.size, "empty": True}
        if seq > 0 and (w < 64 or h < 64 or w > 4096 or h > 2160):
            return None
        if seq == 0 and (w or h):
            return None
        if self.size and self.size < HEADER_SIZE + 2 * slot:
            return None
        now_ns = time.perf_counter_ns()
        age_ms = (now_ns - ts_ns) / 1e6 if ts_ns else -1.0
        self.info = {"version": ver, "slot_size": slot, "active_slot": active,
                     "width": w, "height": h, "fmt_code": fmt,
                     "fmt": FORMATS.get(fmt, ("?", 0, "?"))[0],
                     "data_len": dlen, "seq": seq, "timestamp_ns": ts_ns,
                     "writer_pid": pid, "alive": bool(pid),
                     "age_ms": age_ms,
                     "stalled": bool(seq and age_ms > 2000.0),
                     "mapping_size": self.size}
        return self.info

    # ---------------- 取帧 ----------------
    def read(self, timeout: float = 0.0):
        """-> (frame_bgr | None, seq, t_sec) ; timeout>0 时等到新帧或超时"""
        if self.view is None and not self.open():
            return None, 0, 0.0
        t_end = None if timeout <= 0 else (time.perf_counter() + timeout)
        while True:
            h1 = self._parse()
            if h1 is None:
                return None, self.last_seq, 0.0
            seq1 = h1["seq"]
            if seq1 == 0:                              # 头已建但还没发布过帧
                return None, 0, 0.0
            if int(h1.get("width") or 0) <= 0 or int(h1.get("height") or 0) <= 0:
                return None, 0, 0.0                    # 空段（残留写入端未发布）
            if seq1 == self.last_seq:
                if t_end is None or time.perf_counter() >= t_end:
                    return None, seq1, 0.0
                time.sleep(0.001)
                continue
            slot, active = h1["slot_size"], h1["active_slot"]
            want = frame_bytes(h1["width"], h1["height"], h1["fmt_code"])
            if int(h1["data_len"]) != want or want > slot:
                # guide: data_len 必须等于理论长度；不符说明写入端在换分辨率/半帧
                time.sleep(0.001)
                continue
            payload = self._bytes(HEADER_SIZE + active * slot, want)
            h2 = self._parse()
            ok = False
            if h2 is not None:
                if (h2["seq"] == seq1 and h2["active_slot"] == active):
                    ok = True                                  # Case A
                elif (h2["seq"] == seq1 + 1
                      and h2["active_slot"] == 1 - active
                      and h2["width"] == h1["width"]
                      and h2["height"] == h1["height"]
                      and h2["fmt_code"] == h1["fmt_code"]):
                    ok = True                                  # Case B
            if not ok:
                # 撕裂/换帧中：立刻重试一次（不 sleep 长，避免丢帧率）
                continue
            # 生产者重启：seq 回退
            if seq1 < self.last_seq:
                self.last_seq = 0
            self.last_seq = seq1
            frame = self._decode(payload, h1)
            if frame is None:
                return None, seq1, 0.0
            ts = h1["timestamp_ns"] / 1e9 if h1["timestamp_ns"] else 0.0
            return frame, seq1, ts

    def _decode(self, payload: bytes, info: dict):
        w, h, fmt = info["width"], info["height"], info["fmt_code"]
        need = frame_bytes(w, h, fmt)
        if len(payload) < need:
            return None
        name, _bpp, layout = FORMATS.get(fmt, ("?", 4, "32bpp"))
        try:
            if fmt == 3:                                   # BGRA
                buf = np.frombuffer(payload[:need], np.uint8)
                return buf.reshape(h, w, 4)[:, :, :3].copy()
            if fmt == 5:                                   # RGBA
                buf = np.frombuffer(payload[:need], np.uint8)
                return buf.reshape(h, w, 4)[:, :, [2, 1, 0]].copy()
            if fmt in (1, 4):                              # BGR / RGB
                buf = np.frombuffer(payload[:need], np.uint8)
                img = buf.reshape(h, w, 3)
                return img.copy() if fmt == 1 else img[:, :, ::-1].copy()
            if layout == "420":                            # NV12/I420/NV21
                import cv2
                yuv = np.frombuffer(payload[:need], np.uint8).reshape(
                    h * 3 // 2, w)
                return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_I420 if fmt == 7
                                    else cv2.COLOR_YUV2BGR_NV12)
            if layout == "422":                            # YUY2/UYVY/YVYU
                import cv2
                yuv = np.frombuffer(payload[:need], np.uint8).reshape(h, w, 2)
                code = {0: cv2.COLOR_YUV2BGR_YUY2,
                        6: cv2.COLOR_YUV2BGR_UYVY,
                        10: cv2.COLOR_YUV2BGR_YVYU}[fmt]
                return cv2.cvtColor(yuv, code)
        except Exception:                              # noqa: BLE001
            return None
        return None

    def age_ms(self) -> float:
        ts = (self.info or {}).get("timestamp_ns") or 0
        return (time.perf_counter_ns() - ts) / 1e6 if ts else -1.0


class LkvmFrameSource:
    """给 kingsman 用的帧源：后台线程按 fps 轮询，只保留最新一帧

    接口对齐 core.capture.CaptureThread 的消费端用法：
        acquire(consumer) / release(consumer) / latest() -> (frame, seq, t_seq) / status()
    """

    def __init__(self, name: str, fps: float = 60.0, log=print):
        self.name = name
        self.fps = max(1.0, float(fps or 60.0))
        self.log = log
        self.rd = LkvmReader(name, log=log)
        self._th = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._frame = None
        self._seq = 0
        self._t_seq = 0.0          # 本地收到该帧的时间（monotonic 秒）
        self._age_ms = -1.0
        self._fps_ema = 0.0
        self._fails = 0
        self._consumers: set[str] = set()

    # -------- 生命周期 --------
    def start(self) -> bool:
        if self.rd.view is None and not self.rd.open():
            self.log(f"[lkvm] {self.rd.error}")
            return False
        if self._th is not None and self._th.is_alive():
            return True
        self._stop.clear()
        self._th = threading.Thread(target=self._loop, name="lkvm-capture",
                                    daemon=True)
        self._th.start()
        i = self.rd.info
        self.log(f"[lkvm] 已连接 {self.name} {i['width']}×{i['height']} "
                 f"{i['fmt']} writer_pid={i['writer_pid']} fps={self.fps:.0f}")
        return True

    def stop(self, timeout: float = 2.0):
        self._stop.set()
        th = self._th
        if th is not None and th.is_alive():
            th.join(timeout=timeout)
        self._th = None
        self.rd.close()

    # -------- 消费者(与 CaptureThread 同语义) --------
    def acquire(self, consumer: str = "default") -> bool:
        self._consumers.add(consumer)
        return self.start() if self._th is None else self.ready_now()

    def release(self, consumer: str = "default"):
        self._consumers.discard(consumer)
        if not self._consumers:
            self.stop()

    def ready_now(self) -> bool:
        return self.rd.ready

    def latest(self):
        with self._lock:
            return self._frame, self._seq, self._t_seq

    @property
    def fps_ema(self) -> float:
        return self._fps_ema

    @property
    def fails(self) -> int:
        return self._fails

    @property
    def age_ms(self) -> float:
        return self._age_ms

    def status(self) -> dict:
        i = dict(self.rd.info or {})
        i0 = self.rd.info or {}
        return {"source": "lkvm", "name": self.name, "connected": self.rd.ready,
                "alive": bool(i0.get("alive")), "stalled": bool(i0.get("stalled")),
                "frame": None if self._frame is None else
                (self._frame.shape[1], self._frame.shape[0]),
                "seq": self._seq, "fps": round(self._fps_ema, 1),
                "age_ms": round(self._age_ms, 2), "fails": self._fails,
                "writer_pid": i.get("writer_pid"),
                "fmt": i.get("fmt"), "error": self.rd.error}

    # -------- 采集线程 --------
    def _loop(self):
        period = 1.0 / self.fps
        t_next = time.perf_counter()
        last_seq = 0
        while not self._stop.is_set():
            frame, seq, ts = self.rd.read(timeout=0.0)
            now = time.perf_counter()
            if frame is not None and seq != last_seq:
                last_seq = seq
                with self._lock:
                    self._frame = frame
                    self._seq = seq
                    self._t_seq = now
                self._age_ms = self.rd.age_ms()
                dt = now - (self._t_seq or now)
                inst = 1.0 / max(1e-3, dt) if dt > 1e-3 else self.fps
                self._fps_ema = (self._fps_ema * 0.9 + inst * 0.1
                                 if self._fps_ema else inst)
            else:
                self._fails += 1 if frame is None else 0
            t_next += period
            dt = t_next - time.perf_counter()
            if dt > 0:
                time.sleep(min(dt, 0.05))
            else:
                t_next = time.perf_counter()