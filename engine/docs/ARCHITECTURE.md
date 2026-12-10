# 架构快照（重构进行中，Step 1 → 5b-6 已完成）

> 生成时间：2026-12-10 21:1x（本地 commit `757a1d8` 之后）
> 口径：行数统一按 `python splitlines()` 统计。
> 状态：**未跑功能测试**（按用户要求）；验证手段=编译检查 + import 冒烟 + 结构 grep。

## 1. 模块地图（V384 最终快照）

```
engine/
  core/
    action.py            93    ActionDecision / decide()（6 行决策表）/ guard_direction()
    pause.py             61    PauseHolders（未动）
  farm/
    loop.py            2715    FarmLoop：帧分发 → 各模块 tick → 仲裁 → 串行下发
    potion.py           153    PotionUnit      try_potion / while_paused / survive_tick / snapshot
    input_guard.py       91    InputGuard      heal / stop_safety / snapshot
    dot_track.py        269    assign_platform / pick_candidate / MotionLock / update_dot_locked / fresh_route_dot
    reconnect.py        126    ReconnectDetector（层0~3）/ conn_btn_here / find_connect_btn
    login_flow.py       267    click_verified / click_confirm / login_advance（五阶段登录流程）
  combat/
    controller.py      1365    CombatController  目标状态机 + face_gate + intent()
    attacker.py         225    do_attack / attack_target / combat_hold / aoe_due（出刀执行器）
    hold_policy.py      128    HoldPolicy    fight_hold / clear_wait_ok / reset_clear
    turn_context.py      22    TurnContext   face_gate 注入依赖
    intent.py            25    CombatIntent
  nav/
    executor.py         721    Navigator：tick 调度 + 只读意图 + 注入 setter + 29 个一行委托
    plan.py             450    13 个规划函数（选点/规划/收步/判定）
    input.py             85    7 个方向注入函数
    penalties.py        108    PenaltyBook
    intent.py            30    NavIntent
    actions/
      walk.py           116    exec_walk
      jump.py           146    exec_jump
      climb.py          560    exec_ladder + 5 个爬梯辅助
      drop.py           196    exec_drop
      edge.py            67    exec_action_edge（传送门/瞬移通用）
      portal.py          15    exec_portal
      teleport.py        13    exec_teleport
```

三块头部文件（Python 口径）：
| 文件 | 起点 | V384 | 变化 |
|---|---|---|---|
| `nav/executor.py` | 1925 | **721** | **−1204（−63%）** |
| `farm/loop.py` | 3228 | **2715** | **−513（−16%）** |
| `combat/controller.py` | 1247 | 1365 | +118（收进 `face_gate` + `intent()`，删 3 死方法后） |

外移代码落点合计 ≈ **2269 行**：
`nav/actions 1113` · `nav/plan 450` · `farm/dot_track 269` · `farm/login_flow 267` · `combat/attacker 225`
`farm/potion 153` · `combat/hold_policy 128` · `farm/reconnect 126` · `nav/penalties 108` · `core/action 93`
`farm/input_guard 91` · `nav/input 85` · intents 55 · `combat/turn_context 22`

## 2. 单向数据流（已实现）

```
Navigator.intent()      ─┐
CombatController.intent()─┼→ core.action.decide() ─→ ActionDecision
输入层 PauseHolders      ─┘                        (move_owner/allow_move/
                                                    allow_turn/allow_attack/
                                                    guard_direction/why)
```

四个开关各只有一份口径（重构目标 2 已达成）：
| 开关 | 唯一来源 | 原散落点 |
|---|---|---|
| 移动控制权 | `decide().allow_move` | `_nav_can_move()` 内 7 个条件 |
| 方向键拦截 | `decide().guard_direction` ← `guard_direction()` | `_direction_guard()` 内 2 来源 |
| 能否出刀 | `decide().allow_attack` | `_do_attack()` 顶部 4 个早期出口 |
| 能否转身 | `decide().allow_turn` | `_face_gate()` + `route_first_attack` 判断 |

## 3. `Navigator` 现状（721 行 / 48 方法）

- **调度**：`tick()`、`__init__`
- **只读意图**：`intent() / mid_air / airborne / drop_critical / ground_edge_move / in_transition / clear_before_action / action_point_x`
- **外部注入**：`set_paused_hint / set_combat_hold / set_combat_suppress`
- **战斗反馈**：`note_damage / note_attack / _recent_hit / combat_suppressed`
- **28 个一行委托**：28 个方法体已迁出（`plan.*` 13、`input.*` 7、`actions.*` 8）
  > 后续可选清理：把这些调用点直接改为 `plan.xxx(nav, ...)`，删掉委托（预计再 −120 行）

## 4. `FarmLoop` 现状（2715 行 / 79 方法）

已外移（八类）：喝药/保命 → `PotionUnit`；注入自救 → `InputGuard`；停步打+清怪 → `HoldPolicy`；
转身门控 → `CombatController.face_gate`；黄点（归属/候选/静态干扰/更新）→ `DotTracker`；
掉线检测+登录流程 → `ReconnectDetector`+`login_flow`；记账 → `PenaltyBook`；出刀执行 → `combat/attacker`；
决策 → `core/action.decide()`。

仍在 loop（按 ARchitecture 视角属"调度/观测"）：
| 块 | 约行数 | 说明 |
|---|---|---|
| 6 个辅助线程（拾取/buff/宠物/掉线/喝药/攻击）+ `_watchdog` | ~200 | 可选再拆 `farm/aux_threads.py` |
| 状态行 `_status` / `_cf_log` / `_mobs_alive` / 血蓝读取 | ~200 | 观测与感知支撑 |
| `run()` 调度 + 路线装配 + 门禁 + 校准 | 其余 | **本应留在 loop 的纯调度** |

## 5. 约束落实情况

| 约束 | 落实 |
|---|---|
| 单线程串行注入 | 所有键鼠仍只经 `Primitives`（`_lk` RLock）；`decide()` 只在主循环线程算一次；攻击线程只读结论；`walk_tap(..., force=True)` 仍是唯一“战斗抢方向”入口 |
| 配置向后兼容 | `farm.yaml` 字段语义未改；新参数一律 `cfg.get(k, 默认值)`（`route.arbiter_trace` 等）；F5/F1 链路未触碰 |
| 每步可回滚 | 每步独立 commit，逐条 `git revert`（见 REFACTOR_PLAN.md 台账） |

## 6. 验证记录（本轮可复现）

```bash
# 1) 编译
python -c "import py_compile,glob; [py_compile.compile(p,doraise=True) for p in glob.glob('nav/**/*.py',recursive=True)+glob.glob('farm/*.py')+glob.glob('combat/*.py')+['core/action.py']]"
# 2) import 冒烟（21 模块）
python -c "import sys;sys.path.insert(0,'.');import importlib;[importlib.import_module(m) for m in ['nav.plan','nav.input','nav.executor','nav.actions.walk','nav.actions.jump','nav.actions.drop','nav.actions.climb','nav.actions.edge','nav.actions.portal','nav.actions.teleport','nav.penalties','nav.intent','farm.loop','combat.controller','farm.dot_track','farm.reconnect','farm.potion','farm.input_guard','combat.hold_policy','combat.turn_context','combat.intent','core.action']];print('OK')"
```
最近一次结果：**21/21 import OK**（commit `757a1d8` 后）。

## 7. 走查中修掉的真实缺陷（记录，避免复发）

| # | 缺陷 | 影响 | 修法 |
|---|---|---|---|
| 1 | `VideoCapture(0, api, params)` 三参数 | OpenCV 5.0 不支持 → 采集卡完全打不开（已由 V382 修） | 回到 2 参数 + 严格属性顺序 |
| 2 | `_face_settle_until` 等字段被 `getattr(self,"名字")` 读 | 启发式“只写不读”审计全误报 | 审计结论只认方法级证据 |
| 3 | 连续抽取相邻方法把委托“吞”进下一个方法体 | `_exec_action_edge` 消失 → 运行期 AttributeError | 一次只抽一个 + 抽后核验全部委托 |
| 4 | 自动抽取保留了参数类型注解 | 生成 `reason: str` 实参 → 语法错 | 实参去注解 |
| 5 | 动作模块漏导入相位常量 `TO_X/ACT/WAIT/EDGE/CLIMB` | 编译/import 都过，**跑到才 NameError** | 扫函数体引用的相位常量并补齐，21 模块 import 冒烟 |

## 8. 待做清单（下一阶段）

1. **Step 2d-2b**：`LoginFlow` + `LoginContext`（把 `_login_advance` 210 行搬出 loop）
2. **Step 3d**：删除 28 个一行委托（调用点直接走 `plan.*` / `input.*` / `actions.*`）
3. **Step 1b**：`_do_attack` 主体 → `combat/attacker.py`；`_update_dot_locked` → `DotTracker.tick()`
4. **Step 6-2**：第二轮死代码扫描（用“允许 `self.` 前缀”的正确正则）
5. **构建与补推**：V384 出包 + 补推当前 18 个 commit（GitHub 通道恢复后）