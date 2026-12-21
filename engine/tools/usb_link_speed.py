"""查询 USB 根集线器上各在用端口的真实链路速度（Windows，免第三方依赖）。

用法:  .venv\\Scripts\\python.exe tools\\usb_link_speed.py

读数: Speed 0=LowSpeed, 1=FullSpeed, 2=HighSpeed(USB2 480Mbps), 3=SuperSpeed(USB3)
      bcdUSB 0x0200=USB2, 0x0300=USB3；两者都对应才说明真的跑在 USB3。
"""
import ctypes
import ctypes.wintypes as wt
import struct
import uuid

IOCTL_GET_NODE_CONNECTION_INFO_EX = 0x00220448
GUID_DEVINTERFACE_USB_HUB = "f18a0e88-c30c-11d0-8815-00a0c906bed8"
SPEED = {0: "LowSpeed(USB1.1 1.5M)", 1: "FullSpeed(USB1.1 12M)",
         2: "HighSpeed(USB2 480Mbps)", 3: "SuperSpeed(USB3 5Gbps)"}


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD),
                ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    u = uuid.UUID(text)
    g = _GUID()
    g.Data1, g.Data2, g.Data3 = u.time_low, u.time_mid, u.time_hi_version
    ctypes.memmove(g.Data4, u.bytes_le[8:16], 8)
    return g


def main():
    hub_guid = _guid(GUID_DEVINTERFACE_USB_HUB)
    setup = ctypes.WinDLL("setupapi", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setup.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(_GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
    setup.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID), wt.DWORD,
        ctypes.c_void_p]
    setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
        ctypes.POINTER(wt.DWORD), ctypes.c_void_p]

    hdev = setup.SetupDiGetClassDevsW(ctypes.byref(hub_guid), None, None,
                                      0x12)  # PRESENT|DEVICEINTERFACE
    if not hdev:
        print("SetupDiGetClassDevs 失败")
        return 1
    found = 0
    idx = 0
    while True:
        did = ctypes.create_string_buffer(32)
        struct.pack_into("<I", did, 0, 32)
        if not setup.SetupDiEnumDeviceInterfaces(hdev, None,
                                                 ctypes.byref(hub_guid), idx, did):
            break
        idx += 1
        detail = ctypes.create_string_buffer(1024)
        struct.pack_into("<I", detail, 0,
                         8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
        need = wt.DWORD()
        if not setup.SetupDiGetDeviceInterfaceDetailW(
                hdev, did, detail, 1024, ctypes.byref(need), None):
            continue
        path = ctypes.wstring_at(ctypes.addressof(detail) + 4)
        hd = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
        if hd == wt.HANDLE(-1).value:
            continue
        print(f"hub: {path}")
        for port in range(1, 32):
            buf = ctypes.create_string_buffer(4096)
            struct.pack_into("<I", buf, 0, port)
            ret = wt.DWORD()
            if not k32.DeviceIoControl(hd, IOCTL_GET_NODE_CONNECTION_INFO_EX,
                                       buf, 4096, buf, 4096, ctypes.byref(ret), None):
                continue
            raw = buf.raw[:ret.value]
            if len(raw) < 40:
                continue
            desc = raw[4:22]
            bcd_usb = struct.unpack_from("<H", desc, 2)[0]
            vid, pid = struct.unpack_from("<HH", desc, 8)
            speed = raw[23]
            addr = struct.unpack_from("<H", raw, 25)[0]
            status = struct.unpack_from("<I", raw, 31)[0]
            if status != 1:
                continue
            found += 1
            usb3 = (speed == 3) or (bcd_usb >= 0x0300)
            print(f"  port {port:>2}: speed={speed} {SPEED.get(speed, '?')} "
                  f"vid:pid={vid:04x}:{pid:04x} bcdUSB=0x{bcd_usb:04x} "
                  f"addr={addr}  link={'USB3/SuperSpeed' if usb3 else 'USB2/更低'}")
        k32.CloseHandle(wt.HANDLE(hd))
    if not found:
        print("没有读到任何已连接端口（需要管理员权限？）")
    print("提示: 采集卡 vid:pid=345f:2131；看 link=USB3/SuperSpeed"
          "（bcdUSB>=0x0300 或 ACPI 路径 SSxx 即 SuperSpeed；旧 Speed 字段在 SS 下可能仍报 2）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
