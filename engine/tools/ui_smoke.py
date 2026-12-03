"""UI 结构冒烟: 建窗 -> 遍历全部页签(触发布局错误) -> 配置解析校验 -> 销毁

不碰采集卡/kmbox。用法: python tools/ui_smoke.py
"""
# 自动化/自检一律演练: 绝不发键, 绝不抢采集卡 (见 core/injector.py / core/capture.py)
import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
import os
import queue
import sys
import threading
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from ui.app import KingsmanUI  # noqa: E402

import _guard  # noqa: E402

if not _guard.install():          # 失败也不许污染用户数据 (见 tools/_guard.py)
    raise SystemExit("[guard] 用户数据快照失败 -> 拒绝运行测试 "
                     "(避免改动真实 config/routes/模板)")


def _grab_tab(app, i, path) -> bool:
    """PrintWindow 抓取自己窗口 (不依赖屏幕焦点/遮挡)"""
    import ctypes
    from ctypes import wintypes

    import cv2
    import numpy as np

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    hwnd = u.GetAncestor(app.root.winfo_id(), 2)  # GA_ROOT
    if not hwnd:
        hwnd = app.root.winfo_id()
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        return False
    hdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp)
    if not u.PrintWindow(hwnd, mdc, 2):  # PW_RENDERFULLCONTENT
        return False
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight = w, -h  # top-down
    bi.biPlanes, bi.biBitCount, bi.biCompression = 1, 32, 0
    buf = (ctypes.c_ubyte * (w * h * 4))()
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
    ok = cv2.imwrite(path, arr[:, :, :3])
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(hwnd, hdc)
    return bool(ok)


def main() -> None:
    import tempfile

    app = KingsmanUI(queue.Queue())
    orig_route_file = str(app.cfg.get("route", {}).get("file", ""))  # 冒烟结束须还原, 不得改用户选择
    # 取消所有定时回调 (自动预览 _pv_open/_pv_tick/状态轮询): 否则实时帧会覆盖
    # 本冒烟注入的 _pv_name, 造成竞态误判 (与业务无关, 仅测试确定性)
    try:
        for _aid in app.root.tk.call("after", "info"):
            app.root.after_cancel(_aid)
    except Exception:  # noqa: BLE001
        pass
    app._count_templates()
    tabs = app.nb.tabs()
    for i, t in enumerate(tabs):
        app.nb.select(t)
        app.root.update()
        fr = app.nb.nametowidget(t)
        print(f"tab[{i}] {app.nb.tab(t, 'text')!r} children={len(fr.winfo_children())}")
        p = os.path.join(tempfile.gettempdir(), f"kingsman_tab{i}.png")
        print("  grab:", _grab_tab(app, i, p))

    # 遍历页签会注册新的 after(路由库自举 _rt_lib_boot 等) —— 300ms 后会在测试
    # 中途突然触发, 把编辑器地图/ route.file 换回配置里的值 -> 和后面的断言抢时序
    # (时好时坏的假失败)。这里再取消一次, 让测试确定性。
    try:
        for _aid in app.root.tk.call("after", "info"):
            app.root.after_cancel(_aid)
    except Exception:  # noqa: BLE001
        pass

    # 控件网格叠放检查: 两个控件落在同一 (父, row, col) 会被 Tk 叠着画 -> 后画的把
    # 前面的盖住。踩过一次: "运行时开关"第 3 行的 3 个勾选框(自动拾取/无怪赶路/
    # 站桩打怪) 被同行的提示文字盖掉, 用户找不到自动拾取开关。
    _cells = {}

    def _grid_walk(w):
        # 页面栈的子控件共享 (0,0) 是设计 (只有一个是可见的), 不记入叠放统计,
        # 但**要继续往里走** —— 否则整棵页面树都不检查了 (曾经把检查漏成 0 个控件)
        _stack = getattr(w, "_is_page_stack", False)
        for ch in w.winfo_children():
            gi = ch.grid_info()
            if gi and not _stack:
                r = int(gi.get("row", 0))
                c0 = int(gi.get("column", 0))
                cs = int(gi.get("columnspan", 1) or 1)
                rs = int(gi.get("rowspan", 1) or 1)
                for rr in range(r, r + rs):
                    for cc in range(c0, c0 + cs):
                        _cells.setdefault((str(w), rr, cc), []).append(
                            str(ch).split(".")[-1])
            _grid_walk(ch)

    _grid_walk(app.root)
    _bad = {k: v for k, v in _cells.items() if len(v) > 1}
    assert not _bad, f"控件网格叠放(同格, 会互相盖住): {_bad}"
    print("grid 无叠放 ok:", sum(len(v) for v in _cells.values()), "个控件")

    # 悬停注释 (Tip): 战斗页 65 个 + 感知页 47 个 = 112; 断言取 >=100,
    # 任何一页被改漏 12 个以上都会挂
    from ui.common import Tip as _Tip
    # 2026-11-04 精简: 5 个导航点不到的旧页(运行/战斗/感知/怪物识别/旧设置)已删,
    # 那些页上的 100+ 悬停注释随之消失; 现在只剩预览按钮的注释, 门槛降到 2
    assert _Tip.count >= 2, f"悬停注释丢了: 只挂了 {_Tip.count} 个 (应 >=2)"
    print(f"战斗页+感知页 悬停注释 ok: {_Tip.count} 个")

    # Tip 行为: 绑定必须挂上; _arm(等价鼠标移入) -> 等 delay 弹窗; _off -> 收起
    # (不直接用 event_generate: Tk 对合成 <Enter>/<Leave> 跨越事件在本环境不可靠,
    #  真实鼠标已用 SetCursorPos 单独验证过 —— 见提交说明)
    _lb = tk.Label(app.root, text="tip-selftest")
    _lb.pack(side="bottom")
    app.root.update()
    _t1 = _Tip(_lb, "自检注释", delay=30)
    assert "_arm" in str(_lb.bind("<Enter>")), "Tip 的 <Enter> 绑定没挂上"
    _t1._arm()
    _deadline = time.time() + 1.0
    while _Tip._win is None and time.time() < _deadline:
        app.root.update()
    assert _Tip._win is not None, f"Tip 未弹出 (_after={_Tip._after})"
    _t1._off()
    _deadline = time.time() + 1.0
    while _Tip._win is not None and time.time() < _deadline:
        app.root.update()
    assert _Tip._win is None, "Tip 离开后未收起(残留悬窗)"
    _lb.destroy()
    print("Tip 悬停/收起 ok")

    # 自动拾取: 间隔可在「战斗」页自设 -> 解析 round-trip (单值=固定 / 双值=随机区间)
    assert hasattr(app, "v_pk_every") and hasattr(app, "v_pk_mode"), "缺自动拾取参数控件"
    _pk_old = app.v_pk_every.get()
    app.v_pk_every.set("0.4")
    assert app._p_pickup()["tap_every_s"] == [0.4, 0.4], app._p_pickup()
    app.v_pk_every.set("0.5, 0.2")               # 顺序颠倒 -> 自动排正
    assert app._p_pickup()["tap_every_s"] == [0.2, 0.5], app._p_pickup()
    app.v_pk_mode.set("hold")
    assert app._p_pickup()["mode"] == "hold"
    app.v_pk_mode.set("tap")
    app.v_pk_every.set(_pk_old)
    app.v_pk_every.set("0")                      # 非法(<=0) 必须被拒
    try:
        app._p_pickup()
        raise SystemExit("FAIL: 拾取间隔 0 未被拒绝")
    except ValueError:
        pass
    app.v_pk_every.set(_pk_old)
    from ui.common import SAVE_KEYS as _SK
    assert "pickup" in _SK and "reconnect" in _SK, f"保存键未登记: {sorted(_SK)}"
    print("pickup interval config ok:", app._p_pickup(), "| 间隔可自设 + 落盘已登记")

    # 掉线重连就绪自检: 不能再因"没填账号密码"报警 (账号密码交给游戏内「自动登录」)
    _pf = app._reconnect_preflight({"reconnect": {"auto_login": True, "server_idx": 4,
                                                  "channel_idx": 15, "char_idx": 1}})
    assert _pf is not None and _pf[0] == "head", _pf
    assert "没填" not in _pf[1] and "用户名" not in _pf[1], f"仍在报账号密码: {_pf[1]}"
    assert app._reconnect_preflight({"reconnect": {"auto_login": False}}) is None, "没开不该提示"
    _pf2 = app._reconnect_preflight({"reconnect": {"auto_login": True}})
    assert _pf2 and _pf2[0] == "err" and "填 0" in _pf2[1], _pf2
    print("reconnect preflight ok:", _pf[1].strip()[:64])

    cfg = app._collect()
    print("collect ok:", sorted(cfg))
    assert "player" in cfg, "collect 缺 player 段"
    assert "route" in cfg, "collect 缺 route 段"
    app._refresh_summary()
    print("summary:", app.v_summary.get().replace("\n", " | ")[:110])

    # M6b: 职业联动 -> 自动填充射程/高度带; 不联动还原
    oe, ob = app.v_engage.get(), app.v_band.get()
    app.v_job.set("法师")
    app._job_selected()
    assert app.v_engage.get() == "240" and app.v_band.get() == "130", \
        f"职业预设未填充: {app.v_engage.get()}/{app.v_band.get()}"
    print("job preset ok: 法师 ->", app.v_engage.get(), app.v_band.get())
    app.v_engage.set(oe)
    app.v_band.set(ob)
    app.v_job.set("不联动")
    pl = app._p_player()
    assert pl["job"] == "" and isinstance(pl["offset_x"], float), pl
    assert isinstance(pl["offset_y"], float), pl
    assert "offset_x" in _SK["player"], _SK["player"]
    print("player parse ok:", pl)

    app.v_hp.set("1.5")
    try:
        app._collect()
        raise SystemExit("FAIL: HP=1.5 未被拒绝")
    except ValueError as e:
        print("reject ok:", e)
    app.v_hp.set("0.55")
    app._refresh_summary()

    # 预览渲染路径 (离线合成帧, 不开采集)
    import cv2
    import numpy as np
    frame = np.zeros((795, 1366, 3), dtype=np.uint8)
    app.preview_dec = None  # 无决策 -> 仅 ROI/HUD 路径
    app.preview_nt = None
    # 预览渲染/检测已按页面可见限流, 测试前先切到预览页
    app.shell.select(2)
    app.root.update()
    app._pv_render(frame, live=False)
    print("render (roi/hud) ok, photo=", bool(app._photo))

    # 独立预览必须把完整采集帧交给检测器。旧实现只提交中心 920x560，
    # 画面四周的怪不会进入匹配；这里走真实后台线程防回归。
    class _PreviewDecision:
        box = None

        @staticmethod
        def update(_img):
            return {}

    class _FrameRecordingDetector:
        def __init__(self):
            self.shapes = []

        def detect(self, img):
            self.shapes.append(tuple(img.shape))
            return []

        @staticmethod
        def close():
            return None

    _full_frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    _recorder = _FrameRecordingDetector()
    _old_mob_overlay = app.v_ov_mob.get()
    _old_preview_dec, _old_preview_det = app.preview_dec, app.preview_det
    _old_map_gate = app.map_gate
    _old_pv_n = app._pv_n
    _old_pv_name = app._pv_name
    _old_pv_bulb = getattr(app, "_pv_bulb", None)
    _old_pv_st = app._pv_st
    app.map_gate = None
    app.preview_dec = _PreviewDecision()
    app.preview_det = _recorder
    app._pvd_lock = threading.Lock()
    app._pvd_job = None
    app._pvd_mobs = []
    app._pvd_stop = threading.Event()
    _det_thread = threading.Thread(target=app._pvd_worker, daemon=True,
                                   name="smoke-pv-det")
    _det_thread.start()
    try:
        app.v_ov_mob.set(True)
        app._pv_det_t = 0.0        # 预览检测默认 4Hz 限流, 测试里强制立刻跑一次
        app._pv_dec_t = 0.0
        app._pv_render(_full_frame, live=False)
        _deadline = time.time() + 2.0
        while not _recorder.shapes and time.time() < _deadline:
            time.sleep(0.01)
        assert _recorder.shapes == [(1080, 1920, 3)], \
            f"独立预览检测帧被裁剪: {_recorder.shapes}"
    finally:
        app._pvd_stop.set()
        _det_thread.join(timeout=1.0)
        app.v_ov_mob.set(_old_mob_overlay)
        app.map_gate = _old_map_gate
        app.preview_dec = _old_preview_dec
        app.preview_det = _old_preview_det
        app._pv_n = _old_pv_n
        app._pv_name = _old_pv_name
        app._pv_bulb = _old_pv_bulb
        app._pv_st = _old_pv_st
    print("render (preview detector full frame) ok:", _recorder.shapes[0])

    # M6b 名牌叠加路径: 校准帧 + 植入名字块 -> locate 命中 + py 线 + 坐标映射
    from farm.decision import Decision
    from vision.anchor import WindowAnchor
    from vision.extractor import Extractor
    from vision.name import NameTagDetector
    calib = cv2.imread(os.path.join("frames", "calib_0.png"))
    assert calib is not None, "frames/calib_0.png 缺失"
    rng = np.random.default_rng(5)
    T = rng.integers(160, 255, (18, 104), dtype=np.uint8)
    nt = os.path.join(tempfile.gettempdir(), "smoke_name.png")
    cv2.imwrite(nt, np.dstack([T] * 3))
    pl2 = calib.copy()
    pl2[300:318, 600:704] = np.dstack([T] * 3)
    app.preview_dec = Decision(WindowAnchor(), Extractor(), cfg)
    app.preview_nt = NameTagDetector(nt, conf=0.75)
    app._pv_render(pl2, live=False)
    assert app._pv_name is not None and app._pv_name["conf"] > 0.9, \
        f"名牌叠加未命中: {app._pv_name}"
    assert app._pv_geom is not None, "框选坐标映射未生成"
    assert app._pv_geom[3] is pl2, "映射应指向渲染帧"
    print("render (name overlay) ok:", app._pv_name, "geom=", app._pv_geom[:3])

    # ROI 窗口基准锁 (2026-10-08 基准核验: r*frame宽 错位 bug 已修 — 锚点(102,54)
    # + 矩形*窗口尺寸; 帧基准会落到桌面/任务栏, 此断言防回归)
    if getattr(app, "rt_map", None) is not None:
        app.rt_map.minimap_rect = None   # 用 rois.yaml 值 (本图框选会覆盖, 见 _rt_crop_done)
    rect = app._roi_rect_px("minimap", live=False)
    # 期望值按 rois.yaml **现算** (用户可能在感知页「框选标定」重标过 -> 不能写死)
    import yaml as _yaml
    _rr = _yaml.safe_load(open("config/rois.yaml", encoding="utf-8"))["rois"]["minimap"]
    _exp = (int(_rr["x"] * 1920), int(_rr["y"] * 1080),
            int((_rr["x"] + _rr["w"]) * 1920), int((_rr["y"] + _rr["h"]) * 1080))
    assert rect == _exp, (rect, _exp)
    print("roi rect window-basis ok:", rect)

    # M6b 1:1 大图框选窗口: 打开 -> 断言 -> 截图 -> 关闭
    vf = np.full((1080, 1920, 3), 60, dtype=np.uint8)   # 可视化验证帧: 网格+名字块
    vf[::60, :] = (90, 90, 90)
    vf[:, ::60] = (90, 90, 90)
    vf[300:318, 600:704] = (220, 220, 220)
    app._pick_start(vf)
    assert app._pick_active and app._pick_win is not None, "大图窗口未打开"
    assert "框选角色名字" in app._pick_win.title(), app._pick_win.title()
    assert app._pick_geom == (1.0, 0, 0), app._pick_geom
    app.root.update()
    print("pick window open ok:", app._pick_win.title()[:44])

    class _Pop:                      # _grab_tab 只用 .root 取 hwnd
        root = None

    _Pop.root = app._pick_win
    print("  pick grab:", _grab_tab(_Pop(), 0,
                                    os.path.join(tempfile.gettempdir(), "kingsman_pick.png")))
    # 初始视口应含角色目标 (名字块中心 652,309 — _pv_name 命中)
    x0f, x1f = app._pick_cv.xview()
    y0f, y1f = app._pick_cv.yview()
    vx0, vx1, vy0, vy1 = x0f * 1920, x1f * 1920, y0f * 1080, y1f * 1080
    print(f"  viewport x[{vx0:.0f},{vx1:.0f}] y[{vy0:.0f},{vy1:.0f}] target=(652,309)")
    assert vx0 <= 652 <= vx1 and vy0 <= 309 <= vy1, "初始视口未对准角色"
    app._pick_end(None)
    assert not app._pick_active and app._pick_win is None, "大图窗口未关闭"
    print("pick window close ok")

    # ---- M8a 路线编辑器 (麦嘟嘟式平台图): 页签/工具/吸附/删除/撤销/寻路/存取 ----
    # 「自动化」「诊断」并入「运行」-> 7; V073 新增「地图诊断」-> 8
    # V109: 新增「控制中心」卡片页 -> 9 页 (旧 8 页 + 控制中心)
    assert len(app.nb.tabs()) == 10, f"页面应为10个: {len(app.nb.tabs())}"
    assert len(app.shell.nav_items) == 10, f"导航应为10项(含游戏画面预览): {len(app.shell.nav_items)}"
    _mv_tab = next((t for t in app.nb.tabs()
                    if "地图诊断" in app.nb.tab(t, "text")), None)
    assert _mv_tab, "缺地图诊断页签"
    assert hasattr(app, "mv_cv") and hasattr(app, "mv_txt"), "地图诊断页控件缺失"
    app.nb.select(_mv_tab)
    app._mv_reload()                     # 强制画一次 (离线也要能出图)
    assert app.mv_photo is not None, "地图诊断页没画出小地图/路线"
    print("mapview ok: photo=%s info=%d 行" % (
        app.mv_photo is not None, len(app.mv_txt.get("1.0", "end").strip().splitlines())))

    # ---- 怪物识别页: 搜索按钮(输入不检索) + 选中怪预览 + 手动加特征图 ----
    _psrc = open(os.path.join(ROOT, "ui", "pages.py"), encoding="utf-8").read()
    assert '"<KeyRelease>", lambda _e: self._mob2_search()' not in _psrc, \
        "输入过程中仍然在检索 (会卡)"
    # 2026-11-04 精简: 旧「怪物识别」页已删, 搜索/加特征按钮随页消失;
    # 新「怪物模板」页只保留 试认/重建清单/打开目录 三个动作 -> 改断言这三个
    _msrc = open(os.path.join(ROOT, "ui", "pages_mob.py"), encoding="utf-8").read()
    assert "试认当前画面" in _msrc and "按攻略库重建清单" in _msrc, _msrc[:200]
    assert hasattr(app, "mob2_pv_frame"), "缺预览区"
    app._mob2_refresh()
    _lib = app._mob2_lib()
    _mid = None
    if _lib:
        for _d in sorted(os.listdir(_lib)):
            if os.path.isdir(os.path.join(_lib, _d)) and not _d.startswith("_"):
                _mid = _d.split("_", 1)[0]
                break
    # 勾选状态文件读写 (不碰真实库: 用临时目录)
    import tempfile as _tf
    _td = _tf.mkdtemp(prefix="offsmoke_")
    app._mob2_write_off(_td, {"a.png", "b.bmp"})
    assert app._mob2_read_off(_td) == {"a.png", "b.bmp"}, app._mob2_read_off(_td)
    app._mob2_write_off(_td, set())
    assert app._mob2_read_off(_td) == set()
    print("mob page ok: 勾选 _off.json 读写")

    # ---- 地图别名: 填了就优先用作本图 (留空才用路线名) ----
    _old_alias = app.v_map.get()
    app.v_map.set("别名测试图")
    assert app._mob_map_name() == "别名测试图", app._mob_map_name()
    assert app._collect()["mob"]["map"] == "别名测试图"
    app.v_map.set("")
    assert app._mob_map_name() == (app._cur_map() or ""), app._mob_map_name()
    app.v_map.set(_old_alias)
    print("map alias ok: 别名优先, 留空回退路线名")
    # 选路线 -> 地图别名自动跟随 (不再手填)
    _old_rt = app.v_rt_name.get()
    app.v_rt_name.set("地铁一号线2区")
    assert app.v_map.get() == "地铁一号线2区", app.v_map.get()
    assert app._collect()["mob"]["map"] == "地铁一号线2区"
    app.v_rt_name.set(_old_rt)
    print("map alias ok: 自动跟随所选路线")

    # ---- 重载必须用**新填的配置**: 阈值改了立刻生效 (以前用 self.cfg 旧值) ----
    _c2 = {"mob": dict(app.cfg.get("mob") or {})}
    _c2["mob"].update({"enabled": True, "detect_conf": 0.77,
                        "scan_hz": 12, "engage_range": 200,
                        "engage_band_y": 130, "color_dist": 0.0,
                        "flip": True, "lib_dir": "", "map": None})
    _det2 = app._build_detector(_c2)
    if _det2 is not None:
        assert abs(_det2.threshold - 0.77) < 1e-6, \
            f"检测器阈值没跟随新配置: {_det2.threshold}"
        print("mob reload ok: 阈值跟随新配置 %.2f" % _det2.threshold)
    if _mid:
        app._mob2_select(_mid)
        assert app._mob2_thumbs, "选中怪没有预览出图"
        print("mob page ok: 搜索按钮 / 预览 %s 张 / 加特征图" % len(app._mob2_thumbs))
        # 勾选不得重建整页 (以前每次都 _mob2_refresh -> 点一下卡一次)
        _f0 = app._mob2_dir_files(_mid)[1][0]
        _off0 = set(app._mob2_read_off(os.path.dirname(_f0)))
        _orig = app._mob2_refresh
        app._mob2_refresh = lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("勾选时重建了整页 (会卡)"))
        try:
            app._mob2_toggle(_f0, False)
            app._mob2_toggle(_f0, True)
        finally:
            app._mob2_refresh = _orig
            app._mob2_write_off(os.path.dirname(_f0), _off0)
        print("mob page ok: 勾选不重建整页")
    else:
        print("mob page ok: 搜索按钮 / 空库跳过预览")
    # 2026-11-04 精简: 旧「运行」页已删 -> 自检/开关搬到控制中心
    _ctr = next((t for t in app.nb.tabs() if "控制中心" in app.nb.tab(t, "text")), None)
    assert _ctr, "缺控制中心页签"
    assert hasattr(app, "btn_center_start"), "控制中心应含开始/停止按钮"
    # 运行时开关现在是控制中心的 CheckSquare + feat_vars (旧页的 feat_cb 已随页删除)
    assert hasattr(app, "feat_vars") and app.feat_vars, "应含运行时开关变量"
    assert len(app.feat_vars) >= 5, len(app.feat_vars)

    # ---- 滚轮: 所有"可下拉"的页/列表都登记了 canvas, 全局处理器能滚 ----
    # 2026-11-04 精简: 5 个旧滚动页已删, 现在只剩路线编辑器/模板库的画布
    assert len(getattr(app, "_scrollables", [])) >= 1, \
        f"可滚区域登记不足: {len(getattr(app, '_scrollables', []))}"

    class _WEv:
        delta, state = -120, 0
        widget = None

    _ev = _WEv()
    _ev.widget = app._scrollables[0]
    assert app._on_wheel(_ev) == "break", "滚轮应滚动页面 canvas 并返回 break"
    _ev.widget = app.log
    assert app._on_wheel(_ev) is None, "原生可滚控件(Text)应放过, 交给它自己滚"
    print("wheel scroll ok:", len(app._scrollables), "个可滚区域")
    rt_tab = next((t for t in app.nb.tabs() if "路线" in app.nb.tab(t, "text")), None)
    assert rt_tab, "缺路线页签"
    app.nb.select(rt_tab)
    app.root.update()
    fr_rt = app.nb.nametowidget(rt_tab)

    # M8b 预清: 上轮中断残留的冒烟文件会让「新建/导入」弹覆盖确认 (模态卡死)
    for fn in (os.listdir("routes") if os.path.isdir("routes") else []):
        if fn.startswith("smoke_") and fn.endswith((".json", ".png")):
            os.remove(os.path.join("routes", fn))
            print("  clean leftover:", fn)
    # 排空 after(300) 地图库自举 -> 强制复位编辑器 (残留/真实 route.file 载入会
    # 污染下面 M8a "全新编辑器" 假设)
    app.root.update()
    app.rt_map = None
    app._rt_saved = None
    app._rt_cur = ""
    app._rt_undo.clear()
    app._rt_sel = app._rt_pend = app._rt_path = None
    app._rt_startp = app._rt_goalp = None
    app.rt_base = None
    app.v_rt_name.set("untitled")
    app.v_rt_base.set("未设置 (可无底图直接画)")
    print("route editor reset ok")

    class _Ev:                      # 简易事件对象 (canvas 坐标)
        def __init__(self, x, y):
            self.x, self.y = x, y

    # 合成底图 -> 缩放适配 (底图像素坐标系)
    app.rt_base = np.full((80, 160, 3), 35, dtype=np.uint8)
    app._rt_set_base(app.rt_base, "synthetic")
    assert "160x80" in app.v_rt_base.get(), app.v_rt_base.get()
    s = app.rt_scale
    assert s > 1, f"适应缩放异常: {s}"

    def _cv(x, y):
        return _Ev(x * s, y * s)

    # 非法平台 (太短) 被拒绝且不写入/不污染撤销栈
    app.v_rt_tool.set("平台")
    app._rt_press(_cv(40, 70))
    app._rt_release(_cv(42, 70))
    assert "太短" in app.v_rt_stat.get(), app.v_rt_stat.get()
    assert not app.rt_map.platforms, "非法平台不应写入"

    # 画两条平台 (真实 press/release 事件路径)
    app._rt_press(_cv(20, 60)); app._rt_release(_cv(150, 60))
    app._rt_press(_cv(30, 30)); app._rt_release(_cv(150, 30))
    got = [(p.x0, p.x1, p.y) for p in app.rt_map.platforms]
    assert got == [(20, 150, 60), (30, 150, 30)], got
    cnt = app.v_rt_counts.get().replace(" ", "")
    assert cnt.startswith("平台2"), cnt
    print("route platforms ok:", got, app.v_rt_counts.get())

    # 绳梯: 两点吸附建边 -> 小元素优先命中 -> 删除 -> 两次撤销
    app.v_rt_tool.set("绳梯")
    app._rt_press(_cv(60, 30)); app._rt_press(_cv(60, 60))
    assert len(app.rt_map.ladders) == 1, "绳梯未创建"
    assert "绳梯1" in app.v_rt_counts.get().replace(" ", "")
    app.v_rt_tool.set("选择")
    app._rt_press(_cv(60, 45))
    assert app._rt_sel == ("ladder", 0), f"命中优先级错: {app._rt_sel}"
    app._rt_del_sel()
    assert not app.rt_map.ladders, "删除失败"
    app._rt_undo_fn()
    assert len(app.rt_map.ladders) == 1, "撤销未恢复绳梯"
    app._rt_undo_fn()
    assert not app.rt_map.ladders, "再撤销应回到架绳梯前"
    app.v_rt_tool.set("绳梯")
    app._rt_press(_cv(60, 30)); app._rt_press(_cv(60, 60))
    assert len(app.rt_map.ladders) == 1
    print("route ladder delete/undo ok")

    # 寻路测试: p0 -> p1 经绳梯 (绳梯**只上不下**: 下行需画下跳), 高亮命中唯一绳梯
    app.v_rt_tool.set("选择")
    app._rt_press(_cv(110, 60)); app._rt_set_start()      # 下层平台
    app._rt_press(_cv(110, 30)); app._rt_set_goal()       # 上层平台
    assert app._rt_startp == 0 and app._rt_goalp == 1, \
        (app._rt_startp, app._rt_goalp)
    app._rt_test_route()
    assert app.v_rt_stat.get().startswith("cost="), app.v_rt_stat.get()
    assert app._rt_path and len(app._rt_path["edges"]) == 1, app._rt_path
    assert 0 in app._rt_path["platforms"] and 1 in app._rt_path["platforms"]
    print("route pathfind ok:", app.v_rt_stat.get())

    # 反向 (上层 -> 下层) 现在应报不可达 (绳梯只上不下) —— 提示要画下跳
    app._rt_press(_cv(110, 30)); app._rt_set_start()
    app._rt_press(_cv(110, 60)); app._rt_set_goal()
    app._rt_test_route()
    assert "不可达" in app.v_rt_stat.get(), app.v_rt_stat.get()
    assert "下跳" in app.v_rt_stat.get(), app.v_rt_stat.get()
    print("route down-needs-drop hint ok:", app.v_rt_stat.get())

    # 保存/载入 roundtrip (含底图 png + farm.yaml route.file 写回再还原)
    app.v_rt_name.set("smoke_rt")
    app._rt_save()
    rp = os.path.join("routes", "smoke_rt.json")
    bp = os.path.join("routes", "smoke_rt_base.png")
    assert os.path.isfile(rp), "路线 json 未生成"
    assert os.path.isfile(bp), "底图 png 未生成"
    saved_txt = app.rt_map.counts_text()
    app.rt_map.platforms.clear()
    app.rt_map.ladders.clear()
    app._rt_counts()
    app._rt_load_name("smoke_rt")
    assert app.rt_map.counts_text() == saved_txt, \
        (app.rt_map.counts_text(), saved_txt)
    print("route save/load ok:", saved_txt)

    # ---- M8b 地图库: 新建/选图(脏检查)/重命名/导入/删除 + 手动框选截取 + 整体偏移 ----
    import json as _json
    import zipfile as _zip

    from tkinter import filedialog, messagebox, simpledialog

    assert app.cb_rt_lib is not None and str(app.cb_rt_lib.cget("state")) == "readonly", \
        "地图库下拉应为 readonly"
    assert not app._rt_dirty(), "刚载入的 smoke_rt 应为干净"

    _ask = simpledialog.askstring
    _yesno_c = messagebox.askyesnocancel
    _yesno = messagebox.askyesno
    _askfiles = filedialog.askopenfilenames

    # (1) 新建地图: mock 命名 -> 空图落盘入库并选中
    simpledialog.askstring = lambda *a, **k: "smoke_m8b"
    app._rt_lib_new()
    simpledialog.askstring = _ask
    assert os.path.isfile(os.path.join("routes", "smoke_m8b.json")), "新建未落盘"
    assert app.v_rt_name.get() == "smoke_m8b"
    assert app.rt_map is not None and not app.rt_map.platforms
    vals = list(app.cb_rt_lib["values"])
    assert "smoke_m8b" in vals and "smoke_rt" in vals, vals
    print("route lib new ok:", vals)

    # (2) 脏检查-放弃: 画平台变脏 -> 下拉选 smoke_rt -> mock 否 -> 载入目标不留脏改
    s2 = app.rt_scale
    app.v_rt_tool.set("平台")
    app._rt_press(_Ev(40 * s2, 60 * s2))
    app._rt_release(_Ev(150 * s2, 60 * s2))
    assert app._rt_dirty(), "画了平台应判脏"
    messagebox.askyesnocancel = lambda *a, **k: False
    app.v_rt_name.set("smoke_rt")
    app._rt_lib_selected()
    messagebox.askyesnocancel = _yesno_c
    assert app.rt_map.name == "smoke_rt", app.rt_map.name
    assert app.rt_map.counts_text() == saved_txt, (app.rt_map.counts_text(), saved_txt)
    assert not app._rt_dirty()
    assert str(app.cfg["route"]["file"]) == "smoke_rt", app.cfg["route"]
    print("route lib select(discard) ok")

    # (3) 脏检查-取消: 弄脏 -> 选 smoke_m8b -> mock 取消 -> 显示回退, 内存原样
    s3 = app.rt_scale
    app._rt_press(_Ev(45 * s3, 62 * s3))
    app._rt_release(_Ev(155 * s3, 62 * s3))
    assert app._rt_dirty()
    messagebox.askyesnocancel = lambda *a, **k: None
    app.v_rt_name.set("smoke_m8b")
    app._rt_lib_selected()
    messagebox.askyesnocancel = _yesno_c
    assert app.v_rt_name.get() == "smoke_rt", app.v_rt_name.get()
    assert app.rt_map.name == "smoke_rt" and app._rt_dirty(), "取消后内存应原样"
    app._rt_load_name("smoke_rt", quiet=True)      # 复位干净
    assert not app._rt_dirty()
    print("route lib select(cancel) ok")

    # (4) 重命名: smoke_rt -> smoke_ren (json + 底图 png + route.file 跟着走)
    simpledialog.askstring = lambda *a, **k: "smoke_ren"
    app._rt_lib_rename()
    simpledialog.askstring = _ask
    assert not os.path.isfile(os.path.join("routes", "smoke_rt.json"))
    assert os.path.isfile(os.path.join("routes", "smoke_ren.json"))
    assert os.path.isfile(os.path.join("routes", "smoke_ren_base.png"))
    assert app.v_rt_name.get() == "smoke_ren"
    assert str(app.cfg["route"]["file"]) == "smoke_ren", app.cfg["route"]
    print("route lib rename ok")

    # (5) 导入: 合成麦嘟嘟 mapzip -> mock 文件框 -> 入库 + 载入 + coord_size
    mdd = {
        "name": "smoke_preset",
        "platforms": [{"id": 0, "x_range": [10, 140], "y": 100},
                      {"id": 1, "x_range": [20, 130], "y": 55}],
        "ladders": [{"id": 0, "x": 60, "y_range": [55, 100], "platform_ids": [1, 0]}],
        "platform_links": [], "jump_links": [], "drop_links": [],
        "portal_links": [], "teleport_links": [], "station_points": [],
        "minimap_rect": [5, 103, 138, 131],
    }
    zp = os.path.join(tempfile.gettempdir(), "smoke_preset.mapzip")
    with _zip.ZipFile(zp, "w") as z:
        z.writestr("map.json", _json.dumps(mdd, ensure_ascii=False))
    filedialog.askopenfilenames = lambda **k: (zp,)
    app._rt_lib_import()
    filedialog.askopenfilenames = _askfiles
    assert os.path.isfile(os.path.join("routes", "smoke_preset.json")), "导入未落盘"
    assert app.v_rt_name.get() == "smoke_preset", app.v_rt_name.get()
    assert app.rt_map.coord_size == (138, 131), app.rt_map.coord_size
    assert app.rt_map.counts()["平台"] == 2 and app.rt_map.counts()["绳梯"] == 1
    assert str(app.cfg["route"]["file"]) == "smoke_preset", app.cfg["route"]
    print("route lib import ok:", app.rt_map.counts_text())

    # (6) 整体偏移: dx=5 dy=-2 全体平移 -> 撤销还原
    before = [(p.x0, p.x1, p.y) for p in app.rt_map.platforms]
    app.v_rt_dx.set("5")
    app.v_rt_dy.set("-2")
    app._rt_offset()
    after = [(p.x0, p.x1, p.y) for p in app.rt_map.platforms]
    assert after == [(x0 + 5, x1 + 5, y - 2) for x0, x1, y in before], (before, after)
    assert "dx=5 dy=-2" in app.v_rt_stat.get(), app.v_rt_stat.get()
    app._rt_undo_fn()
    assert [(p.x0, p.x1, p.y) for p in app.rt_map.platforms] == before, "撤销未还原"
    print("route offset ok")

    # (7) 手动框选截取小地图: 合成帧 + ROI 预选 -> 拖框 -> 底图 (不依赖 rois.yaml 标定)
    #     合成场景建模: 锚点窗口=整帧 -> rois 相对窗口 == 相对帧, 预选框须精确落位
    vf2 = np.full((600, 900, 3), 40, dtype=np.uint8)
    vf2[100:220, 30:300] = (90, 120, 200)
    app._pv_geom = (1.0, 0, 0, vf2)
    app._pv_geom_t = __import__("time").monotonic()   # 必须"新鲜": _pv_live_frame 会拒旧帧
    _roi = app._rois.get("minimap")
    app._rois["minimap"] = {"x": 30 / 900, "y": 100 / 600,
                            "w": 270 / 900, "h": 120 / 600}
    if getattr(app, "rt_map", None) is not None:
        app.rt_map.minimap_rect = None   # 用 rois.yaml 值 (本图框选会覆盖, 见 _rt_crop_done)
    app.preview_dec.box = (0, 0, 900, 600)
    app._rt_crop_minimap()
    assert app._pick_active and app._pick_win is not None, "框选窗口未打开"
    assert "框选小地图" in app._pick_win.title(), app._pick_win.title()
    _pid = app._pick_cv.find_withtag("preset")
    assert _pid, "ROI 预选框未画"
    # 小地图框选现在按 0.5 倍显示 (Tk 解码 1920x1080 要 224ms -> 0.5 倍 ~56ms, 点开不卡)
    assert app._pick_geom[0] == 0.5, app._pick_geom
    assert list(app._pick_cv.coords(_pid[0])) == [15, 50, 150, 110], \
        app._pick_cv.coords(_pid[0])   # 窗口基准锁 + 0.5 显示缩放
    app._pick_press(_Ev(15, 50))
    app._pick_motion(_Ev(150, 110))
    app._pick_release(_Ev(150, 110))
    assert not app._pick_active and app._pick_win is None, "框选窗口未收尾"
    assert app.rt_base is not None and app.rt_base.shape[:2] == (120, 270), \
        app.rt_base.shape
    assert "270x120" in app.v_rt_base.get(), app.v_rt_base.get()
    if _roi is not None:
        app._rois["minimap"] = _roi
    print("route crop-minimap ok:", app.v_rt_base.get())

    # (8) 删除当前地图: mock 是 -> json 删 + route.file 清 + 编辑器复位
    messagebox.askyesno = lambda *a, **k: True
    app._rt_lib_delete()
    messagebox.askyesno = _yesno
    assert not os.path.isfile(os.path.join("routes", "smoke_preset.json"))
    assert app.rt_map is None and app.v_rt_name.get() == ""
    assert str(app.cfg["route"]["file"]) == "", app.cfg["route"]
    assert "smoke_preset" not in list(app.cb_rt_lib["values"])
    print("route lib delete ok")

    # 清理: 还原用户原 route.file (不是硬编码 "") / 删冒烟文件 / 回到无底图初始态
    app._save_route_cfg(orig_route_file)
    junk = (rp, bp,
            os.path.join("routes", "smoke_m8b.json"),
            os.path.join("routes", "smoke_ren.json"),
            os.path.join("routes", "smoke_ren_base.png"),
            os.path.join("routes", "smoke_preset.json"),
            os.path.join("routes", "smoke_preset_base.png"), zp)
    for p in junk:
        if os.path.isfile(p):
            os.remove(p)
    app._rt_lib_refresh()
    app.rt_base = None
    app.v_rt_base.set("未设置 (可无底图直接画)")
    app._rt_redraw()
    app.root.update()
    print("route tab ok, children=", len(fr_rt.winfo_children()))

    # Tk 拆除偶发竞态 (destroy 时残留 after 回调 -> TclError): 断言都已通过,
    # 这里容错, 否则回归会随机"假失败"
    try:
        app.root.destroy()
    except Exception as e:  # noqa: BLE001
        print(f"[ui_smoke] root.destroy 忽略: {e}")
    print("UI SMOKE PASS")


if __name__ == "__main__":
    main()
