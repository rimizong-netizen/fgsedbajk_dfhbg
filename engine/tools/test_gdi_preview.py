"""GDI 预览表面单元测试

覆盖:
  ① BITMAPINFOHEADER 打包: biHeight 为负(top-down)、32bpp、biSizeImage=stride*h
  ② 24bpp 行对齐 stride = ((w*3+3)//4)*4
  ③ blit_to_memory_dc: 画一张"上红下蓝"的图刷进内存 DC 再读回 → 方向不变(不是倒立)、颜色通道正确
  ④ 奇数宽度(如 113 x 71)也不花屏: 读回每个像素都与源一致（验证 4 字节对齐/stride）
  ⑤ 非数组/维度错误 -> 返回 False（不会抛异常）
  ⑥ GdiSurface(无效 HWND) -> ok=False、blit 返回 False（降级条件成立）
  ⑦ ui/preview.py 已接入 GDI 且有 Tk 回退分支
"""
import os
import struct
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


def main():
    from ui.gdi_surface import (make_dib_header, blit_to_memory_dc,
                                blit_to_hdc, GdiSurface, available)

    # ① 头部
    raw = make_dib_header(1920, 1080, 32)
    size, w, h, planes, bpp, comp, szimg, xp, yp, cu, ci = struct.unpack(
        "<IiiHHIIiiII", raw)
    chk(size == 40, f"biSize=40（{size}）")
    chk((w, h) == (1920, -1080), f"biWidth/biHeight=(1920,-1080)（{w},{h}）")
    chk((planes, bpp, comp) == (1, 32, 0), f"planes/bpp/comp=(1,32,0)（{planes},{bpp},{comp}）")
    chk(szimg == 1920 * 1080 * 4, f"biSizeImage={1920*1080*4}（{szimg}）")

    # ② 24bpp 对齐
    h24 = make_dib_header(113, 71, 24)
    _, w24, h24v, _, bpp24, _, sz24, *_ = struct.unpack("<IiiHHIIiiII", h24)
    stride24 = ((113 * 3 + 3) // 4) * 4
    chk((w24, h24v) == (113, -71), "24bpp 头尺寸正确")
    chk(sz24 == stride24 * 71, f"24bpp stride={stride24}（biSizeImage={sz24}）")
    chk(stride24 % 4 == 0, "24bpp 行字节数是 4 的倍数")

    if not available():
        print("  [--] 非 Windows，跳过真实 GDI 刷图验证")
    else:
        # ③ 方向与颜色
        src = np.zeros((40, 60, 4), np.uint8)
        src[:20] = (0, 0, 255, 255)      # 上半红（BGRA）
        src[20:] = (255, 0, 0, 255)      # 下半蓝
        out = blit_to_memory_dc(src, 60, 40)
        chk(out is not None, "内存 DC 刷图成功")
        if out is not None:
            top = out[2, 30][:3]
            bot = out[38, 30][:3]
            chk(tuple(int(v) for v in top) == (0, 0, 255),
                f"顶行仍是红色（没倒立）（{tuple(int(v) for v in top)}）")
            chk(tuple(int(v) for v in bot) == (255, 0, 0),
                f"底行仍是蓝色（{tuple(int(v) for v in bot)}）")

        # ④ 奇数尺寸不花屏（stride 对齐）
        ww, hh = 113, 71
        img = np.random.randint(0, 256, (hh, ww, 4), np.uint8)
        out2 = blit_to_memory_dc(img, ww, hh)
        chk(out2 is not None, "奇数尺寸刷图成功")
        if out2 is not None:
            same = np.array_equal(out2[..., :3], img[..., :3])
            chk(same, "113x71 每个像素都还原一致（无斜纹/错位）")

        # ④b 目标矩形偏移放置（letterbox 用）: 刷到 (10,6) 位置
        canvas = np.zeros((30, 40, 4), np.uint8)
        tile = np.full((10, 12, 4), (0, 200, 0, 255), np.uint8)
        from ui.gdi_surface import blit_to_memory_dc as _m
        # 直接验证 blit_to_hdc 的 x/y 语义：把 tile 刷到 (10,6)
        import ctypes
        from ui.gdi_surface import _libs, DIB_RGB_COLORS, _BITMAPINFO, _BITMAPINFOHEADER
        u, g2 = _libs()
        hdc = g2.CreateCompatibleDC(None)
        g2.CreateDIBSection.restype = ctypes.c_void_p
        g2.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        g2.SelectObject.restype = ctypes.c_void_p
        g2.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g2.DeleteObject.argtypes = [ctypes.c_void_p]
        g2.GetDIBits.restype = ctypes.c_int
        g2.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                 ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p,
                                 ctypes.c_uint32]
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = 40
        bmi.bmiHeader.biHeight = -30
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        hb = g2.CreateDIBSection(ctypes.c_void_p(hdc), ctypes.byref(bmi), DIB_RGB_COLORS,
                                 ctypes.byref(bits), None, 0)
        old = g2.SelectObject(ctypes.c_void_p(hdc), ctypes.c_void_p(hb))
        from ui.gdi_surface import blit_to_hdc
        okb = blit_to_hdc(hdc, tile, 10, 6, 12, 10)
        outb = np.zeros((30, 40, 4), np.uint8)
        g2.GetDIBits(ctypes.c_void_p(hdc), ctypes.c_void_p(hb), 0, 30, outb.ctypes.data,
                     ctypes.byref(bmi), DIB_RGB_COLORS)
        g2.SelectObject(ctypes.c_void_p(hdc), ctypes.c_void_p(old))
        g2.DeleteObject(ctypes.c_void_p(hb))
        g2.DeleteDC(ctypes.c_void_p(hdc))
        chk(okb and tuple(int(v) for v in outb[6, 10][:3]) == (0, 200, 0),
            f"目标矩形偏移生效（(10,6) 处为绿色: {tuple(int(v) for v in outb[6, 10][:3])}）")

        # ⑤ 坏输入
        chk(blit_to_memory_dc("not an array", 10, 10) is None, "坏输入不崩溃")

        # ⑥ 无效 HWND 降级
        g = GdiSurface(0, log=lambda m: None)
        chk(g.ok is False and g.blit(np.zeros((4, 4, 4), np.uint8), 4, 4) is False,
            "无效 HWND -> 不可用且 blit 返回 False（触发降级）")

    # ⑦ preview 接入检查
    s = open(os.path.join(ROOT, "ui/preview.py"), encoding="utf-8").read()
    chk("GdiSurface" in s, "preview.py 引用了 GdiSurface")
    chk("_pv_gdi_blit" in s or "gdi.blit" in s, "preview.py 有 GDI 刷图调用")
    chk("PhotoImage" in s, "preview.py 保留 Tk PhotoImage 回退路径")
    chk("_pv_gdi_ok" in s, "preview.py 有 GDI 可用性判定（失败自动回退）")

    print()
    if FAIL:
        print(f"GDI 预览验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("GDI 预览验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())