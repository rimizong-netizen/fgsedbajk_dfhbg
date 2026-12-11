# 重构计划与接口设计（主循环 / 战斗控制 / 路线寻路 解耦）

> 状态：Step 1 → 5a 已落地（每步零行为变化、可单独 revert）；Step 3c / 5b / 5c / 6 待做。
> 本文档是**接口契约**，改代码时以本文档为准；任何偏离要先改这里。

## 0. 起点量测（重构前）

| 文件 | 行数 | 方法数 |
|---|---|---|
| `engine/farm/loop.py` | 3228 | 75 |
| `engine/combat/controller.py` | 1247 | 57 |
| `engine/nav/executor.py` | 1892 | 45 |

耦合计数：`loop→nav` 20 处、`loop→combat` 55 处、`nav→loop` 5 处、`combat→loop` 0 处。

## 1. 目标模块边界

```
engine/
  core/
    action.py         ActionDecision / decide() / guard_direction()      ← 唯一裁决口径
    pause.py          PauseHolders（未动）
  farm/
    loop.py           FarmLoop：帧分发 → 各模块 tick → 调 arbiter → 串行下发
    potion.py         PotionUnit   : try_potion / while_paused / survive_tick / holds_block_potion / snapshot
    input_guard.py    InputGuard   : heal / stop_safety / snapshot
    dot_track.py      DotTracker   :（待建）黄点抗丢/抗跳/平台归属
    reconnect.py      ReconnectUnit:（待建）掉线检测 + 自动登录
  combat/
    controller.py     CombatController：目标状态机 + face_gate
    hold_policy.py    HoldPolicy   : fight_hold / clear_wait_ok / reset_clear / snapshot
    turn_context.py   TurnContext  : face_gate 的注入依赖
    intent.py         CombatIntent
  nav/
    executor.py       Navigator：动作调度（tick 与 _exec_*）
    plan.py           RoutePlanner（待建）：选点 / 寻路 / 重规划 / 失败升级
    penalties.py      PenaltyBook  : 边惩罚 / 失败计数 / 衰减 / 带期限拉黑 / 死梯
    intent.py         NavIntent
    actions/          walk.py jump.py drop.py climb.py（待建）
```

## 2. 接口契约

### 2.1 NavIntent（`nav/intent.py`，frozen dataclass）
| 字段 | 语义 |
|---|---|
| `state` | IDLE/WALK/LADDER/JUMP/DROP/PORTAL/TELEPORT |
| `phase` | TO_X/ACT/EDGE/CLIMB/WAIT |
| `in_transition` | 正在跨平台动作 |
| `mid_air` | 预期离地（`_air`，含地面边缘/起跳宽限） |
| `airborne` | **真的**离地（仅 JUMP/DROP 且非地面边缘） |
| `on_ladder` | 已挂上梯子（`_climb_mounted`） |
| `ground_edge` | 仍在地面的边缘段 |
| `edge_critical` | 下跳关键瞬间 |
| `last_dir` | 最后一次真的按出去的方向 |
| `paused` | 外部注入的暂停提示 |
| `combat_hold` | 停步打窗口是否生效 |
| `clear_before_action` | 本步开始前是否要求先清怪 |

### 2.2 CombatIntent（`combat/intent.py`，frozen dataclass）
| 字段 | 语义 |
|---|---|
| `target_status` | locked/missing/acquiring/searching |
| `has_target` / `can_attack` | 是否有目标 / 当前可否出刀 |
| `desired_face` / `face_ready` | 期望朝向 / 转身是否已生效 |
| `wants_hold` / `hold_reason` | 请求停步打及其原因 |
| `suppress_attack` | 过渡协同/爬梯受击抑制 |
| `unreachable` | 目标纵向不可达 |
| `turn_guard_active` | 刚转身，方向键仍要拦 |
| `owns_movement` / `route_first_attack` | 战斗是否持有移动权 / 路线优先 |

### 2.3 ActionDecision（`core/action.py`）
| 字段 | 语义 |
|---|---|
| `move_owner` | `nav` / `combat` / `none` |
| `allow_move` | 本帧是否放行导航移动 |
| `allow_turn` | 是否允许转身 |
| `allow_attack` | 是否允许出刀 |
| `guard_direction` | 是否拦方向键（`guard_direction()` 单一实现） |
| `why` | 裁决原因（日志一行） |

### 2.4 决策表（first-hit wins，顺序即语义）
| # | 条件 | 结论 |
|---|---|---|
| 1 | `paused`（门禁/掉线/用户） | `none`，全禁（保命喝药走 PotionUnit 白名单） |
| 2 | `state==LADDER` / `airborne` / `edge_critical` | `nav`，`allow_move=1`，禁转身禁出刀 |
| 3 | `turn_guard_active` 或 `wants_hold` | `combat`，`allow_move=0`，拦方向键 |
| 4 | `route_first_attack` 或 `not owns_movement` | `nav`，放行 |
| 5 | `ground_edge` | `nav`，放行 |
| 6 | 其它 | `combat_owns_movement`（冻结导航） |

> 行 2/3/4/5/6 与旧 `_nav_can_move()` 逐条等价（`NavIntent.airborne` 就是为此加入）；
> 行 3 同时覆盖旧 `_direction_guard()` 的 turn_guard 与 stand_until 两源。

## 3. 迁移台账（每步可单独 revert）

| Step | commit | 内容 | 行为 |
|---|---|---|---|
| 1 | `f74f3ca` | intent 快照 + `ActionDecision`/`decide()`；loop 20 处 nav 私有读取清零 | 不变 |
| 2a | `a6043ed` | `farm/input_guard.py` InputGuard | 不变 |
| 2b | `e2bfdf6` | `farm/potion.py` PotionUnit + 删除遗留重复函数体 | 不变 |
| 3’ | `307782c` | 仲裁探针 `[arbiter]`（`route.arbiter_trace`，默认开） | 只加日志 |
| 4a | `545cd45` | `combat/hold_policy.py` HoldPolicy | 不变 |
| 4b | `ce99012` | `CombatController.face_gate` + `combat/turn_context.py` | 不变 |
| 3a | `ba0db20` | `core/action.guard_direction()` 单一口径 | 不变 |
| 3b | `a99dca6` | 移动权归属并入 `decide()`（`allow_move`） | 不变 |
| 5a | `1655eea` | `nav/penalties.py` PenaltyBook（记账层剥离） | 不变 |

后续已落地（同一台账，按时间顺序）：

| Step | commit | 内容 | 行为 |
|---|---|---|---|
| 3c | `0892b8d` | `_attack_gates()`/`_attack_decision()`；`decide().allow_attack` 唯一推导；`NavIntent.attack_forbidden`；`wants_hold` 由 `HoldPolicy.fight_until` 回填 | 不变 |
| 5b-1 | `bbca5d5` | `nav/plan.py` 纯逻辑：`candidate_order`/`far_edge_x`/`has_exit` | 不变 |
| 2c-1 | `2ba6407` | `farm/dot_track.py assign_platform()`（x-in/x-out 分层 + 同档 ≤2px 滞后） | 不变 |
| 2c-2 | `7035cbe` | `farm/dot_track.py MotionLock`（按方向不动→静态干扰拉黑候选桶 3s） | 不变 |
| 6-1 | `80b4db5` | 删除 4 个零引用方法（`_slow_slam`/`attack_box`/`nearest_in_range`/`approach_dir`） | 纯删除 |

已全部完成（2026-12-11，均经 10 分钟实机实测 PASS）：
| Step | 内容 | 落地版本 |
|---|---|---|
| 5b-2 | `nav/plan.py` RoutePlanner：`pick_goal`/`replan`/`step_arrived`/`replan_edge`/`fail_step`/`stuck`/`begin_step`/`next_step`/`finish_goal`/`on_step_plat` | V410 / V411 / V412 |
| 5c | `nav/actions/{walk,jump,drop,climb}.py` 四个动作状态机（+ `nav/input.py` 注入原语） | V413 / V414 / V415 |
| 2c-3 | `farm/dot_track.py`：`pick_dot`/`update_dot(_locked)`/`fresh_route_dot(_locked)`/`note_dot_motion`/`dot_loop` + `assign_platform` | V406 / V420 |
| 2d | `farm/reconnect.py`（`tick`=三层检测、`conn_btn_here`、`find_connect_btn`）+ `farm/login_flow.py`（`click_precise`/`click_verified`/`login_advance`/`click_confirm`/`changed`） | V407 / V408 / V409 |
| 11 | `combat/attacker.py`（`do_attack`/`attack_target`/`combat_hold`/`aoe_due`/`attack_decide`）+ `combat/gates.py` + `combat/face.py` | V416 / V418 |

> ⚠ 推送状态：以上 `cdbc981` 之后的 commit 因本机代理对 github.com 的 TLS 握手失败而**仅存在于本地**，
> 恢复通道后需补推（`local` 与 `remote` 差异以 `git log origin/main..HEAD` 为准）。

## 4. 约束与保证

1. **单线程串行注入**：所有键鼠仍只经 `Primitives`（`_lk` RLock）；战斗转身用
   `walk_tap(..., force=True)`；`decide()` 只在主循环线程算一次，攻击线程只读结论。
2. **配置向后兼容**：`engine/config/farm.yaml` 字段语义不改；新参数一律
   `cfg.get(key, 默认值)`（如 `route.arbiter_trace`、`capture.reopen_wait_s` 等）。
   F5 保存 / F1 重启链路不触碰。
3. **零行为变化**：每步只搬位置不换逻辑；发现等价性风险（如 `mid_air` vs `airborne`）
   必须先修正到逐条等价再提交，并在本文档记录。

## 5. 验证方式（由用户起机、贴日志）

| 日志 | 期望 |
|---|---|
| `[arbiter] move=… turn=… atk=… guard=… why=…` | `guard=1` 仅出现在「转身后 0.35s 内 / 停步打窗口 / 暂停期间」 |
| `[nav] 边(…) 失败n次 -> 惩罚+…` / `边惩罚衰减: a -> b 条` | 数字与时机与重构前一致 |
| `[nav] 目标#i 拉黑到期 -> 重新纳入巡逻` | 拉黑仍带期限 |
| `[pot]` / `[survive]` | 喝药与保命窗口文案不变 |
| `[safety] 停机止损(…)` / `[farm] 连续 N 次 ACK 失败(…) -> 自救` | 自救不停机 |

发现偏差时：先 `git revert <该步 commit>` 回到上一个可运行点，再单点修。

## 6. 回滚

每一步都是独立 commit，回滚即：

```bash
git revert 1655eea   # Step5a 记账层
git revert a99dca6   # Step3b 移动权
git revert ba0db20   # Step3a 方向拦截
git revert ce99012   # Step4b 转身门控
git revert 545cd45   # Step4a 停步打/清怪
git revert 307782c   # 探针
git revert e2bfdf6   # PotionUnit
git revert a6043ed   # InputGuard
git revert f74f3ca   # intent/decide
```