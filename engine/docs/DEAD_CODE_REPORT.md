# 死代码 / 废弃分支审计报告（Step 6 前置）

> 方法：对 `engine/` 全量 `.py`（排除 `.venv` / `build` / `dist` / `logs` / `__pycache__`，共 332 个文件）
> 按**字面量方法名** grep，并额外检查 `getattr(obj, "name")` 字符串引用。
> 结论只写**已确证**的项；推测项单列在文末「不建议直接删」里。

## 一、已确证：零引用的方法（可删，等你确认）

| # | 位置 | 行跨度 | 原用途 | 证据 |
|---|---|---|---|---|
| 1 | `engine/farm/loop.py` `_slow_slam` | 2022–2033 | 旧的"慢慢甩"动作（早期转向补丁） | 全仓仅 1 处命中＝定义本身；无 `getattr` 字符串引用 |
| 2 | `engine/combat/controller.py` `attack_box` | 1127–1136 | 早期"攻击框"几何计算 | 同上 |
| 3 | `engine/combat/controller.py` `nearest_in_range` | 1185–1190 | 早期"最近怪"选取（已被 `promote_in_range`/`target_snapshot` 取代） | 同上 |
| 4 | `engine/combat/controller.py` `approach_dir` | 1214–1225 | 早期"接近方向"计算 | 同上 |

删除收益：约 40 行；风险：低（无调用点、无字符串引用、无测试引用）。
删除方式（等你点头）：
```bash
git revert <delete-commit>     # 或 git checkout HEAD~1 -- <file>
```

## 二、已被新模块取代、但保留为**薄转发/别名**（不是死代码，勿删）

| 位置 | 现状 | 说明 |
|---|---|---|
| `FarmLoop._try_potion / _potion_while_paused / _survive_tick / _holds_block_potion` | 委托 `farm/potion.py PotionUnit` | Step 2b |
| `FarmLoop._ack_heal / _stop_safety` | 委托 `farm/input_guard.py InputGuard` | Step 2a |
| `FarmLoop._fight_hold / _clear_wait_ok` | 委托 `combat/hold_policy.py HoldPolicy` | Step 4a |
| `FarmLoop._face_gate` | 委托 `CombatController.face_gate` | Step 4b |
| `Navigator.penalties / _edge_fails / _dead_ladders / _bad_goals / _bad_until` | 指向 `nav/penalties.py PenaltyBook` 的**同引用**别名 | Step 5a；`find_route(penalties=...)` 仍读它 |
| `FarmLoop._direction_guard / _nav_can_move` | 调用 `core/action.guard_direction()` / `decide()` | Step 3a/3b |
| `FarmLoop._attack_gates / _attack_decision` | 出刀许可唯一入口 | Step 3c |

## 三、字段级审计：**不建议按启发式删除**

我做过一轮"只写不读"字段扫描，结论是**该启发式不可信**，原因是大量字段通过
`getattr(self, "字段名", 默认)` 读取（字符串形式），字面量扫描看不见。典型误报：

| 字段 | 启发式结论 | 真实情况 |
|---|---|---|
| `_face_settle_until` | 只写 | 被 `_nav_can_move`/探针以 `getattr(self,"_face_settle_until",0)` 读 |
| `_survive_hold_until` | 只写 | 被 `_attack_gates` 以 `getattr(...)` 读（Step 3c 起） |
| `_bad_until` / `_dead_ladders` | 只写 | 是 `PenaltyBook` 的**同引用别名**，读取发生在 `nav/penalties.py` |
| `_combat_hold_until` | 只写 | `nav.intent()` 以 `getattr` 读它填 `NavIntent.combat_hold` |

因此**本报告不提供"字段删除清单"**；要清理字段必须逐个走查（这是后续可选工作）。

## 四、确认仍在生效的历史兜底/降级路径（保留，不是废弃）

| 路径 | 位置 | 为什么保留 |
|---|---|---|
| 简易巡逻兜底 `degraded_until` | `nav/executor.py` `_fail_step` | 边反复失败时至少还在打怪，是运维兜底 |
| 本平台往返伪目标 `(-1, 本平台)` | `nav/executor.py` `_pick_goal` | 用户只画 1~2 个站桩点时的唯一兜底 |
| 盲打模式 `not attack_on_mob` | `farm/loop.py` `_do_attack` | 关掉"识别到怪才打"时用固定节拍 |
| `backend=msmf/dshow` 记忆 | `core/capture.py _api_order` | 采集卡自愈路径，V382/V383 已验证需要 |

## 五、第二轮扫描（重构后复扫，Step 6-2）

第一节的 4 个方法已在 Step 6-1（commit `80b4db5`）删除。重构后对三大文件再次复扫：

| 文件 | 方法数 | 仅在定义处出现（真死） |
|---|---|---|
| `farm/loop.py` | 82 | **无** |
| `combat/controller.py` | 56 | **无** |
| `nav/executor.py` | 48 | **无** |

**结论：当前不存在零引用的方法，Step 6 的死代码清理已完成。**

### 扫描口径的三次修正（重要，避免后人重犯）

| 版本 | 规则 | 误判原因 |
|---|---|---|
| v1 | 正则 `(?<![A-Za-z0-9_.])name\(` | 排除了 `self.`/`nav.` 前缀 → **在用的方法全被报成零引用**（差点误删 `_do_attack` 等） |
| v2 | 允许前缀但要求 `name(` | 漏掉**线程目标**（`threading.Thread(target=self._pot_loop)`）、**属性**（`nav.in_transition`）、**回调注入**（`clear_stand_fn=self._clear_stand_until`）→ 又误报 12 个 |
| **v3（采用）** | 标识符出现次数 ≥2 即算引用（定义 1 次 + 任何其它用法），并额外计入 `getattr(obj, "name")` 字符串 | 上面三类都不会漏 |

v3 抽查自证：`_pot_loop 4 次` / `_dot_loop 4 次` / `_attack_loop 6 次` / `_scan_worker 3 次` /
`in_transition 10 次` / `_guard_turn 4 次` / `_clear_stand_until 3 次` —— 全部在用。

## 六、下一步

1. `LoginFlow` + `LoginContext`（`_login_advance` 210 行，loop 最后一块大逻辑）
2. 可选：删除 `Navigator` 的 29 个一行委托（调用点直连 `plan.*`/`input.*`/`actions.*`，预计 −150 行；已做过 dry-run，映射表见 `ARCHITECTURE.md`）
3. 可选：`_do_attack` → `combat/attacker.py`；`_update_dot_locked` → `DotTracker.tick()`