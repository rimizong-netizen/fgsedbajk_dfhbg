"""推理计算后端枚举 + 选择（DirectML 设备 / CPU）

给「推理计算后端」面板用：
  · list_devices()  -> [{id, name, vram_gb, kind, provider, label}]
      id/name/vram 来自 DXGI（CreateDXGIFactory1 → EnumAdapters1 → GetDesc）
      provider = "dml:<i>"（DirectML 第 i 块卡）；CPU 也作为一项
  · providers_for(choice) -> onnxruntime provider 列表（含 CPU 兜底）
  · describe(choice, devices) -> 面板上那行状态文字
"""

import ctypes
import ctypes.wintypes as wt

ROOT = None

_DEVICE_TYPE = {0: "其它", 1: "其它", 2: "软件", 3: "软件", 4: "独显", 5: "集显"}
_VIRTUAL_KEYS = ("virtual display", "basic render", "basic display",
                 "remote display", "indirect display", "idd", "parsec",
                 "spacedesk", "gameviewer")


class _DXGI_ADAPTER_DESC(ctypes.Structure):
    _fields_ = [("Description", wt.WCHAR * 128),
                ("VendorId", wt.UINT),
                ("DeviceId", wt.UINT),
                ("SubSysId", wt.UINT),
                ("Revision", wt.UINT),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", ctypes.c_byte * 8),
                ("Flags", wt.UINT)]


def _dxgi_adapters():
    """-> [(name, vram_bytes, kind)]；失败返回 []"""
    out = []
    try:
        dxgi = ctypes.WinDLL("dxgi.dll")
    except Exception:                              # noqa: BLE001
        return out
    IID_IDXGIFactory1 = (ctypes.c_byte * 16)(
        0x36, 0x1A, 0x6E, 0x77, 0x63, 0x1C, 0x1E, 0x4B,
        0xBC, 0xE7, 0x86, 0xE5, 0x8A, 0x62, 0x1F, 0x5F)
    factory = ctypes.c_void_p()
    try:
        hr = dxgi.CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory1),
                                     ctypes.byref(factory))
    except Exception:                              # noqa: BLE001
        return out
    if hr != 0 or not factory:
        return out

    def _vtbl(obj):
        return ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]

    try:
        vt = _vtbl(factory)
        EnumAdapters1 = ctypes.WINFUNCTYPE(wt.HRESULT, ctypes.c_void_p, wt.UINT,
                                           ctypes.POINTER(ctypes.c_void_p))(vt[12])
        i = 0
        while i < 8:
            ad = ctypes.c_void_p()
            if EnumAdapters1(factory, i, ctypes.byref(ad)) != 0 or not ad:
                break
            avt = _vtbl(ad)
            GetDesc1 = ctypes.WINFUNCTYPE(wt.HRESULT, ctypes.c_void_p,
                                          ctypes.POINTER(_DXGI_ADAPTER_DESC))(avt[10])
            desc = _DXGI_ADAPTER_DESC()
            if GetDesc1(ad, ctypes.byref(desc)) == 0:
                name = str(desc.Description).strip()
                vram = int(desc.DedicatedVideoMemory)
                kind = "独显" if vram >= 512 * 1024 * 1024 else "集显"
                if name:
                    out.append((name, vram, kind))
            Rel = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(avt[2])
            Rel(ad)
            i += 1
        RelFac = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vt[2])
        RelFac(factory)
    except Exception:                              # noqa: BLE001
        return out
    return out


def _cim_adapters():
    """DXGI 不可用时的兜底：Win32_VideoController（名称 + 显存）"""
    out = []
    try:
        import json
        import subprocess
        ps = ("Get-CimInstance Win32_VideoController | "
              "Select-Object Name,AdapterRAM | ConvertTo-Json -Compress")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=15)
        raw = (r.stdout or "").strip()
        if not raw:
            return out
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        for d in data:
            name = str(d.get("Name") or "").strip()
            vram = int(d.get("AdapterRAM") or 0)
            if not name or "Remote" in name or "Basic" in name:
                continue
            kind = "独显" if vram >= 512 * 1024 * 1024 else "集显"
            out.append((name, vram, kind))
    except Exception:                              # noqa: BLE001
        return out
    return out


def _is_virtual(name: str) -> bool:
    """虚拟显示适配器（DXGI 里也会枚举出来，但拿它跑推理毫无意义）"""
    n = str(name).lower()
    return any(k in n for k in _VIRTUAL_KEYS)


def _vram_of(name: str, vram_bytes: int) -> float:
    """显存 GB：显卡名里的规格优先（GTX 1060 6GB），DXGI 值可疑时忽略"""
    import re
    m = re.search(r"(\d{1,2})\s*GB", name, re.I)
    from_name = float(m.group(1)) if m else 0.0
    from_dxgi = vram_bytes / (1024 ** 3)
    if from_name > 0 and abs(from_dxgi - from_name) > 0.6:
        return from_name
    return round(from_dxgi, 1) if from_dxgi > 0 else from_name


def list_devices() -> list:
    """枚举可选后端（DirectML 每块硬件 GPU + CPU 一项）"""
    devs = []
    adapters = _dxgi_adapters()
    if not adapters:
        adapters = _cim_adapters()
    for i, (name, vram, kind) in enumerate(adapters):
        gb = _vram_of(name, vram)
        virt = _is_virtual(name)
        devs.append({
            "id": f"dml:{i}", "provider": "DmlExecutionProvider",
            "device_id": i, "name": name,
            "vram_gb": gb, "kind": ("虚拟显示" if virt else kind),
            "virtual": virt,
            "label": (f"DirectML {i} · {name} ({gb:.1f}GB · {kind}"
                      + (" · 虚拟显示，不建议" if virt else "") + ")"),
        })
    devs.append({"id": "cpu", "provider": "CPUExecutionProvider", "device_id": 0,
                 "name": "CPU", "vram_gb": 0.0, "kind": "处理器", "virtual": False,
                 "label": "CPU · 仅处理器（最慢，兜底用）"})
    return devs


def best_device(devices=None):
    """挑一块最适合跑推理的卡：非虚拟 + 显存最大；没有硬件卡就回退 CPU"""
    devs = devices if devices is not None else list_devices()
    gpus = [d for d in devs if d["id"] != "cpu" and not d.get("virtual")]
    if gpus:
        return max(gpus, key=lambda d: (float(d.get("vram_gb") or 0), -int(d["device_id"])))
    gpus_all = [d for d in devs if d["id"] != "cpu"]
    if gpus_all:
        return gpus_all[0]
    return devs[-1] if devs else None


def find_device(devices, choice: str):
    c = str(choice or "").strip().lower()
    for d in devices:
        if d["id"].lower() == c or d["label"].lower() == c:
            return d
    for d in devices:
        if c and c in d["label"].lower():
            return d
    return devices[0] if devices else None


def providers_for(dev) -> list:
    """按选择生成 ORT provider 列表（CPU 永远兜底）"""
    if not dev:
        return ["CPUExecutionProvider"]
    if dev["id"] == "cpu":
        return ["CPUExecutionProvider"]
    return [dev["provider"], "CPUExecutionProvider"]


def provider_options_for(dev) -> list:
    """与 providers_for 对应的 provider_options"""
    if not dev or dev["id"] == "cpu":
        return [{}]
    return [{"device_id": int(dev.get("device_id") or 0)}, {}]


def describe(choice_label: str, devices: list) -> str:
    gpu_n = len([d for d in devices if d["id"] != "cpu"])
    return (f"● 检测到 {gpu_n} 个硬件 GPU · 当前运行: {choice_label}")