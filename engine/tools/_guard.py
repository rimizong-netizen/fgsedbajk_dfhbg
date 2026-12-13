# -*- coding: utf-8 -*-
"""用户数据快照守卫 —— 任何会实例化 UI / 跑挂机逻辑的测试都必须先 install()。

背景（血的教训, 两次都真出过事故）:
  1. 一次冒烟测试断言失败 -> 收尾清理没执行 -> 用户的 farm.yaml 被留成 smoke_preset、
     routes/猪的海岸.json 被覆盖成冒烟数据 -> 实机挂机"原地不动"。
  2. 更糟的: 本守卫自己上一版 **删了用户的路线** —— 快照时 copytree 中途失败被
     `except: pass` 静默吞掉 -> 快照残缺; 还原时先 rmtree(现场) 再拷回残缺内容
     -> routes/ 下 37 个文件没了 (靠 git 才恢复)。

所以这一版的设计原则是 **"宁可不保护, 也绝不破坏"**:
  - install(): 任一项快照失败 -> 打印 + 整个守卫作废(_snap=None), 恢复时什么都不做;
    快照成功后还会核对文件数, 对不上同样作废 (防"拷了一半"的残缺快照)。
  - restore(): 先把快照完整拷到临时目录, **拷成功才动现场**; 现场改名成 .bak 而不是
    删除; 新目录就位失败就把 .bak 改回来。任何一步失败 -> 现场原样不动。
"""
import atexit
import os
import shutil
import tempfile

# 会被 UI/挂机逻辑写到的用户数据（其余都是源码，不用管）
_ITEMS = (
    "config",
    "routes",
    os.path.join("vision", "templates", "minimap_gate.png"),
    os.path.join("vision", "templates", "player"),
    # 2026-10-24 审查修 P1-9: 这些也是 UI/挂机/工具会写的用户数据, 以前漏了
    os.path.join("vision", "templates", "disconnect.png"),
    os.path.join("vision", "templates", "reconnect_connect.png"),
    os.path.join("mob", "_frames"),
)

_snap = None
_root = "."


def _count(path):
    """路径下的文件数 (文件本身=1; 目录=递归)"""
    if os.path.isfile(path):
        return 1
    n = 0
    for _r, _d, files in os.walk(path):
        n += len(files)
    return n


def _rm(path):
    """删路径(文件或目录)。注意 shutil.rmtree 只认目录, 对文件会静默失败 -> 留残渣"""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)
    except Exception:  # noqa: BLE001
        pass


def install(root=".") -> bool:
    """快照用户数据并在进程退出时还原。返回 False = 快照不可靠(守卫作废)。

    2026-10-24 审查修 P1-9: 以前失败只打印就 return, 测试照常跑 -> 直接改真实
    config/routes/模板。现在调用方必须检查返回值并**拒绝运行**。
    """
    # 自动化隔离: 默认不许改写用户怪物库的 _selected.json
    # (2026-11-20: 测试跑过之后把 Desktop\images\_selected.json 改成了 ['红蜗牛'])
    os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")
    global _snap, _root
    if _snap is not None:
        return True
    _root = root
    snap = tempfile.mkdtemp(prefix="kingsman_guard_")
    for rel in _ITEMS:
        src = os.path.join(root, rel)
        dst = os.path.join(snap, rel)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
                if _count(dst) != _count(src):      # 拷了一半 (文件被占用/锁)
                    raise IOError(f"快照不完整: {rel} {_count(dst)}/{_count(src)}")
            elif os.path.isfile(src):
                shutil.copy2(src, dst)
        except Exception as e:                      # noqa: BLE001
            print(f"[guard] 快照 {rel} 失败: {type(e).__name__}: {e} "
                  f"-> 守卫作废(不注册还原, 绝不拿残缺快照覆盖现场)")
            shutil.rmtree(snap, ignore_errors=True)
            return False
    _snap = snap
    atexit.register(restore)
    print(f"[guard] 用户数据已快照 (退出时还原): {', '.join(_ITEMS)}")
    return True


def restore() -> None:
    """还原快照 (atexit 自动调用)。

    顺序保证安全: 快照 -> 临时目录(失败=现场不动) -> 现场改名 .bak -> 新就位
    -> 删 .bak; 中途失败会把 .bak 改回来。绝不出现"现场删了、新的还没拷好"。
    """
    global _snap
    if _snap is None:
        return
    # ★ 用户新保存的路线绝不覆盖（config/routes_new 现场版优先）
    _live_keep = None
    try:
        _rn = os.path.join(_root, "config", "routes_new")
        if os.path.isdir(_rn):
            _live_keep = tempfile.mkdtemp(prefix="guard_routes_new_")
            for fn in os.listdir(_rn):
                p = os.path.join(_rn, fn)
                if os.path.isfile(p):
                    shutil.copy2(p, os.path.join(_live_keep, fn))
            print(f"[guard] 保留现场 routes_new: {len(os.listdir(_live_keep))} 个文件"
                  f"（不会被还原覆盖）")
    except Exception as e:                          # noqa: BLE001
        _live_keep = None
        print(f"[guard] routes_new 保护失败（将按快照还原）: {type(e).__name__}: {e}")

    for rel in _ITEMS:
        src = os.path.join(_snap, rel)
        dst = os.path.join(_root, rel)
        tmp = dst + ".guard_tmp"
        bak = dst + ".guard_bak"
        if not os.path.exists(src):
            continue                                # 快照里本来就没有这项
        try:
            _rm(tmp)
            _rm(bak)
            if os.path.isdir(src):
                shutil.copytree(src, tmp)           # 1) 先完整拷出来 —— 失败=现场不动
            elif os.path.isfile(src):
                shutil.copy2(src, tmp)
            else:
                continue
            if os.path.exists(dst):
                os.rename(dst, bak)                 # 2) 现场挪开 (不是删除)
            os.rename(tmp, dst)                     # 3) 新的就位 (同盘=原子)
            _rm(bak)
        except Exception as e:                      # noqa: BLE001
            print(f"[guard] 还原 {rel} 中止: {type(e).__name__}: {e} -> 现场保持原样")
            if not os.path.exists(dst) and os.path.exists(bak):
                try:
                    os.rename(bak, dst)             # 尽力把现场改回去
                except Exception:  # noqa: BLE001
                    pass
            _rm(tmp)
    # ★ 把现场 routes_new 合并回去（快照里有、现场没有的也补上；现场版优先）
    if _live_keep:
        try:
            _rn = os.path.join(_root, "config", "routes_new")
            os.makedirs(_rn, exist_ok=True)
            _snap_rn = os.path.join(_snap, "config", "routes_new") if _snap else ""
            if _snap_rn and os.path.isdir(_snap_rn):
                for fn in os.listdir(_snap_rn):
                    t = os.path.join(_rn, fn)
                    if not os.path.exists(t):
                        shutil.copy2(os.path.join(_snap_rn, fn), t)
            for fn in os.listdir(_live_keep):
                shutil.copy2(os.path.join(_live_keep, fn), os.path.join(_rn, fn))
            shutil.rmtree(_live_keep, ignore_errors=True)
            print(f"[guard] routes_new 已保留/合并: {len(os.listdir(_rn))} 个文件")
        except Exception as e:                      # noqa: BLE001
            print(f"[guard] routes_new 合并失败: {type(e).__name__}: {e}")

    shutil.rmtree(_snap, ignore_errors=True)
    _snap = None
    print("[guard] 用户数据已还原")


if __name__ == "__main__":
    install()
    print("guard self-test: snapshot ok -> 退出时还原")
