# -*- coding: utf-8 -*-
"""怪物识别 —— **唯一入口** (新的 MIMI 引擎 + 你收集的怪物帧库)。

为什么要单独一个模块:
  以前 combat/controller.py 和 ui/preview.py **各算一遍**库路径和参数 ——
  预览页硬编码用老库 vision/templates/mobs_lib, 挂机用另一套 -> 两边不一致、
  你看到的框全是老库的 (满屏误报)。现在**只有这里**决定用哪个库、什么参数。

库目录: `mob/_frames`   (目录名 = <怪物编号>_<名字>, 如 3230300_幼魔精灵)
  · 由游戏 Unity SpriteSheet 抽出的**透明逐帧图** (无背景 -> 从根上少误报)
  · die 帧已移出到 mob/_removed_die (识别用不到, 且尸体/淡出特效会误报)
  · 旧库 vision/templates/mobs_lib 已不再使用 (mob.engine=legacy 也一并去掉)
"""
from __future__ import annotations

import json
import os
import threading

LIB_DIR = "mob/shots/_frames"      # 新默认(纯自截图库); 配置里 mob.lib_dir 优先          # 相对"程序根目录"; 也支持绝对路径


def lib_dir(cfg=None):
    """解析怪物帧库 (`.../mob/_frames`) 的绝对路径。

    按 MIMI 的做法多候选查找 (环境变量 -> exe 同级/上一级/上两级/mob -> cwd -> 配置),
    打包后 exe 被移动/换盘也不会静默变成"零模板"。
    """
    from vision.mimi_mob import find_lib
    return find_lib(cfg)


def get_selection(lib):
    """本图怪清单 (_selected.json): 怪物编号/名字/目录名 都可以"""
    try:
        return json.load(open(os.path.join(lib, "_selected.json"),
                              encoding="utf-8")) or []
    except Exception:  # noqa: BLE001
        return []


_SEL_LOCK = threading.Lock()
LAST_GOOD = "_selected_last_good.json"     # 上次"按图选出来"的非空清单


def _last_good_path(lib):
    return os.path.join(lib, LAST_GOOD)


def get_last_good(lib):
    try:
        import json as _j
        d = _j.load(open(_last_good_path(lib), encoding="utf-8"))
        return [str(x) for x in (d or [])]
    except Exception:  # noqa: BLE001
        return []


def _save_last_good(lib, sel):
    try:
        import json as _j
        p = _last_good_path(lib)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _j.dump(list(sel), f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def _dedupe_by_dir(lib, sel):
    """同一个怪目录只保留一条 ("0100101" 和 "0100101_蓝蜗牛" 会加载两份模板)"""
    try:
        from vision.mimi_mob import MimiMobDetector as _M
        dirs = [d for d in os.listdir(lib)
                if os.path.isdir(os.path.join(lib, d)) and not d.startswith("_")]
    except Exception:  # noqa: BLE001
        return list(sel)
    def _code(x):
        # "0100101_蓝蜗牛" 与 "0100101" 归一到同一个 key "0100101"
        t = str(x).strip()
        head = t.split("_", 1)[0]
        return head if head.isdigit() else t

    out, seen = [], set()
    for s in sel:
        key = _code(s)
        # 名字形式的条目再尝试对上真实目录, 归到同一个 code
        for d in dirs:
            if str(s) == d:
                key = _code(d)
                break
            try:
                if _M.dir_match(str(s), d):
                    key = _code(d)
                    break
            except Exception:  # noqa: BLE001
                pass
        if key in seen:
            continue
        seen.add(key)
        # 落盘用**目录名**: 纯编号 "0130100" 见不到名字, 界面上就"名字丢了"
        _canon = None
        for d in dirs:
            try:
                if _M.dir_match(str(s), d):
                    _canon = d
                    break
            except Exception:  # noqa: BLE001
                pass
        out.append(_canon or str(s))
    return out


def set_selection(lib, sel):
    """**原子写** _selected.json (先写 tmp 再 os.replace)。

    为什么必须原子: 挂机线程(controller)与预览线程(preview)会**并发**写同一个文件,
    普通 open(w) 是"先截断再写" -> 另一个线程正好读到半截 JSON ->
    get_selection 返回 [] -> "本图怪清单为空 -> 不报框"(静默失效, 界面毫无报错)。
    """
    sel = _dedupe_by_dir(lib, sel)
    p = os.path.join(lib, "_selected.json")
    tmp = p + ".tmp"
    try:
        with _SEL_LOCK:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(list(sel), f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)        # 原子替换
        return True
    except Exception:  # noqa: BLE001
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:  # noqa: BLE001
            pass
        return False


OFF_FILE = "_selection_off.json"

BY_MAP_FILE = "_selected_by_map.json"


def load_by_map(lib):
    """{地图名: [目录名...]} —— 每张图各自的怪清单"""
    try:
        import json
        import io as _io
        d = json.load(_io.open(os.path.join(lib, BY_MAP_FILE), encoding="utf-8"))
        if isinstance(d, dict):
            return {str(k): [str(x) for x in (v or [])] for k, v in d.items()}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_by_map(lib, d):
    try:
        import json
        p = os.path.join(lib, BY_MAP_FILE)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def get_selection_for_map(lib, map_name):
    if not lib or not map_name:
        return []
    return list(load_by_map(lib).get(str(map_name)) or [])


def set_selection_for_map(lib, map_name, sel):
    """写"这张图"的清单: 同时更新全局 _selected.json(兼容) 与 _selected_map.txt"""
    if not lib or not map_name:
        return []
    sel = list(sel or [])
    d = load_by_map(lib)
    d[str(map_name)] = [str(x) for x in sel]
    _save_by_map(lib, d)
    try:
        set_selection(lib, sel)
    except Exception:  # noqa: BLE001
        pass
    try:
        open(os.path.join(lib, "_selected_map.txt"), "w",
             encoding="utf-8").write(str(map_name))
    except Exception:  # noqa: BLE001
        pass
    return sel


def get_off_list(lib):
    """被用户**主动移除**的怪目录名 (不许被"按攻略库重建"装回来)"""
    try:
        import json
        import io as _io
        p = os.path.join(lib, OFF_FILE)
        d = json.load(_io.open(p, encoding="utf-8"))
        return [str(x) for x in (d or [])]
    except Exception:  # noqa: BLE001
        return []


def set_off_list(lib, names):
    try:
        import json
        p = os.path.join(lib, OFF_FILE)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(sorted({str(x) for x in names}), f, ensure_ascii=False,
                      indent=1)
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def off_add(lib, name):
    """把某只怪列入"别再自动加"-名单 (也把它从当前清单里拿掉)"""
    nm = str(name).strip()
    if not nm or not lib:
        return
    offs = [x for x in get_off_list(lib) if x != nm]
    offs.append(nm)
    set_off_list(lib, offs)
    try:
        sel = [x for x in get_selection(lib)
               if not (str(x) == nm or str(x).startswith(nm + "_"))
               and not str(nm).startswith(str(x) + "_")]
        set_selection(lib, sel)
    except Exception:  # noqa: BLE001
        pass


def off_remove(lib, name):
    nm = str(name).strip()
    if not nm or not lib:
        return
    offs = [x for x in get_off_list(lib)
            if not (x == nm or x.startswith(nm + "_")
                    or str(nm).startswith(x + "_"))]
    set_off_list(lib, offs)


def ensure_selection(cfg, cur_map, verbose=True):
    """本图怪清单 = **攻略库登记的** ∪ **你手动补的** (漏怪就补, 不覆盖)。

    只在"清单为空"或"换了图"时重算 -> 尊重手动改动。
    返回清单 (编号列表)。
    """
    lib = lib_dir(cfg)
    if not lib:
        return []
    # KINGSMAN_NO_MAPSELECT=1: 只读模式 —— 自动化/评测绝不能改写用户库的选择
    # (2026-11-20: 跑测试把 Desktop\images\_selected.json 改成了 ["红蜗牛"],
    #  连带 hybrid 测试都挂了。这里统一在入口挡住, 覆盖 pages.py/preview.py/make_detector 全部调用方)
    if str(os.environ.get("KINGSMAN_NO_MAPSELECT", "")).lower() in (
            "1", "true", "yes", "on"):
        return get_selection(lib)
    # ① 这张图有没有**自己的**清单 (最重要: 以前只有全局一份, 换图就串味)
    _per_map = get_selection_for_map(lib, cur_map)
    if _per_map:
        try:
            from vision.mimi_mob import MimiMobDetector as _MD2
            _dirs2 = [d for d in os.listdir(lib)
                      if os.path.isdir(os.path.join(lib, d))
                      and not d.startswith("_")]
            _dirs2_img = [d for d in _dirs2
                          if any(x.lower().endswith((".bmp", ".png"))
                                 for x in os.listdir(os.path.join(lib, d))
                                 if os.path.isfile(os.path.join(lib, d, x)))]
        except Exception:  # noqa: BLE001
            _dirs2_img = []
        _keep = [x for x in _per_map
                 if any(str(x) == d or str(x).split("_")[0] in d
                        for d in _dirs2_img)]
        if _keep:
            set_selection(lib, _keep)
            try:
                open(os.path.join(lib, "_selected_map.txt"), "w",
                     encoding="utf-8").write(str(cur_map))
            except Exception:  # noqa: BLE001
                pass
            if verbose:
                print(f"[mob] 本图怪清单: {cur_map} -> {len(_keep)} 种 "
                      f"(这张图自己的清单, 已存档)")
            return _keep
    sel = get_selection(lib)
    mf = os.path.join(lib, "_selected_map.txt")
    try:
        old = open(mf, encoding="utf-8").read().strip()
    except Exception:  # noqa: BLE001
        old = ""
    auto, extra = [], []
    try:
        from vision.mapmobs import MapMobs, get_extras
        auto = MapMobs().select_for_map(lib, cur_map) or []
        # 2026-10-27 修: 以前没传 cfg -> 手动补怪表从**旧库**读, 换库后带进一堆
        # 不存在的目录名 (如 3230301/石巨人), 清单被污染。
        # 两个键都读 (兼容历史落盘: 有人按 route.file 存过, 有人按 mob.map 存过)
        extra = list(dict.fromkeys(
            list(get_extras(cur_map, cfg))
            + list(get_extras(resolve_map_key(cfg), cfg))))
    except Exception:  # noqa: BLE001
        pass
    want = list(dict.fromkeys(list(auto) + list(extra)))
    # 只保留库里**真实存在**的目录 (旧库残留的编号/名字一律丢掉)
    try:
        from vision.mimi_mob import MimiMobDetector as _MD
        _dirs = [d for d in os.listdir(lib)
                 if os.path.isdir(os.path.join(lib, d)) and not d.startswith("_")]
        want = [w for w in want if any(_MD.dir_match(str(w), d) for d in _dirs)]
        # 没有图的目录不进"本图清单" —— 否则界面一堆 "0 帧" 白占位,
        # 检测器也会为它们建空模板槽 (用户实测: 石膏犬/木乃伊犬/石膏士兵 全 0 帧)
        _dirs_img = []
        for _d in _dirs:
            try:
                if any(_x.lower().endswith((".bmp", ".png"))
                       for _x in os.listdir(os.path.join(lib, _d))):
                    _dirs_img.append(_d)
            except OSError:
                pass
        if _dirs_img != _dirs:
            _before = len(want)
            want = [w for w in want
                    if any(_MD.dir_match(str(w), d) for d in _dirs_img)]
            if _before != len(want) and verbose:
                print(f"[mob] 跳过 {_before - len(want)} 种没有图的目录"
                      f" (先用 ✂ 截几张再勾选)")
        # 条目统一成**真实目录名**: 攻略库给的是名字("木妖"), 目录是 "0130100_木妖",
        # 不规范的话界面只显示半边、预览也反查不到
        _cmap = {}
        for _w in want:
            for _d in _dirs_img:
                try:
                    if _MD.dir_match(str(_w), _d):
                        _cmap[str(_w)] = _d
                        break
                except Exception:  # noqa: BLE001
                    pass
        if _cmap:
            want = [str(_cmap.get(str(_w), str(_w))) for _w in want]
            want = list(dict.fromkeys(want))
    except Exception:  # noqa: BLE001
        pass
    # 用户主动移除的怪不许被"按攻略库重建/切图"装回来
    try:
        _offs = get_off_list(lib)
        if _offs and want:
            def _is_off(x):
                for o in _offs:
                    if str(x) == o or str(x).startswith(o + "_") \
                            or str(o).startswith(str(x) + "_"):
                        return True
                return False
            _dropped = [w for w in want if _is_off(w)]
            want = [w for w in want if not _is_off(w)]
            if _dropped and verbose:
                print(f"[mob] 按黑名单跳过 {len(_dropped)} 种 (你手动移除过): "
                      f"{_dropped[:6]}")
    except Exception:  # noqa: BLE001
        pass
    if not want and cur_map and cur_map != old:
        # 这张图在攻略库里有怪, 但**你还没截图**(目录空) -> 本图清单就是空的。
        # 以前这里会"沿用上次有效清单" -> 把上一张图的怪当成这张图的(用户实测串味)。
        if verbose:
            print(f"[mob] 本图怪清单: {cur_map} 还没有可用的模板 "
                  f"(攻略库有怪但目录里没图) -> 本图不识别; "
                  f"到怪物模板页「按攻略库建怪清单」再逐只 ✂ 截图")
        try:
            set_selection_for_map(lib, cur_map, [])
        except Exception:  # noqa: BLE001
            pass
        return []
    if not want and cur_map and cur_map != old and not sel:
        # 攻略库没这张图, 而且当前清单是空的 -> 用上次成功选出的清单兜底,
        # 否则识别整个关掉 (实机: 图漂到没数据的图 -> 一只怪都不报)
        last = get_last_good(lib)
        if last:
            set_selection(lib, last)
            if verbose:
                print(f"[mob] 本图怪清单: {cur_map} 攻略库无数据 -> 暂用上次"
                      f"有效清单 {len(last)} 种 {last[:6]}; "
                      f"到怪物模板页手动加/减 (会记住)")
            return last
        if verbose:
            print(f"[mob] 本图怪清单: {cur_map} 攻略库无数据, 也没有历史清单 -> "
                  f"怪物识别关闭; 到怪物模板页右栏手动加怪 (会记进 _map_extra.json)")
        return sel
    if not want and cur_map and cur_map != old and verbose:
        # 这张图在攻略库里查不到怪 -> 以前会**静悄悄沿用上一张图的清单**(认错怪)
        print(f"[mob] 本图怪清单: {cur_map} 在攻略库里没有数据 -> 沿用"
              f"{len(sel)} 种旧清单({sel[:6] if sel else '-'}); "
              f"到怪物模板页手动补怪(会记进 _map_extra.json), 或换用另一个库")
    if want and ((not sel) or (cur_map and cur_map != old)):
        try:
            set_selection_for_map(lib, cur_map, want)     # 每张图各存一份
        except Exception:  # noqa: BLE001
            set_selection(lib, want)
        _save_last_good(lib, want)          # 兜底: 换到没数据的图时还能用它
        if verbose:
            print(f"[mob] 本图怪清单: {cur_map} -> {len(want)} 种 "
                  f"(攻略库 {len(auto)} + 手动补 {len(extra)}) "
                  + (f"{want[:10]}" if len(want) <= 10 else ""))
        try:
            open(mf, "w", encoding="utf-8").write(cur_map)
        except Exception:  # noqa: BLE001
            pass
        return want
    if not sel and want:
        set_selection(lib, want)
        return want
    return sel


def add_to_selection(cfg, mob_id, verbose=True):
    """把一个怪加进"本图怪清单" (手动补 -> 换图也带着)"""
    lib = lib_dir(cfg)
    if not lib:
        return []
    sel = get_selection(lib)
    try:
        off_remove(lib, str(mob_id).strip())     # 重新加入 = 解除"别再自动加"
    except Exception:  # noqa: BLE001
        pass
    mid = str(mob_id).strip()
    if not mid:
        return sel
    if not any(str(s) == mid or str(s).startswith(mid + "_") for s in sel):
        sel = list(sel) + [mid]
        set_selection(lib, sel)
        try:
            # 每张图各存一份 (换图不串味, 重启也记得)
            set_selection_for_map(lib, _cur_map_guess(cfg), sel)
        except Exception:  # noqa: BLE001
            pass
        try:
            from vision.mapmobs import add_extra
            add_extra(_cur_map_guess(cfg), mid, cfg)
        except Exception:  # noqa: BLE001
            pass
        if verbose:
            print(f"[mob] 手动补怪: {mid} -> 本图清单 {len(sel)} 种")
    return sel


def resolve_map_key(cfg):
    """当前图标识 (唯一口径): **route.file 优先**, mob.map 兜底。

    为什么路线优先: 界面的"地图别名"已经改成自动跟随路线(mob.map 只是它的镜像),
    而历史配置里 mob.map 可能是很久以前另一张图的旧值 —— 若让 mob.map 优先,
    开机就会按旧图加载怪清单(实测: route=野猪的领土 但 mob.map=地铁一号线第2地区,
    结果只加载了小幽灵)。两处不一致时以路线为准, 并同步回 mob.map。
    """
    try:
        # ★ 新路线(newmap)口径：world.map_id 才是权威地图；route.file / mob.map 只是镜像。
        #   切图后若旧 route.file 没跟着改（以前 newmap 页特意不碰它），按图选怪会拿到旧图清单。
        _src = str(((cfg.get("route") or {}).get("source")) or "").strip().lower()
        _wmid = str(((cfg.get("world") or {}).get("map_id")) or "").strip()
        if _src == "newmap" and _wmid:
            try:
                from vision.mapmobs import map_name_by_id
                _nm = map_name_by_id(_wmid)
                if _nm:
                    cfg.setdefault("route", {})["file"] = _nm
                    cfg.setdefault("mob", {})["map"] = _nm
                    return _nm
            except Exception:  # noqa: BLE001
                pass
        _rt = str(((cfg.get("route") or {}).get("file")) or "").strip()
        _al = str(((cfg.get("mob") or {}).get("map")) or "").strip()
        key = _rt or _al
        if _rt and _al and _rt != _al:
            cfg.setdefault("mob", {})["map"] = _rt      # 自愈: 镜像跟随路线
        return key
    except Exception:  # noqa: BLE001
        return ""


def _cur_map_guess(cfg):
    """补怪归属的图名: 与 resolve_map_key 同一口径"""
    return resolve_map_key(cfg)


SCALES_FILE = "_scales.json"


def load_scales_map(lib):
    """<库>/_scales.json  {"目录名": k}"""
    try:
        import json
        p = os.path.join(lib, SCALES_FILE)
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8")) or {}
            out = {}
            for k, v in d.items():
                try:
                    out[str(k)] = float(v)
                except (TypeError, ValueError):
                    pass
            return out
    except Exception:  # noqa: BLE001
        pass
    return {}


def save_scale(lib, mob, value):
    """给一只怪写它自己的库尺度 (原子写)"""
    try:
        import json
        p = os.path.join(lib, SCALES_FILE)
        d = {}
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8")) or {}
        d[str(mob)] = round(float(value), 3)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return True
    except Exception:  # noqa: BLE001
        return False


def load_thresholds(lib):
    """每只怪单独阈值: <lib>/_thresholds.json  {"2230102_野猪": 0.62, ...}
    (照 MIMI 的 monster_profiles: 假框多的怪单独调高, 漏怪的单独调低)"""
    try:
        p = os.path.join(lib, "_thresholds.json")
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8")) or {}
            return {str(k): float(v) for k, v in d.items()}
    except Exception:  # noqa: BLE001
        pass
    return {}


def save_threshold(lib, mob, value):
    """给一只怪写单独阈值 (UI/命令行都能用)"""
    try:
        p = os.path.join(lib, "_thresholds.json")
        d = {}
        if os.path.isfile(p):
            d = json.load(open(p, encoding="utf-8")) or {}
        d[str(mob)] = float(value)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


def _find_config(name: str) -> str:
    """在多个候选根目录下找 config/<name> (exe同级 / cwd / 包内 / 上级)。"""
    import sys
    cands = []
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        cands += [os.path.join(exe_dir, "config", name),
                  os.path.join(os.path.dirname(exe_dir), "config", name)]
    except Exception:  # noqa: BLE001
        pass
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands += [os.path.join(here, "config", name),
              os.path.join(os.getcwd(), "config", name)]
    for c in cands:
        if os.path.isfile(c):
            return c
    return ""


def _num(cfg, key, default, cast=float):
    """取配置数字, **保留 0**。

    为什么不用 `cfg.get(k, d) or d`: 那样配成 0 会被换成默认值
    (yolo_conf=0 / yolo_min_w=0 / min_color_spread=0 这些都该能关掉)。
    """
    try:
        v = (cfg or {}).get(key, None)
        if v is None:
            return default
        return cast(v)
    except (TypeError, ValueError):
        return default


def _capture_size(cfg=None):
    """实际采集分辨率 (device.yaml capture.size), 读不到就用 1920x1080。"""
    try:
        import yaml
        p = _find_config("device.yaml")
        if p:
            d = yaml.safe_load(open(p, encoding="utf-8")) or {}
            sz = (d.get("capture") or {}).get("size")
            if sz:
                return int(sz[0]), int(sz[1])
    except Exception:  # noqa: BLE001
        pass
    return 1920, 1080


def auto_exclude_rects(cfg=None, verbose=False):
    """从 config/rois.yaml 生成"不报框"的区域 (像素坐标)。

    小地图里有黄点/UI 图标, 血条/经验条上有彩色像素块 —— 不排除会被识别成怪。
    归一化坐标 (0~1) 按 window.size 换算成像素; 与实际帧尺寸不一致时由调用方负责。
    """
    try:
        import sys
        import yaml
        p = _find_config("rois.yaml")
        if not p:
            return []
        d = yaml.safe_load(open(p, encoding="utf-8")) or {}
        rois = d.get("rois") or {}
        # **按采集分辨率换算**, 不用 rois 里的 window.size:
        # device.yaml capture.size 才是**实际帧的尺寸**(有 1280x720/800x600 降级档),
        # 用错尺寸 -> 小地图/血条排除框全部错位 -> 过滤失效或误过滤。
        W, H = _capture_size(cfg)
        out = []
        for key in ("minimap", "hp_bar", "mp_bar", "exp_bar", "hp_text"):
            r = rois.get(key)
            if not isinstance(r, dict):
                continue
            if not {"x", "y", "w", "h"} <= set(r):
                continue
            out.append((int(float(r["x"]) * W), int(float(r["y"]) * H),
                        int((float(r["x"]) + float(r["w"])) * W),
                        int((float(r["y"]) + float(r["h"])) * H)))
        if out and verbose:
            print(f"[mob] 自动排除区域 {len(out)} 个: {out}")
        return out
    except Exception as e:  # noqa: BLE001
        if verbose:
            print(f"[mob] 读 rois 失败(不排除): {e!r}")
        return []


def make_detector(cfg=None, selected_only=True, verbose=True, only=None, exclude=None):
    """造怪物检测器 —— **只用 MIMI(自截图模板 + OpenCV)**。

    2026-11-25 按用户要求删除怪物 YOLO 识别: engine=yolo/hybrid 会被强制回落成 mimi
    (YOLO 只报 "mob" 一个无名类, 0.3x 的草丛/枝条经常被当怪, 且不吃模板阈值)。


    only = 只加载这一只怪 (试认用); None = 按本图怪清单。
    exclude = 不要报框的区域 (小地图等) [(x1,y1,x2,y2), ...]
    返回 None = 没有可用库或没有模板 -> 调用方应把怪物识别当作关闭。
    """
    mo0 = (cfg or {}).get("mob") or {}
    engine = str(mo0.get("engine", "mimi") or "mimi").strip().lower()
    # 按图选怪: 开机 / 换图重建 都会走到这里 -> 自动切到"当前地图的怪"
    # (以前只有 UI 页调 ensure_selection, 挂机中换图后模型不会换)
    # KINGSMAN_NO_MAPSELECT=1: 自动化/评测时别改写用户库的 _selected.json
    _noselect = str(os.environ.get("KINGSMAN_NO_MAPSELECT", "")).lower() in (
        "1", "true", "yes", "on")
    if selected_only and not only and not _noselect:
        try:
            ensure_selection(cfg, resolve_map_key(cfg), verbose=verbose)
        except Exception as e:  # noqa: BLE001 —— 选怪失败不能挡住识别
            if verbose:
                print(f"[mob] 按图选怪失败(沿用现有清单): {e!r}")
    # V107: 没显式传 exclude -> 先读 mob.exclude_rects 显式覆盖，
    # 否则自动用 rois (小地图/血条/HUD)
    if exclude is None:
        _manual_ex = mo0.get("exclude_rects") or []
        _manual = []
        if isinstance(_manual_ex, (list, tuple)):
            for _r in _manual_ex:
                try:
                    if len(_r) == 4:
                        _manual.append(tuple(int(float(v)) for v in _r))
                except (TypeError, ValueError):
                    continue
        if _manual:
            exclude = _manual
        elif bool(mo0.get("auto_exclude_rois", True)):
            exclude = auto_exclude_rects(cfg, verbose=False) or None
    if engine == "hpbar":                 # 血条检测(纯 OpenCV, 不是 YOLO) 保留
        return _make_hpbar(cfg, verbose=verbose)
    if engine not in ("mimi", ""):
        if verbose:
            print(f"[mob] engine={engine!r} 已停用(怪物 YOLO 识别已删除) -> 改用 MIMI 模板识别")
        engine = "mimi"
    _mimi_only = _make_mimi(cfg, selected_only, verbose, only, exclude)
    if _mimi_only is None:
        return None
    if mo0.get("hpbar_assist"):
        _hp = _make_hpbar(cfg, verbose=False)
        if _hp is not None:
            if verbose:
                print("[mob] MIMI + 血条补框 (模板漏掉的怪用血条兜底; 不含 YOLO)")
            return HybridMobDetector(_mimi_only, _NullYolo(), verbose=False,
                                     hpbar=_hp)
    return _mimi_only
    return _make_mimi(cfg, selected_only, verbose, only, exclude)


def apply_detector_cfg(det, cfg: dict) -> bool:
    """把最新 mob 配置推到**运行中的**检测器（预览/挂机各持一份）

    只针对 MimiMobDetector（怪物 YOLO 已删除, 不会再出现 hybrid/yolo 包装）。
    """
    if det is None:
        return False
    ok = False
    mo = dict(cfg or {})
    for obj in (det, getattr(det, "mimi", None), getattr(det, "yolo", None)):
        if obj is None:
            continue
        fn = getattr(obj, "apply_cfg", None)
        if callable(fn):
            try:
                fn(mo)
                ok = True
            except Exception:                      # noqa: BLE001
                pass
        if hasattr(obj, "threshold") and mo.get("detect_conf") not in (None, ""):
            try:
                obj.threshold = float(mo["detect_conf"])
                ok = True
            except (TypeError, ValueError):
                pass
    if hasattr(det, "threshold") and mo.get("detect_conf") not in (None, ""):
        try:
            det.threshold = float(mo["detect_conf"])
        except (TypeError, ValueError):
            pass
    _um = mo.get("yolo_unlabeled_min")
    if _um is not None and hasattr(det, "unlabeled_min"):
        try:
            det.unlabeled_min = float(_um)
            ok = True
        except (TypeError, ValueError):
            pass
    yc = mo.get("yolo_conf")
    if yc is not None:
        for obj in (getattr(det, "yolo", None), det):
            if obj is not None and hasattr(obj, "conf"):
                try:
                    obj.conf = float(yc)
                    ok = True
                except (TypeError, ValueError):
                    pass
    return ok


class _NullYolo:
    """空 YOLO：怪物 YOLO 已删除，但 Hybrid 包装还用它做"血条补框"的占位"""

    def detect(self, frame):
        return []

    def close(self):
        pass


class HybridMobDetector:
    """模板 + YOLO 融合: 模板优先 (带种类名), YOLO 只补"模板没覆盖到的怪"。"""

    def __init__(self, mimi, yolo, merge_px=None, verbose=True, hpbar=None,
                 unlabeled_min=None):
        self.mimi = mimi
        self.yolo = yolo
        # YOLO 只会报"mob"(没有种类名)。它自己的 conf 门槛通常只有 0.25~0.35,
        # 于是草丛/树枝这种 0.30~0.45 的框会被当成怪冒出来（用户截图: "mob 0.38"）。
        # 这条门槛只约束**没有模板命中**的 YOLO-only 结果: 默认 0.65。
        self.unlabeled_min = float(0.65 if unlabeled_min is None
                                   else unlabeled_min)
        self.unlabeled_dropped = 0
        # 血条补框 (照 ADS 的 with_enemy_hp_bar): 模板/YOLO 都被掉落物挡住时,
        # 怪物血条往往还露着 -> 用血条连通域反推一个框补进结果
        self.hpbar = hpbar
        self.hpbar_added = 0
        # 合并判据用"模板中心落在 YOLO 框内(外扩 8px)"而不是固定 40px 中心距:
        # YOLO 的框偏大且中心常偏下 15~25px (实测), 40px 会把同一只怪算成两只,
        # 而真正相邻的两只怪中心只差 ~100px, 固定半径又容易误并。
        self.merge_px = float(merge_px if merge_px is not None else 40.0)
        self.merge_pad = 8.0
        self.center_coords = False
        self.threshold = getattr(mimi, "threshold", 0.5)
        # count/loaded_dirs 只反映**模板** (界面会显示"模板 N 张 (M 种)"),
        # YOLO 是一个类别, 混进去会显示成 "25 张 (4 种)" -> 误导
        self.count = int(getattr(mimi, "count", 0))
        self.loaded_dirs = list(getattr(mimi, "loaded_dirs", []) or [])
        self.yolo_loaded = True
        self._verbose = verbose
        if verbose:
            print(f"[mob] hybrid: 模板 {getattr(mimi, 'count', 0)} 张 + YOLO, "
                  f"中心距 {self.merge_px:.0f}px 内视为同一只")

    def __getattr__(self, name):
        """把未知属性透传给内部引擎 (界面会读 templates / lib_scale / _roi_of 等)。

        __getattr__ 只在正常查找失败时才调用, 所以不会影响自身属性;
        用 self.__dict__.get 取子引擎, 避免 __init__ 期间的递归。
        """
        for src in ("mimi", "yolo"):
            obj = self.__dict__.get(src)
            if obj is not None:
                try:
                    return getattr(obj, name)
                except AttributeError:
                    pass
        raise AttributeError(
            f"{type(self).__name__!r} object has no attribute {name!r}")

    def detect(self, frame):
        out = list(self.mimi.detect(frame) or [])
        if self.hpbar is not None:
            out = self._merge_hpbar(frame, out)
        try:
            extra = self.yolo.detect(frame) or []
        except Exception as e:  # noqa: BLE001 — YOLO 挂了不能影响模板识别
            if self._verbose:
                print(f"[mob] YOLO 推理异常(已忽略): {e!r}")
            return out
        for d in extra:
            dup = False
            _x0, _y0 = d["x"] - self.merge_pad, d["y"] - self.merge_pad
            _x1 = d["x"] + d["w"] + self.merge_pad
            _y1 = d["y"] + d["h"] + self.merge_pad
            for m in out:
                mx = m["x"] + m["w"] / 2.0
                my = m["y"] + m["h"] / 2.0
                # ① 模板中心落在 YOLO 框内 -> 同一只
                if _x0 <= mx <= _x1 and _y0 <= my <= _y1:
                    dup = True
                    break
                # ② 中心距很近 (框都很小时兜底)
                cx = d["x"] + d["w"] / 2.0
                cy = d["y"] + d["h"] / 2.0
                if (cx - mx) ** 2 + (cy - my) ** 2 <= 24.0 ** 2:
                    dup = True
                    break
            if not dup:
                _cf = float(d.get("conf", 0) or 0)
                if _cf < self.unlabeled_min:
                    # 没有模板命中 + 置信度不够 -> 不当作怪(草丛/枝条/背景物)
                    self.unlabeled_dropped += 1
                    continue
                d = dict(d)
                d["name"] = "mob"          # YOLO 不分种类
                d["yolo"] = True
                out.append(d)
        out.sort(key=lambda z: -float(z.get("conf", 0)))
        return out

    def _merge_hpbar(self, frame, out):
        """血条 -> 补框: 只补"现有框都没盖住"的血条 (已识别到的怪不重复报)。"""
        try:
            hits = self.hpbar.detect(frame) or []
        except Exception:  # noqa: BLE001 — 血条引擎挂了不能影响主识别
            return out
        if not hits:
            return out
        added = 0
        for h in hits:
            hx = h.get("x")
            hy = h.get("y")
            hw = h.get("w") or 0
            hh = h.get("h") or 0
            if hx is None or hy is None:
                continue
            hcx, hcy = hx + hw / 2.0, hy + hh / 2.0
            dup = False
            for m in out:
                mx = m["x"] + m["w"] / 2.0
                my = m["y"] + m["h"] / 2.0
                # 现有框中心落在血条框附近 (外扩 24px) -> 已经识别到了
                if (abs(mx - hcx) <= hw / 2.0 + 24 and abs(my - hcy) <= hh / 2.0 + 24):
                    dup = True
                    break
            if dup:
                continue
            d = {"name": "hpbar", "x": int(hx), "y": int(hy),
                 "w": int(hw), "h": int(hh),
                 "box": (int(hx), int(hy), int(hw), int(hh)),
                 "conf": _num(h, "conf", 0.5),
                 "hpbar": True}
            out.append(d)
            added += 1
        if added:
            self.hpbar_added += added
        return out

    def close(self):
        for d in (self.mimi, self.yolo, self.hpbar):
            try:
                if d is not None and hasattr(d, "close"):
                    d.close()
            except Exception:  # noqa: BLE001
                pass


def _make_hpbar(cfg, verbose=True):
    """血条检测引擎 (绿色种子法); 配置项 mob.hpbar_* 可调"""
    from vision.mob_hpbar import HpBarMobDetector
    mo = (cfg or {}).get("mob") or {}
    try:
        bgr = mo.get("hpbar_bgr") or (71, 204, 64)
        if isinstance(bgr, str):
            bgr = tuple(int(x) for x in bgr.replace("[", "").replace("]", "").split(","))
        return HpBarMobDetector(
            bgr=bgr,
            tol=int(mo.get("hpbar_tol", 38) or 38),
            min_w=int(mo.get("hpbar_min_w", 16) or 16),
            max_w=int(mo.get("hpbar_max_w", 90) or 90),
            verbose=verbose,
        )
    except Exception as e:  # noqa: BLE001
        if verbose:
            print(f"[hpbar] 初始化失败: {e!r}")
        return None


def map_overrides(cfg, verbose=False):
    """读本图(路线)的逐图阈值覆盖 —— 对齐麦嘟嘟 map.json 的每图参数。

    返回 {"detect_conf":..., "color_dist":..., "edge_min":..., "confirm_frames":...}
    (只包含路线里真的写了的键; 没有就返回空 -> 用 farm.yaml 的全局值)
    """
    out = {}
    try:
        rt = (cfg or {}).get("route") or {}
        name = str(rt.get("file") or "").strip()
        if not name:
            return out
        from route import RouteMap
        p = os.path.join("routes", name + ".json")
        if not os.path.isfile(p):
            return out
        rm = RouteMap.load(p)
        prm = dict(getattr(rm, "params", {}) or {})
        for k in ("detect_conf", "color_dist", "edge_min", "confirm_frames"):
            if prm.get(k) is not None:
                out[k] = prm[k]
        if out and verbose:
            print(f"[mob] 本图阈值覆盖 ({name}): {out}")
    except Exception as e:  # noqa: BLE001 — 读路线失败不该影响识别
        if verbose:
            print(f"[mob] 读本图阈值失败(已忽略): {e!r}")
    return out


def _make_mimi(cfg, selected_only, verbose, only, exclude):
    """原 MIMI 模板检测器 (从 make_detector 原样搬过来, 逻辑不变)"""
    from vision.mimi_mob import MimiMobDetector
    mo = (cfg or {}).get("mob") or {}
    lib = lib_dir(cfg)
    if not lib:
        if verbose:
            print("[mob] 找不到怪物帧库 (mob/_frames) -> 怪物识别关闭; "
                  f"可用环境变量 KINGSMAN_MOB_DIR 指向它")
        return None
    # 阈值以感知页的"相似度阈值"(mob.detect_conf) 为准;
    # 老配置只有 mimi_threshold 时回退到它 (兼容旧 farm.yaml)。
    # 2026-10-27 修 bug: 界面写 detect_conf、检测器读 mimi_threshold -> 设置无效。
    _thr = mo.get("detect_conf", None)
    if _thr in (None, ""):
        _thr = mo.get("mimi_threshold", 0.50)
    try:
        _thr = float(_thr)
    except (TypeError, ValueError):
        _thr = 0.50
    _ov = map_overrides(cfg, verbose=verbose)
    # 2026-11-24: 界面上的"匹配相似度"必须是**权威**值。
    # 以前每图覆盖(map.json)和每怪覆盖(_thresholds.json)会静默盖掉它 ->
    # 用户把阈值从 0.6 调到 0.8, 实际还在用 0.35(截图里 conf 0.38 还能框出来)。
    _use_map_thr = bool(mo.get("use_map_thresholds", False))
    if _ov.get("detect_conf") is not None:
        if _use_map_thr:
            try:
                _thr = float(_ov["detect_conf"])
            except (TypeError, ValueError):
                pass
        elif verbose:
            print(f"[mob] 忽略本图阈值覆盖 {_ov['detect_conf']}"
                  f"（以感知页 {_thr:.2f} 为准；想用本图值请把 mob.use_map_thresholds 设为 true）")
    det = MimiMobDetector(
        lib,
        # 默认值与 MIMI 原版一致: 阈值 0.50，不限每怪帧数，ROI 到 y=1000。
        threshold=_thr,
        mirror=bool(mo.get("flip", True)),
        max_per_tpl=int(mo.get("mimi_max_per_tpl", 8) or 8),
        canny_lo=int(mo.get("mimi_canny_lo", 60) or 60),
        canny_hi=int(mo.get("mimi_canny_hi", 140) or 140),
        scale=_num(mo, "mimi_scale", 0.25),
        lib_scale=_num(mo, "mimi_lib_scale", 1.4),
        shot_scale=_num(mo, "mimi_shot_scale", 1.0),
        max_per_mob=int(mo.get("mimi_max_per_mob", 0) or 0),
        skip_bottom=_num(mo, "mimi_skip_bottom", 0.0),
        min_tpl=int(mo.get("mimi_min_tpl", 20) or 0),
        workers=int(mo.get("mimi_workers", 0) or 0),
        thresholds=(load_thresholds(lib)
                    if bool(mo.get("use_per_mob_thresholds", False)) else {}),
        scales_map=load_scales_map(lib),
        vote_min=int(mo.get("mimi_vote_min", 2) or 1),
        vote_r=float(mo.get("mimi_vote_r", 14.0) or 14.0),
        palette_min=float(mo.get("mimi_palette_min", 0.0) or 0.0),
        color_corr_min=float(mo.get("mimi_color_corr_min", 0.55) or 0.0),
        grad_min=float(mo.get("mimi_grad_min", 0.50) or 0.0),
        selected_only=bool(selected_only),
        verbose=bool(verbose),
        only=only,
        exclude=exclude,
        # 三层校验 (对齐麦嘟嘟): 颜色复核 / 边缘复核 / 连续帧确认
        color_dist=float(_ov.get("color_dist",
                                 mo.get("color_dist", 40.0)) or 0.0),
        edge_min=float(_ov.get("edge_min", mo.get("edge_min", 0.50)) or 0.0),
        confirm_frames=int(_ov.get("confirm_frames",
                                   mo.get("confirm_frames", 2)) or 0),
        # 局部优先搜索 (照 ADS 两段搜索) + 颜色纯度下限 (照 ADS min_color_spread)
        local_search=bool(mo.get("mimi_local_search", True)),
        full_every=int(mo.get("mimi_full_every", 3) or 3),
        local_pad=int(mo.get("mimi_local_pad", 60) or 60),
        color_spread=_num(mo, "min_color_spread", 0),
        # 掩码匹配 (2026-11-16): 库图是透明/纯色底精灵图, 背景必须掩掉
        use_mask=bool(mo.get("mimi_use_mask", False)),
        match_metric=str(mo.get("mimi_match_metric", "ccoeff")),
        auto_scale=bool(mo.get("mimi_auto_scale", False)),
        scales=mo.get("mimi_scales") or [1.0],
        nms_iou=_num(mo, "mimi_nms_iou", 0.35),
        nms_gap=_num(mo, "mimi_nms_gap", 18.0),
        pyramid=bool(mo.get("mimi_pyramid", False)),
        pyramid_scale=_num(mo, "mimi_pyramid_scale", 0.6),
        pyramid_threshold=(
            None if mo.get("mimi_pyramid_threshold") in (None, "")
            else _num(mo, "mimi_pyramid_threshold", 0.0)),
        pyramid_fallback=bool(mo.get("mimi_pyramid_fallback", False)),
        confirm_gap_ms=int(mo.get("mimi_confirm_gap_ms", 200) or 200),
        sprite_scale=float(mo.get("mimi_sprite_scale", 3.0) or 3.0),
        native_scale=float(mo.get("mimi_native_scale", 1.1) or 1.1),
        # 模板轮转: 每帧只扫一半模板帧 (省一半 matchTemplate 调用)
        scan_split=int(mo.get("mimi_scan_split", 2) or 1),
        stale_ms=int(mo.get("mimi_stale_ms", 120) or 0),
    )
    return det if det else None
