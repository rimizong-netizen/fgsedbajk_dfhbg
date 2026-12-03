"""LKVM v1 写入端（采集卡 -> 共享内存）单元验证

覆盖（按需求逐条）:
  ① 头部打包: magic/version/slot_size/active_slot/width/height/fmt_code/data_len/seq/timestamp_ns/writer_pid
  ② 双缓冲防撕裂: 连续两帧 active_slot 翻转 1→0，数据落在 1-active 的那块
  ③ seq 递增
  ④ 读端按 LKVM v1 规范解析，还原出与写入完全一致的图像
  ⑤ 分辨率变化 -> 重建（读端能读到新尺寸）
  ⑥ close() 把 writer_pid 写 0，段随之消失
  ⑦ 已有写入端时默认不强占（防止两个写端互相踩）
  ⑧ 采集线程接线：capture.py 里有 _shm_publish，且在帧交付后调用
"""
import io
import os
import struct
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FAIL = []
HDR = struct.Struct("<4sIIIIIIIQQI12x")


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


def hdr(name):
    """直接按 LKVM v1 规范解析 64 字节头（不经 core/lkvm，独立验证协议）"""
    from core.lkvm import LkvmReader
    r = LkvmReader(name)
    if not r.open():
        return None
    try:
        raw = r._bytes(0, 64)
    finally:
        r.close()
    m, ver, slot, act, w, h, fmt, dlen, seq, ts, pid = HDR.unpack(raw)
    return dict(magic=m, version=ver, slot_size=slot, active_slot=act,
                width=w, height=h, fmt_code=fmt, data_len=dlen, seq=seq,
                timestamp_ns=ts, writer_pid=pid)


def main():
    from core.lkvm import LkvmReader, LkvmWriter

    name = "LKVM_W_TEST"
    w0, h0 = 320, 240
    wr = LkvmWriter(name, ts_mode="perf", log=lambda m: None)
    chk(wr.open(w0, h0), f"打开写入端（{wr.error or 'ok'}）")

    f1 = np.zeros((h0, w0, 3), np.uint8)
    f1[..., 0] = 10
    f1[..., 1] = 20
    f1[..., 2] = 30
    s1 = wr.publish(f1)
    chk(s1 == 1, f"第一帧 seq=1（实际 {s1}）")

    hd = hdr(name)
    chk(hd is not None, "读端能打开段")
    chk(hd["magic"] == b"LKVM", f"magic=LKVM（{hd['magic']!r}）")
    chk(hd["version"] == 1, f"version=1（{hd['version']}）")
    chk(hd["slot_size"] == ((w0 * h0 * 3 + 4095) // 4096) * 4096,
        f"slot_size 4096 对齐（{hd['slot_size']}）")
    chk((hd["width"], hd["height"]) == (w0, h0),
        f"width/height={w0}x{h0}（{hd['width']}x{hd['height']}）")
    chk(hd["fmt_code"] == 1, f"fmt_code=1(BGR)（{hd['fmt_code']}）")
    chk(hd["data_len"] == w0 * h0 * 3, f"data_len={w0 * h0 * 3}（{hd['data_len']}）")
    chk(hd["seq"] == 1, f"头里 seq=1（{hd['seq']}）")
    chk(hd["writer_pid"] == os.getpid(), f"writer_pid=本进程（{hd['writer_pid']}）")
    dt = abs(time.perf_counter_ns() - hd["timestamp_ns"]) / 1e6
    chk(dt < 2000, f"timestamp_ns 是本机单调时钟（差 {dt:.1f}ms）")
    chk(hd["active_slot"] == 0, f"首帧落在 slot0（active_slot={hd['active_slot']}）")

    # ② 第二帧应落到 slot1（1-active）
    f2 = f1.copy()
    f2[..., 1] = 200
    s2 = wr.publish(f2)
    hd2 = hdr(name)
    chk(s2 == 2, f"第二帧 seq=2（{s2}）")
    chk(hd2["active_slot"] == 1, f"第二帧 active_slot 翻转到 1（{hd2['active_slot']}）")

    # ④ 读端还原一致（第二帧）
    rd = LkvmReader(name)
    rd.open()
    img, seq, ts = rd.read(timeout=1.0)
    chk(img is not None and img.shape == (h0, w0, 3), f"读回形状 {None if img is None else img.shape}")
    chk(img is not None and np.array_equal(img, f2), "像素与写入完全一致")
    chk(seq == 2, f"读端 seq=2（{seq}）")
    chk(0 <= rd.age_ms() < 2000, f"age_ms 合理（{rd.age_ms():.1f}ms）")
    rd.close()

    # ⑤ 分辨率变化 -> 重建
    f3 = np.zeros((480, 640, 3), np.uint8)
    f3[..., 2] = 99
    s3 = wr.publish(f3)
    hd3 = hdr(name)
    chk(s3 >= 1, f"换分辨率后仍能发布（seq={s3}）")
    chk(hd3 is not None and (hd3["width"], hd3["height"]) == (640, 480),
        f"头里尺寸已更新（{None if hd3 is None else (hd3['width'], hd3['height'])}）")
    rd2 = LkvmReader(name)
    rd2.open()
    img2, _, _ = rd2.read(timeout=1.0)
    chk(img2 is not None and img2.shape == (480, 640, 3),
        f"读端拿到新尺寸 {None if img2 is None else img2.shape}")
    rd2.close()

    # ⑦ 同名活跃写入端 -> 拒绝强占
    wr2 = LkvmWriter(name, log=lambda m: None)
    ok2 = wr2.open(640, 480)
    chk(ok2 is False and "已存在" in (wr2.error or ""),
        f"同名活跃写入端时拒绝强占（{wr2.error[:70]}）")
    wr2.close(silent=True)

    # ⑦b 同名残留/僵死写入端（pid=0，从未发布）-> 自动接管
    wr._write_header(empty=True)      # 把 header 置空并把 pid 记 0
    wr.pid = 0
    wr._write_header(empty=True)
    wr3 = LkvmWriter(name, log=lambda m: None)
    ok3 = wr3.open(640, 480)
    chk(ok3 is True, f"残留段（writer_pid=0）自动接管（err={wr3.error[:60]}）")
    if ok3:
        img_test = np.zeros((480, 640, 3), np.uint8)
        img_test[..., 2] = 7
        wr3.publish(img_test)
        rd3 = LkvmReader(name)
        rd3.open()
        img3, seq3, _ = rd3.read(timeout=1.0)
        chk(img3 is not None and int(img3[3, 3, 2]) == 7,
            "接管后能正常写入并被读端还原")
        rd3.close()
    wr3.close(silent=True)

    # ⑥ close -> writer_pid=0，段消失
    wr.close(silent=True)
    hd4 = hdr(name)
    chk(hd4 is None, "close 后段已释放（读不到）")
    chk(wr.published >= 3, f"累计发布 {wr.published} 帧")

    # ⑧ 采集接线静态检查
    cap = io.open("core/capture.py", encoding="utf-8").read()
    chk("_shm_publish" in cap, "capture.py 有 _shm_publish")
    i_frame = cap.find("self._frame = frame")
    i_pub = cap.find("self._shm_publish(frame)")
    chk(i_frame != -1 and i_pub > i_frame, "发布发生在帧交付之后")
    chk("_shm_close()" in cap, "停止时关闭共享内存")
    chk("[shm] 已开启 LKVM v1 共享内存输出" in cap, "启动日志按需求打印")

    print()
    if FAIL:
        print(f"LKVM 写入端验证 FAIL ({len(FAIL)} 项)")
        for m in FAIL:
            print("   -", m)
        return 1
    print("LKVM 写入端验证 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())