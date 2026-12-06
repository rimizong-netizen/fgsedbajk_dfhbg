"""精确清点 UM 内存里的 ONNX 模型头（强特征：0x08 ir + 0x12 len producer_name）"""
import ctypes
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.scan_um_models import k32, rd, region_list  # noqa: E402

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 14988


def main():
    h = k32.OpenProcess(0x0400 | 0x0010, False, PID)
    if not h:
        print("OpenProcess 失败")
        return 2
    regs = region_list(h)
    print(f"  区段 {len(regs)} 个，合计 {sum(s for _b, s in regs)/1048576:.0f}MB")

    producers = {b"pytorch": 7, b"onnxruntime": 11, b"tf2onnx": 8, b"keras2onnx": 10}
    starts = {}
    for base, size in regs:
        if size > 512 * 1024 * 1024:
            continue
        data = rd(h, base, size)
        if not data:
            continue
        for pname, plen in producers.items():
            needle = bytes([0x12, plen]) + pname
            i = data.find(needle)
            while i >= 0:
                # 头 = 0x08 <ir_version> 0x12 <len> producer
                if i >= 2 and data[i - 2] == 0x08 and data[i - 1] in (6, 7, 8, 9):
                    addr = base + i - 2
                    starts.setdefault(addr, (pname.decode(), int(size), data[i - 2:i + 12].hex()))
                i = data.find(needle, i + 1)
    print(f"  ONNX 模型头候选 {len(starts)} 处：")
    for addr, (pname, rsize, head) in sorted(starts.items()):
        print(f"    @0x{addr:X}  producer={pname:<12} 所在区段 {rsize/1048576:7.1f}MB  头={head}")
    return 0


if __name__ == "__main__":
    sys.exit(main())