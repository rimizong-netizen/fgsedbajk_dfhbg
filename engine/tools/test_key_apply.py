# -*- coding: utf-8 -*-
"""回归: 界面里设的 Buff/宠物 按键真的能生效

覆盖用户报的"设置好了似乎没生效"的两种真因:
 [1] 键名写法 (9 / a / f9 / ctrl) 注入层认不出 -> 静默失效      -> 归一化 + 明确提示
 [2] 勾选框/输入框没保存 -> 启动时读不到                          -> 勾选即落盘 + 启动即应用
"""
import io
import os
import shutil
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["KINGSMAN_DRY"] = "1"
os.environ["KINGSMAN_NO_CAPTURE"] = "1"

import queue   # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# ---------- 1) 键名归一化 ----------
print("=== 1) 键名归一化 (界面填 9/a/f9/ctrl 也能认) ===")
from core.keynames import normalize, validate     # noqa: E402

cases = [("9", "NUM9"), ("8", "NUM8"), ("0", "NUM0"), ("a", "A"),
         ("F9", "F9"), ("f9", "F9"), ("ctrl", "LEFT_CTRL"),
         ("space", "SPACE"), ("NUM1", "NUM1"), ("up", "UP")]
for raw, want in cases:
    chk(normalize(raw) == want, f"{raw!r} -> {normalize(raw)!r} (期望 {want})")
bad, okk, msg = validate("乱写的键")
chk(not okk and "认不出" in msg, f"认不出的键有明确提示: {msg[:36]}…")

# ---------- 2) 注入层: 未知键不再 KeyError ----------
print("=== 2) 注入层用归一化后的键, 未知键返回 False 而不是抛异常 ===")
from core.injector import Injector     # noqa: E402
inj = Injector()
from kmbox_universal import HidKey     # noqa: E402
k9 = inj._key("9")
chk(k9 == HidKey.NUM9, f"_key('9') == HidKey.NUM9 ({k9})")
chk(inj._key("乱写的键") is None, "未知键返回 None (不抛 KeyError)")
chk(inj.tap("乱写的键", 100) is False, "tap 未知键 -> False")
chk(inj.hold("9", 100) is True, "hold('9') 在演练模式下 -> True")

print("=== 2b) 动作名必须优先解析 (V198 的 regression: attack 认不出 -> 不攻击) ===")
import yaml as _yaml      # noqa: E402
_kb = _yaml.safe_load(io.open("config/keybinds.yaml", encoding="utf-8"))
_miss = [n for n in _kb if inj._key(n) is None]
chk(not _miss, f"keybinds 全部动作名可解析 (失败 {_miss})")
for _n in ("attack", "jump", "left", "right", "pickup", "hp_pot", "mp_pot", "pet"):
    chk(inj._key(_n) is not None and inj.tap(_n, 60) is True, f"{_n} 能解析并 tap 成功")
chk(inj.tap("9", 60) is True, "手填 9 仍可用")
chk(inj.tap("乱写", 60) is False, "认不出的键 -> False")

# ---------- 3) 界面: 勾选即落盘 + 启动即应用 ----------
print("=== 3) 勾选「自动加Buff」+ 填键 -> 落盘/被 _collect 读到 ===")
P = "config/farm.yaml"
bak = os.path.join(tempfile.gettempdir(), "farm_apply_test.yaml")
shutil.copy2(P, bak)
_before = yaml.safe_load(io.open(P, encoding="utf-8"))
try:
    from ui.app import KingsmanUI   # noqa: E402
    app = KingsmanUI(queue.Queue())
    app.root.withdraw()
    # 填键 (用户截图那样: 键1=9/300s, 键2=8/120s)
    app.buff_keys[0].set("9")
    app.buff_ivs[0].set("300")
    app.buff_keys[1].set("8")
    app.buff_ivs[1].set("120")
    # 勾上 (走真实回调 -> 应该立刻落盘)
    app.feat_vars["buff"].set(True)
    app._feat_toggled("buff")
    app.feat_vars["pet"].set(True)
    app._feat_toggled("pet")
    app.pet_key_var = getattr(app, "v_pet_key", None)
    app.v_pet_key.set("0")

    d = yaml.safe_load(io.open(P, encoding="utf-8"))
    chk(d["features"].get("buff") is True, f"落盘 features.buff={d['features'].get('buff')}")
    chk(d["features"].get("pet") is True, f"落盘 features.pet={d['features'].get('pet')}")
    chk((d.get("pet") or {}).get("enabled") is True,
        f"落盘 pet.enabled={(d.get('pet') or {}).get('enabled')}")

    cfg = app._collect()
    chk(cfg["features"]["buff"] is True, "启动时 _collect 读到 features.buff=True")
    slots = cfg["buff"]["slots"]
    chk(slots[0]["key"] == "9" and abs(float(slots[0]["interval_s"]) - 300) < 1e-9,
        f"键1={slots[0]['key']}/{slots[0]['interval_s']}")
    chk(slots[1]["key"] == "8" and abs(float(slots[1]["interval_s"]) - 120) < 1e-9,
        f"键2={slots[1]['key']}/{slots[1]['interval_s']}")
    chk(cfg["pet"]["key"] == "0", f"喂食键={cfg['pet']['key']}")

    # 启动时会 _persist_quick(cfg): 键位/间隔也必须落盘, 否则重开程序又变回空
    app._persist_quick(cfg)
    d2 = yaml.safe_load(io.open(P, encoding="utf-8"))
    _sl = (d2.get("buff") or {}).get("slots") or []
    _k0 = _sl[0].get("key") if _sl else None
    _k1 = _sl[1].get("key") if len(_sl) > 1 else None
    chk(_k0 == "9", f"启动应用后 buff.slots[0].key 落盘 = {_k0!r}")
    chk(_k1 == "8", f"buff.slots[1].key 落盘 = {_k1!r}")
    chk((d2.get("pet") or {}).get("key") == "0",
        f"pet.key 落盘 = {(d2.get('pet') or {}).get('key')!r}")

    warn = app._auto_key_warnings(cfg)
    print("   提示:", warn)
    chk(any("NUM9" in w for w in warn), "提示里说明 9 会按 NUM9 处理")
    chk(any("NUM8" in w for w in warn), "提示里说明 8 会按 NUM8 处理")

    # 未勾选时的提示 (用户真实遇到的情况)
    cfg2 = dict(cfg)
    cfg2["features"] = dict(cfg["features"], buff=False)
    w2 = app._auto_key_warnings(cfg2)
    chk(any("没勾" in w for w in w2), f"没勾时明确提示: {w2[0][:40]}…")
    app.root.destroy()
finally:
    shutil.move(bak, P)

print("=== 4) 恢复环境 (与自己改前的快照比对) ===")
d = yaml.safe_load(io.open(P, encoding="utf-8"))
chk(d["features"] == _before["features"], "测试后 features 已还原")
chk((d.get("buff") or {}).get("slots") == (_before.get("buff") or {}).get("slots"),
    "测试后 buff.slots 已还原")
chk((d.get("pet") or {}).get("enabled") == (_before.get("pet") or {}).get("enabled"),
    "测试后 pet.enabled 已还原")

print(f"\nKEY-APPLY TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)