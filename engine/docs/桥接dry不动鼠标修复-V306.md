# `[umb] (dry)` 不动鼠标 —— 排查与修复（V306）

## 一、根因（两处，都是"接线断了"）

### A) 挂机路径：`loop.py` 还在 import 已删除的模块
```
farm/loop.py:1088   from farm.minigame_service import InjectorPointer as _IP
                    self.um_bridge.pointer = _IP(self.inj)
                    except Exception: pass          ← 异常被吞掉
farm/minigame_service.py → **V304 已删除**（本地测谎整套移除）
```
→ 每次执行到这里 `ImportError` 被 `except: pass` 吃掉 → `self.um_bridge.pointer` 永远是 `None`
→ `farm/um_bridge.py:252` 的 `if self.dry or self.pointer is None:` 恒真 → **所有 move 都走 dry 分支**

### B) 界面路径：`▶ UM 桥接` 从来就没接 KMBOX
```
ui/pages_mini.py:100   self._umb = UmBridgeServer(ub, log=..., holds=None, panel_box=...)
                       ↑ 既没传 pointer，也没传 holds
```
→ 同样恒走 dry；而且接管时**不会暂停挂机**（holds=None），两套动作还会打架

### 触发条件汇总（`dry` 分支的全部入口）
| 条件 | 位置 | 你遇到的是哪个 |
|---|---|---|
| `um_bridge.dry: true`（配置） | `um_bridge.py:36` | 否（默认 false） |
| `pointer is None`（未接入 KMBOX） | `um_bridge.py:252/268/288/299` | **是（A 和 B 都是这个）** |
| 注入器自身 `dry`（`KINGSMAN_DRY=1`） | `core/injector.py:_dry_ok` | 否（你是正常启动） |

> 注意：`[umb] dry 时每 20 次只打一行` 的节流让这个问题看起来"偶发"，其实是 100% 空跑。

## 二、修复内容（最小改动）

| 文件 | 改动 |
|---|---|
| `farm/um_bridge.py` | **新增 `InjectorPointer`**（自包含，不再依赖已删模块）：`absolute_frame→abs_snap`、`move_frame→move_rel`、`click_at/click_here`、`mouse_down/up`、`release_all`；新增 `_skip_dry()` 统一判定 + `dry_drops` 计数；`start()` 打一行执行端状态（`Injector(live)` / `⚠ 未接入 KMBOX` / `演练模式 dry=True`） |
| `farm/loop.py:1082-1086` | 改为 `from farm.um_bridge import InjectorPointer, UmBridgeServer`，**直接传 `pointer=InjectorPointer(self.inj)`**，删掉那段吞异常的 try/except |
| `ui/pages_mini.py` | 启动时**优先复用挂机会话的 Injector**（`session.loop.inj`，不会开第二条 KMBOX 连接）；没有则自建 `Injector()` 并 `connect()`，连不上明确提示；顺手把 `holds` 传进去（接管时暂停挂机）；停止时关闭自建连接；状态行新增「执行端 Injector(live) / 已跳过 N」 |
| `tools/test_umb_pointer.py`（新增） | 15 项回归：指针映射、live 真执行、无 pointer 明确 dry、静态检查不再引用已删模块 |

**没有改动**：坐标系换算（`to_screen` 仍用 `panel_box`）、`start/end` 接管语义、`ping` ACK 格式、KB 侧任何代码。

## 三、坐标与动作核对（你要求的第 3 点）

| 项 | 现状 |
|---|---|
| 绝对 vs 相对 | `move_px` → **绝对坐标**：`panel_box` 把面板坐标换算成整屏 → `injector.abs_snap(x,y)`（KMBOX 绝对移动）；`abs_snap` 失败才退 `move_rel` |
| 坐标归一化 | `to_screen()`：`screen = panel_origin + panel_xy × (panel_size / msg_size)`，`panel_box=[0,0,0,0]` 时按 1:1 直传（此时等于用 UM 给的坐标直接绝对定位） |
| 左右键按下/抬起 | `mouse_down`/`mouse_up` → `injector.mouse_down/mouse_up`；**Injector 没有这两个方法**，因此退化实现：down = `click_here`（KMBOX 侧一次短点击）、up = `release_all()`；`click` → `injector.click_at` |
| `override` / `paused` 会不会拦 | **不会**：`farm/um_bridge.py` 里**没有任何** `paused/override` 判断（已 grep 确认）；`core/injector.py` 也**不读** `core/pause.py` 的 holds；挂机的暂停只作用于 `Primitives`/主循环。桥接是**绕过门禁直连 Injector** 的，所以不存在被拦的情况。 |
| 唯一会让它"空转"的注入器开关 | `KINGSMAN_DRY=1`（`Injector._dry_ok`）→ 启动日志里会出现 `[inject] 演练模式 (KINGSMAN_DRY=1)`，正常启动不会有 |

## 四、验证

**回归测试**（`tools/test_umb_pointer.py`，全部 PASS）
```
① InjectorPointer: absolute_frame→abs_snap(124,45) / click_at / release_all / describe=Injector(live)
② live 模式: 启动日志「执行端: Injector(live)（实时下发）」；move_px 真的调用 abs_snap(400,250)；
   click 真的调用 click_at；dry_drops=0
③ 无 pointer: 启动日志「⚠ 执行端: 未接入 KMBOX…」；日志给出 (dry) … 原因=pointer=None；
   dry_drops=1
④ 静态检查: farm/loop.py 与 ui/pages_mini.py 均不再引用 minigame_service，且都有 KMBOX 接线
```
**全套**：91 个测试全绿 · lint `undefined name 0`
**构建**：`V306 SHA256 003ADF8C002DFCA9`，DRY `alive=True`、无 `startup_error`

## 五、你现在怎么用（两种场景都行）

**场景 1：挂机中顺便打测谎**
- 挂机启动时日志应出现：`[umb] 执行端: Injector(live)（实时下发）`
- 再不会出现 `(dry)`；UM 接管时 `移动 N` 增长即真实移动

**场景 2：只开测谎（不挂机）**
- 点「UM 桥接」→「▶ UM 桥接」，日志会显示：
  - 复用/新建成功：`桥接执行端已连接 KMBOX（独立连接）` + `执行端: Injector(live)`
  - 连不上：`⚠ KMBOX 连接失败：桥接只能演练（不动鼠标）` —— 这时先检查 `config/device.yaml` 的 `kmbox.ip/port` 和「挂机状态监视」里的 KMBOX 连接

**判读表**
| 日志 | 含义 |
|---|---|
| `执行端: Injector(live)` | 真下发，鼠标会动 |
| `执行端: **演练模式 dry=True**` | `um_bridge.dry: true`，改成 false |
| `⚠ 执行端: 未接入 KMBOX` | 既没挂机会话也没连上 KMBOX |
| `(dry) … 原因=pointer=None` | 上面那条的后果（已计数 `dry_drops`） |
| `[inject] 演练模式 (KINGSMAN_DRY=1)` | 环境变量还在，去掉它重启 |