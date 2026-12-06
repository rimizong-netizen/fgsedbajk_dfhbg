"""诊断：打印 4 个候选的头部字节，并比对已知模型头；同时验证跨区段读取"""
import ctypes
import ctypes.wintypes as wt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.scan_um_models import MBI, READABLE, k32, MEM_COMMIT, PAGE_GUARD, PAGE_NOACCESS

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 14988
MODEL = "assets/minigame/shapes_yolo11s.onnx"


def regions_list(h):
    out = []
    addr = 0
    while addr < 0x7FFFFFFFFFFF:
        mbi = MBI()
        n = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not n:
            break
        base = int(mbi.BaseAddress or 0)
        size = int(mbi.RegionSize or 0)
        if (mbi.State == MEM_COMMIT and size and not (mbi.Protect & PAGE_GUARD)
                and mbi.Protect != PAGE_NOACCESS and (mbi.Protect & 0xFF) in READABLE):
            out.append((base, size))
        addr = base + size
        if size == 0:
            addr += 0x1000
    return out


def rd(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)):
        return b""
    return buf.raw[:got.value]


def rd_span(h, addr, total, regs):
    """跨区段读：从 addr 开始连续读 total 字节"""
    out = b""
    cur = addr
    left = total
    for base, size in regs:
        end = base + size
        if cur < base or cur >= end:
            continue
        take = min(left, end - cur)
        chunk = rd(h, cur, take)
        out += chunk
        left -= len(chunk)
        cur += len(chunk)
        if left <= 0 or len(chunk) < take:
            break
    return out


def main():
    h = k32.OpenProcess(0x0400 | 0x0010, False, PID)
    if not h:
        print("OpenProcess 失败")
        return 2
    regs = regions_list(h)
    print(f"  区段数 {len(regs)}，合计 {sum(s for _b, s in regs)/1048576:.0f}MB")

    known = open(MODEL, "rb").read(64) if os.path.exists(MODEL) else b""
    print(f"  已知模型头 16B: {known[:16].hex()}  (大小 {os.path.getsize(MODEL)/1048576:.1f}MB)")

    # 用已知模型头的 32 字节在内存里搜，验证能不能找到"同一个模型"
    needle = known[:32]
    hits = []
    for base, size in regs:
        if size > 512 * 1024 * 1024:
            continue
        data = rd(h, base, size)
        if not data:
            continue
        i = data.find(needle)
        if i >= 0:
            hits.append((base + i, base, size, i))
    print(f"  用已知模型头精确匹配命中 {len(hits)} 处")
    for addr, base, size, i in hits[:6]:
        head = rd_span(h, addr, 32, regs)[:16].hex()
        print(f"    @0x{addr:X}（区段 0x{base:X}, {size/1048576:.1f}MB 内偏移 0x{i:X}）头={head}")
    return 0


if __name__ == "__main__":
    sys.exit(main())