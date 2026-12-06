"""UM 模型取证：枚举目标进程内存里的**所有** ONNX 模型，并报每个模型的类别数

用途：判断"真假识别"是 (A) UM 另有第二模型/分类器，还是 (B) 单类检测器 + 下游时序逻辑。

用法（UM 运行时）：
    .venv\\Scripts\\python.exe tools\\scan_um_models.py --proc 1234
    .venv\\Scripts\\python.exe tools\\scan_um_models.py --name "UnifiedMonitor*"
    # 可选：把找到的模型都转存出来
    ... --dump-dir logs/um_models
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import glob
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x20, 0x40, 0x80}          # RW / RO / WRITECOPY / EXECUTE_*


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def find_pid(name=None, pid=None):
    if pid:
        return int(pid)
    import subprocess
    pat = name or "*"
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-Process | Where-Object {{ $_.ProcessName -like '{pat}' }} | "
                          "Select-Object -First 1 -ExpandProperty Id"],
                         capture_output=True, text=True)
    s = (out.stdout or "").strip()
    return int(s) if s.isdigit() else None


def regions(h):
    addr = 0
    mbi = MEMORY_BASIC_INFORMATION()
    size = ctypes.sizeof(mbi)
    while k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), size) == size:
        if (mbi.State == MEM_COMMIT and not (mbi.Protect & PAGE_GUARD)
                and not (mbi.Protect & PAGE_NOACCESS) and (mbi.Protect & 0xFF) in READABLE):
            yield int(mbi.BaseAddress), int(mbi.RegionSize)
        addr = int(mbi.BaseAddress) + int(mbi.RegionSize)
        if addr > 0x7FFFFFFFFFFF:
            break


def try_read(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    n = ctypes.c_size_t(0)
    ok = k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n))
    return buf.raw[:n.value] if ok else b""


def scan(h, dump_dir=None, min_size=2 * 1024 * 1024):
    """找 ONNX 模型：protobuf 里 ir_version(1) + producer_name(2) 通常紧挨开头"""
    found = []
    for base, size in regions(h):
        if size < 4096:
            continue
        data = try_read(h, base, size)
        if not data:
            continue
        idx = 0
        while True:
            i = data.find(b"onnx", idx)
            if i < 0:
                break
            idx = i + 4
            # 往前退到可能的 protobuf 起点（字段 1 = ir_version 的 varint）
            for back in range(2, 40):
                st = i - back
                if st < 0:
                    break
                head = data[st:st + back]
                if not head or head[0] != 0x08:
                    continue
                blob = data[st:]
                # 找 graph 字段(7) 的特征：0x3A 后跟长度
                if b"\x3a" not in blob[:200]:
                    continue
                found.append((base + st, blob[:min_size * 20]))
                break
    # 去重（同一起点只留一个）
    seen, uniq = set(), []
    for a, b in found:
        if a in seen:
            continue
        seen.add(a)
        uniq.append((a, b))
    return uniq


def probe_model(blob):
    """用 onnxruntime 直接吃这块字节，返回 (ok, 输入形状, 输出形状, 类别数估计)"""
    try:
        import numpy as np
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.log_severity_level = 4
        sess = ort.InferenceSession(blob, so, providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0]
        out = sess.get_outputs()[0]
        nc = -1
        shape = None
        try:
            h, w = 512, 768
            if isinstance(inp.shape[2], int):
                h = inp.shape[2]
            if isinstance(inp.shape[3], int):
                w = inp.shape[3]
            y = sess.run(None, {inp.name: np.zeros((1, 3, h, w), np.float32)})[0]
            shape = tuple(y.shape)
            if len(shape) >= 2:
                nc = int(shape[1]) - 4
        except Exception:                        # noqa: BLE001
            pass
        return True, tuple(inp.shape), shape, nc
    except Exception as e:                        # noqa: BLE001
        return False, str(e), None, -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int)
    ap.add_argument("--name", default="*")
    ap.add_argument("--dump-dir", default="")
    ap.add_argument("--min-size", type=int, default=2 * 1024 * 1024)
    a = ap.parse_args()

    pid = find_pid(a.name, a.pid)
    if not pid:
        print(f"❌ 没找到目标进程（name={a.name!r}）。先启动 UM 再跑本工具。")
        return 2
    print(f"=== 目标进程 pid={pid} ===")
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        print("❌ OpenProcess 失败（权限/进程已退出）")
        return 3
    blobs = scan(h, a.dump_dir, a.min_size)
    print(f"  找到 {len(blobs)} 个候选 ONNX 起点")
    ok_n = 0
    for i, (addr, blob) in enumerate(blobs):
        ok, ins, outs, nc = probe_model(blob)
        tag = "✅" if ok else "✗"
        print(f"  [{i}] @0x{addr:X} {len(blob)/1048576:7.1f}MB {tag} in={ins} out={outs} nc≈{nc}")
        if ok:
            ok_n += 1
            if a.dump_dir:
                os.makedirs(a.dump_dir, exist_ok=True)
                p = os.path.join(a.dump_dir, f"um_model_{i}_nc{nc}.onnx")
                open(p, "wb").write(blob)
                print(f"       -> {p}")
    print(f"\n  可加载模型 {ok_n} 个；类别数 >1 的模型数 = "
          f"{sum(1 for m in blobs if probe_model(m[1])[3] > 1)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())