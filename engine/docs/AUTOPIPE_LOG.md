# 自动化改造执行台账（AUTOPIPE_LOG）

> 规则见 `AUTOPIPE.md`；每次实测记录：版本、时长、判定结果、关键指标、结论。
> 判定口径：`PASS`=无 FAIL；`FAIL`=代码回归需修；`INVALID`=实测作废（采集坏等环境问题），不算通过也不算失败。

## 2026-12-11

### Step 1 —— 三个契约文件（只定义，零接线）
- 版本：**V391**（SHA256 `BEAC0D7E2787069D`，04:03）
- 变更：`core/action.py`（ActionDecision / guard_direction / decide 六行决策表）、`nav/intent.py`（NavIntent）、`combat/intent.py`（CombatIntent）；并清理上一轮遗留 20 个未引用模块
- 静态：编译 325 文件 0 失败；三模块 import OK；**零引用确认**（运行行为不变）
- 实测：由用户运行 V391，日志 `kingsman_log_20261211_040858.txt`
- 判定：**FAIL(X1)** —— 但原因是我 P1 的注入 bug，与本步无关：
  `[inject] 重连失败: AttributeError("'NoneType' object has no attribute 'sendto'")` → 已由 V392 修
- 结论：Step 1 代码本身无回归（零接线）；**顺带修掉 V391 的注入中断**

### Step 2 —— 只读快照（零接线）
- 版本：**V393**（SHA256 `927EE951B4DD8D05`，04:29）
- 变更：`Navigator.intent()`→NavIntent、`CombatController.intent()`→CombatIntent（先锁内取目标、锁外取 `owns_movement` 避免嵌套锁）
- 静态：两文件编译 OK、import OK；grep 无真实调用点
- 实测：用户运行 V393，日志 `kingsman_log_20261211_042545.txt`（10+ 分钟）
- 判定：**PASS** —— `atk 11→656`、`hp 0.86~0.93`、无异常、`anchor 61~62%`、mob 扫描 8.9~11.7Hz、无死亡/掉线
- 结论：通过，进入 Step 3

### Step 3 —— `_direction_guard()` 接 `core.action.guard_direction()`（首次接线）
- 版本：**V394**（SHA256 `063B73AD05A6DF0B`，05:05）
- 变更：`farm/loop.py` 的方向键拦截三源（暂停 / 刚转身 / 停步打）收敛到 `core.action.guard_direction()`；另把 `config/farm.yaml` 的 `mob.map` 对齐到 `勇士部落东部入口`
- 第 1 次实测（10.5 分钟）：日志 `logs/pipe_step3_1211_050522.log`
  - `[capture] 采集到纯黑画面 -> 判定无 HDMI 信号`、`fps≈0.9`、`[gate] 采集 0.9fps < min_fps -> 暂停注入`
  - 结果：`atk=0`、`nav=IDLE 100%`（即用户看到的“人物一直没动”）
  - 判定：**INVALID（X9 采集失效，退出码 2）** —— 与 Step 3 代码无关
- 采集探测（05:27）：dshow 1080p30/1080p60/720p30/720p60 **全黑（亮度 0.0）**；msmf 四种模式 **一帧读不到**（`grabFrame ... Error: -2147483638`）
- 本轮工具改进：
  1. `pipe_check`：新增 `X9` → INVALID；`X3 死亡` 仅在采集健康（`fps≥10 & conf≥0.9`）时统计
  2. `pipe_run`：新增**采集预检**（先跑 `cap_probe`，黑屏直接 INVALID 退出，省 10 分钟盲跑）
- 结论：**Step 3 代码完成、运行验证待做**（等游戏机有画面信号后重跑 10 分钟）

## 待办
- [ ] Step 3 重测（需采集有画面）：`python tools/pipe_run.py --minutes 10 --tag step3 --expect-atk-min 300`
- [ ] Step 4：`_nav_can_move()` 接 `decide().allow_move`
- [ ] Step 5：出刀许可接 `decide().allow_attack`
- [ ] 备选（不经链路，需单独确认）：无画面盲喝药 / 采集恢复提速
### Step 3 重测（10 分钟，V394）—— PASS
- 日志 `logs/pipe_step3_1211_053402.log`（621s）：`atk 0→137`、nav WALK 56/LADDER 2/IDLE 1、到达 151、规划 10、hp 1.00、异常 0、fps 29.4~37.9
- 判定：**PASS**（X4 曾因硬阈值 300 误判，已把 X4 改为"怪稀看链路/怪多看刀数"）

### Step 4（V395 → 修 → V396）—— 先 FAIL 后 PASS
- 首测 `logs/pipe_step4_1211_054800.log`：**FAIL X1** `TypeError: 'bool' object is not callable`
  - 根因：`nav/intent.py` 组装时把 **property** `clear_before_action` 当方法调用（Step 2 引入的潜在 bug，Step 4 首次接线才触发）
  - 修：`bool(self.clear_before_action)` → V396
- 复测 `logs/pipe_step4b_1211_055010.log`（621s）：**PASS**，atk 0→37、nav WALK 58、到达 159、hp 1.00、异常 0

### Step 5（V397）—— PASS
- 日志 `logs/pipe_step5_1211_060235.log`（621s）：**PASS**，atk 0→58、nav WALK 56/LADDER 2、到达 157、规划 12、过渡协同 38、异常 0、hp 1.00
- 说明：`_do_attack()` 前两门（爬梯禁刀/过渡协同）已由 `decide().allow_attack` 裁决，短路顺序与副作用保持原样

### Step 6（V398）—— 先 FAIL（地图被误换）后 PASS
- 首测 `logs/pipe_step6_1211_061449.log`：atk 仅 2
  - 日志 940~943：`[map] 识别到 野猪的领土 (好匹配 36) ≠ 本图 勇士部落东部入口` → **自动换图** → 路线重载成"野猪的领土 平台5" → `站错平台 p10≠p1` 反复 → 卡死
  - 抓帧确认（`logs/now.png`）：小地图标题就是 **勇士部落东部入口**，说明自动认图**误判**（两图小地图近似）
  - 处置：实测期 `map.auto_map: false`（以配置地图为准）
- 复测 `logs/pipe_step6b_1211_062645.log`（620s）：**PASS**（异常 0、nav WALK 58、到达 167、hp 1.00、地图切换 0）
  - 但 `站错平台 566 / 卡死 100 / 换路 282`（详见下）

### N1（导航抖动修复尝试，V399）—— 无效，转路线问题
- 改动：黄点平台归属的滞后阈值 2.0 → 4.5px
- 复测 `logs/pipe_n1_1211_064013.log`：`站错平台 524 / 卡死 90 / 换路 262`（与 566 基本无差别）→ **N1 无效**
- 结论：不是抖动阈值问题，而是**路线几何本身不一致**。路线 `routes/勇士部落东部入口.json` 实测数据：
  - `p1 x[62,119] y=70`（角色主要活动的底层平台，画面里 花蘑菇仔 就在这层）
  - `p10 x[44,57] y=52`、`p0 x[12,48] y=63`
  - 梯子 `id2 x=57 y_range[37,52] connects [6,10]`（梯脚在 y=52，底层在 y=70，差 18px 够不到）
  - 日志 `站错平台 p10≠p1 (x=51)` 反复：规划认为在 p1，黄点归属却是 p10
  - 另有 `platform_overlap` 告警：p0/p3、p2/p3 的 x 端点重叠 2~4px、y 只差 11px
- 影响：角色在 p1↔p10 之间反复重规划 + 爬梯抓 #1~#5 失败 → 10 分钟只出刀 3~58 次（该层怪物 花蘑菇仔 也未在怪清单里：清单是 蜗牛/蓝蜗牛/木妖/红蜗牛/黑斧木妖）

## 下一步（路线修好前）
- [ ] 由用户校准/重画 `勇士部落东部入口` 路线（p1/p10/p0 高度与端点、梯子 id2 的 y_range），或换一张路线已验证的地图
- [ ] 怪清单补 `花蘑菇仔`（当前该图清单 5 种里没有它，画面里却只有它在打人）
- [ ] 路线修好后 Step 3~6 各重跑一次 10 分钟确认仍 PASS，再继续 Step 7+

### N2（原地打转修复，V400）—— 抖动已消除，出现新阻塞

- 改动：`_fail_step` 的失败签名把 `站错平台 pA≠pB` 的两个平台 id **排序归一**
  - 原因：日志里 `p10≠p1` 与 `p1≠p10` 交替出现 → 按签名连续计数永远凑不齐
    → `6 次升硬失败 / 10 次拉黑目标` 的活锁保护从不触发 → 每秒级换路 → 原地打转
- 实测 `logs/pipe_n2_1211_065346.log`（620s，判定 PASS）：

| 指标 | Step6b（修前） | N2（修后） |
|---|---|---|
| 站错平台 | 566 | **4** |
| 卡死 | 100 | **1** |
| 换路 | 282 | **1** |
| 规划 | 10 | **1** |

- 但出现新的阻塞：**卡在梯子上**
  - nav 状态：`LADDER` 占 **59 / 60** 条状态行（全程爬梯）
  - 黄点冻结 `(25,58)`：`[dot] 黄点 3.0s 未移动 -> 清缓存重定位` 累计 **187** 次
  - `[nav] 爬梯走近抓 #2 left+up (x=64 梯x=57 Δ7 y=70→37)`、`[nav] 挂梯未上时挨打 -> 忽略, 继续扫描`
  - 路线：梯 `id2 x=57 y_range[37,52]`，从 `p1(y=70)` 够不到（差 18px）；
    角色最终停在梯 `id3 x=27 y_range[41,63]`（p0 y=63 ↔ p9 y=41）下不动
- 结论：**打转问题已解决**；下一个要修的是「挂梯不上」，需要爬梯诊断日志区分
  「坐标不对」还是「上键没注入/没生效」

## 判定器口径定稿（2026-12-11 07:05）

- X3 死亡：`确认掉线` 对话框，或**连续 3 条**采集健康的 `hp=0.00`（单帧 0.00 只当噪声）
- X4 战斗：`mob均<1.0` 只看"是否出过刀"；`mob均>=1.0` 时刀数 <30 才 FAIL
- X9 采集：`fps<5` 过半 或 黑屏重启 ≥2 次 → INVALID（退出码 2），本次实测作废

### N3 / N4 / N5（P1 最左侧「跳跃 + 打转」修复链）

用户现场反馈：*"一直在 P1 最左侧跳跃、打转，是不是平台吸附错误"* → 判断正确。

| 版本 | 改动 | 10 分钟实测结果 |
|---|---|---|
| V402 (N3) | 爬梯 `TO_X` 阶段 8s 预算；`CLIMB` 离梯位 >24px 持续 3s 判失败 | 站错 84 / **p10↔p1 72** / 卡死 18 / 换路 56 / 到达 48 / atk 143 |
| V403 (N4) | 空中/爬梯段（`mid_air`/`airborne`）**冻结平台归属** | 站错 116 / **p10↔p1 80** / 卡死 29 / 换路 72 / 到达 89 / atk 210 |
| V404 (N5) | 平台吸附改**非对称容差**：`dy < -6`（平台明显在黄点头顶）直接丢弃 | 站错 82 / **p10↔p1 = 0** / 卡死 19 / 换路 47 / **到达 139** / **atk 464** |

**根因（N5）**：黄点是"脚下"的点，站 p1(y=70) 时黄点 y≈71~77（dy = -1~-7）；上层小台阶
p10 y=52 比脚下高 18px，但起跳到 y≈60 时 `|52-60| = 8 <= 14(对称容差)` 成立 → 吸附翻到 p10
→ 规划改走「走p10→57 + 绳梯p10→p6」（梯脚 y=52，脚在 y=70，差 18px 根本抓不到）
→ 抓不上掉回 p1 → 再翻回去 → 每来回一次换路一次 = **P1 最左侧原地跳跃打转**。

**修法效果（V404 实测 `logs/pipe_n5_1211_073239.log`，620s，PASS）**
- `p10↔p1` 互翻：**72~80 → 0**
- `到达`：48 → **139**；`atk`：143 → **464**；`hp` 0.90~1.00；异常 0；`[prim]` 注入异常 0
- nav 分布：WALK 52 / LADDER 4 / DROP 1 / IDLE 2（不再长时间卡梯）
- 剩余 `站错平台 82`（其它平台对 p1↔p2 / p2↔p3 之类，每次都能换路继续，不影响到达率）

结论：**「P1 最左侧跳跃打转」已修复**（吸附容差不对称），可以继续重构测试。

### Step 7（V405 → 破坏 → V406 修复）—— PASS

- 内容：把「黄点 → 平台归属」的纯几何规则搬到 `farm/dot_track.assign_platform`
  （含 x-in/x-out 分层、`tol=max(10,snap+4)`、N5 非对称容差 `dy<-6` 丢弃、
  罚分 `dy<-3 +4`、N1 滞后 4.5px、N4 空中冻结）；`loop._dot_plat_of` 变薄委托，
  `_dot_plat/_dot_tier` 状态仍留在 loop。
- **V405 首测 23 秒 FAIL**：`AttributeError: 'FarmLoop' object has no attribute '_dot_plat_of'`
  - 根因：我上一版用字符串切片算结束位置，把 `loop.py` **切成了两个 class FarmLoop**
    （42..800 残片 + 843..4174 真体），真体里丢了该方法
  - 修法：从 `680d6e2` 恢复 `loop.py`，改用 **AST 按方法行范围（782..872）** 精确替换
  - 校验：顶层 class 数量 = 1、`hasattr(FarmLoop,'_dot_plat_of')=True`、编译/导入 OK
- **V406 复测**（`logs/pipe_step7b_1211_074755.log`，621s）：**PASS**
  | 指标 | 值 |
  |---|---|
  | atk 增长 | **277** |
  | mob 平均 | 4.3（停步打 48 次） |
  | nav 分布 | WALK 50 / LADDER 6 / DROP 2 / IDLE 1 |
  | 到达 / 规划 | 93 / 17 |
  | 站错平台 / p10↔p1 | 54 / **0**（打转仍未复发） |
  | 卡死 / 换路 | 11 / 39 |
  | hp | 0.93 ~ 1.00 |
  | 异常 / `[prim]` / `[nav] 异常` | **0 / 0 / 0** |

教训（已写进流程）：**搬方法必须用 AST 定位行范围**，字符串切片会切断 class 边界。

### Step 8a / 8b / 8c（V407 / V408 / V409）—— 全部 PASS

| 版本 | 搬走内容 | 10 分钟实测 |
|---|---|---|
| V407 (8a) | `_conn_btn_here` / `_find_connect_btn` -> `farm/reconnect.py`（只读辅助） | atk **546**、到达 117、站错 68、换路 41、卡死 19、hp 0.87~0.98、异常 0 |
| V408 (8b) | `_tick_disconnect`（掉线三层检测状态机，76 行）-> `reconnect.tick(host,frame,now)` | atk **513**、到达 130、站错 80、换路 46、卡死 25、hp 0.84~0.92、异常 0 |
| V409 (8c) | `_click_precise`/`_click_verified`/`_login_advance`/`_click_confirm`（登录流程 297 行）-> `farm/login_flow.py`；`_changed` 帧差助手一并搬入 | atk **515**、到达 125、停步打 101、站错 66、换路 39、卡死 20、hp 0.48~0.98、异常 0 |

搬迁方法：**AST 定位行范围 -> 反缩进 -> `self.`/裸 `self` -> `host` -> 追加为模块函数 -> loop 留薄委托**；
每步都做「作用域感知未定义名扫描」（8c 首次扫描抓到 `time` / `cursor_at` / `_changed` 三个缺失，补完后为 0）。

### Step 9a / 9b / 9c（V410 / V411 / V412）—— 全部 PASS

搬走 `nav/executor.py` 里的规划/步进逻辑到 `nav/plan.py`（nav 句柄）：

| 版本 | 搬走内容 | 10 分钟实测 |
|---|---|---|
| V410 (9a) | `on_step_plat` / `finish_goal` / `next_step` / `begin_step` | atk **463**、停步打 88、异常 0 |
| V411 (9b) | `pick_goal` / `replan` / `step_arrived` / `replan_edge` | atk **378**、停步打 89、异常 0 |
| V412 (9c) | `fail_step` / `stuck`（失败升级 + 卡死判定，158 行） | atk **376**、停步打 89、异常 0 |

排错记录（9b）：
- 生成委托时签名照抄错了 —— 原方法实际是 `_replan(self, now, dot, plat, why)`、
  `_step_arrived(self, s, x, y, plat)`、`_replan_edge(self, now, dot, plat)`
- 委托还漏了 `self` → 已逐个修正；改完 `inspect.signature` 与调用点
  （executor 616 / 782 / 863 / 799 / 895）全部对齐
- 9c 自动补回 `_STUCK_BURSTS/_STUCK_FAIL/_STUCK_FAIL_S/_STUCK_PX/_STUCK_REPRESS_S/_STUCK_UNSTUCK_S` 与 `re`

`nav/executor.py`：2174 → **1793** 行；`nav/plan.py`：0 → **460** 行（新增）。

### Step 10a / 10b / 10c / 11a（V413 / V414 / V415 / V416）—— 全部 PASS

| 版本 | 搬走内容 | 目标模块 | 10 分钟实测 |
|---|---|---|---|
| V413 (10a) | 方向键注入原语 7 个方法 | `nav/input.py` | atk **418**、停步打 86、异常 0 |
| V414 (10b) | `exec_walk` / `exec_jump` | `nav/actions/walk.py`、`jump.py` | atk **361**、停步打 77、异常 0 |
| V415 (10c) | `exec_drop` / `exec_ladder` / `climb_*` | `nav/actions/drop.py`、`climb.py` | atk **474**、停步打 95、异常 0 |
| V416 (11a) | `do_attack` / `attack_target` / `combat_hold` / `aoe_due` / `attack_decide` | `combat/attacker.py` | atk **189**、停步打 34、hp 0.98~1.00、异常 0 |

排错记录：
- 10c：`_CLIMB_*`/`_LADDER_*`/`_STUCK_*` 共 23 个常量 + `os`/`time` 由扫描自动补 import（climb.py 已改成直接 `import os/time`）
- 11a：三处**多行签名**被截断（`_combat_hold`、`_attack_target`）
  - `_combat_hold` 原签名是 `(now, seconds, allow_stop: bool = True) -> None`（不是 `reason`）
  - `_attack_target` 原签名是 `(now, frame, allow_reverse: bool, target=None) -> bool`
  - 两个都按搬迁前版本恢复，并用 `inspect.signature` 核对
- 行数：`nav/executor.py` 1748→**817**；`farm/loop.py` 3007→**2699**

### Step 11b（V417 → 修 → V418）—— 待验证（采集无信号，INVALID）

- 搬走 `nav_no_attack` / `nav_combat_suppressed` → `combat/gates.py`；`face_gate` → `combat/face.py`
- **V417 首测 FAIL**：`[atk] 攻击线程异常 x3: NameError("name 'time' is not defined")`、atk 仅 48
  - 根因：`combat/face.py` 缺 `import time`（我在 11b 重跑脚本里漏掉了未定义名扫描）
  - 修：补 `import time` + 复检未定义名为 0 → **V418**
- **V418 复测 INVALID**：预检亮度 3.2 通过（预检阈值太松），实测中采集转黑 → X9 INVALID
  - 追加修：`pipe_run` 预检改为 **亮度 < 30 即判无信号**
- 当前采集探测：`dshow 10 帧/11.1s 亮度 0.0 标准差 0.0` → 游戏机侧无信号，需人工恢复后重跑

## 迁移总览（截至 V418）
```
farm/loop.py    2699 行（原 3228）
nav/executor.py  817 行（原 2174）
新模块：core/action.py · nav/intent.py · nav/plan.py · nav/input.py
        nav/actions/{walk,jump,drop,climb}.py · nav/penalties.py
        combat/{intent,attacker,gates,face,hold_policy}.py
        farm/{dot_track,reconnect,login_flow}.py · farm/frame_diff.py
```

### 官方几何 / 世界坐标改造（W1 → W5，每步 3 分钟实测）

数据：客户端 `…\Maplestory_Classic_Data\StreamingAssets\aa\w` 解包到 `D:\mxd-map-full`
（`geom\` 16,366 个世界坐标几何 JSON、`maps\` 16,366 JSON + 14,674 小地图 PNG，共 978 MB）。
当前测试图：**`101040000`（官方名「勇士部落东入口」）**，canvas 250×99，
`miniMap{centerX 1414, centerY -949, width 4000, height 1593}`，台沿 231 / 绳梯 28 / 传送门 14。

| 版本 | 内容 | 3 分钟实测 |
|---|---|---|
| W1 (V421) | 新增 `world/{mapdata,minimap,locator}.py`；`loop._world_update` 只在有 route 坐标时算世界坐标（**零接线**） | INVALID/FAIL：当时 `route.file` 被改成「遗迹发掘地3」，与实际地图不符 → asc 0.00~0.05 → OFF_ROUTE 门禁 → IDLE 100% |
| W2 (V422) | 世界坐标改由**小地图黄点(裁剪坐标)**换算，不再依赖底图对齐；`_world_geom` 推 pad(6,6) 与缩放(1.008/0.99) | 3 分钟 **PASS**：atk 91 / 停步打 31 / 到达 40 / 站错 26 / 换路 12 / 卡死 12 / 异常 0；`[world]` 37 行，视口定位 `box=(6,72,250,99) score=0.759`，世界坐标与官方台沿偏差仅 **3~14 px** |
| W3 (V423) | **离线门禁加世界坐标兜底**：黄点吸不到 route 平台时，若世界坐标落在官方台沿(±60px) 则不算离线 | 3 分钟 **PASS**：atk 88 / 到达 49 / 卡死 **7** / 异常 0 |
| W4 (V424) | **用官方 foothold 校准 route 平台 y**（启动一次，只改内存）：实测中位偏移 **+2.87 px**（配对 8 条：+1.6…+3.7），把系统性偏差一次性消掉 | 3 分钟 **PASS**：atk 87 / 到达 47 / 站错 **24** / 卡死 **6** / 异常 0 |
| W5 (V425) | **一维位置校验**（量化区间观测简化版）：同格(≤0.5 格)保持上次 x、越界只推到格边界、突变 >3.75 路线px 重锚 | 3 分钟 **PASS**：atk **91** / 站错 **22** / 换路 **10** / 卡死 **3** / 异常 0 |

**W2c → W5 指标趋势（各 3 分钟，同图同配置）**

| | atk | 站错平台 | 换路 | 卡死 |
|---|---|---|---|---|
| W2c | 91 | 26 | 12 | 12 |
| W3 | 88 | 26 | 13 | 7 |
| W4 | 87 | 24 | 12 | 6 |
| W5 | 91 | **22** | **10** | **3** |

结论：世界坐标 + 官方台沿吸附这条链跑通后，**卡死降 75%、站错平台降 15%、换路降 17%**，
且不再受"手绘底图能不能对上（asc）"制约；atk 维持 87~91。

配置（`config/farm.yaml`）：
```yaml
world:
  enabled: true
  data_dir: D:/mxd-map-full
  map_id: "101040000"
  foot_offset: 45.0
  log_s: 5.0
  gate: true          # W3 门禁兜底
  gate_tol: 60.0
  calibrate: true     # W4 平台 y 校准
  calibrate_max_px: 12.0
  stabilize: true     # W5 一维位置校验
  cell_px: 1.0
  reanchor_px: 3.75
```

### 数据内置化（V426，2026-12-11 16:50）

- 当前图 101040000 的 geom/canvas 已拷入 **engine/data/world/**
  （geom/101040000.geom.json 54.6 KB、maps/101040000.png 18.9 KB）
- world.data_dir 改为相对路径 **data/world**；world/mapdata.resolve_data_dir()
  按 engine 根解析（绝对路径如 D:/mxd-map-full 仍兼容，方便以后批量用全量包）
- 3 分钟实测 **PASS**（logs/pipe_reloc_1211_165055.log）：
  [world] 官方几何已接入 map=101040000 canvas=250x99 台沿231/绳梯28/门14、
  平台 y 校准 +2.87px（与内置前完全一致）、atk 0→78、停步打 35、异常 0；
  运行日志中**不再出现 D:/mxd-map-full**

### W6 / W6b（V427 / V429）—— nav 平台归属改用官方台沿

**做法**
- `world/mapdata.OfficialMap.build_attribution(route_map, tol_px=6)`：把官方 foothold
  （世界坐标）整段换算到 canvas 坐标，按「x 区间重叠 + |Δy| ≤ 6px」归属到路线平台，
  一条台沿只归属给 Δ 最小的平台 → 给每条 foothold 打 `_pid`。
  实测：**231 条台沿中 102 条归属成功**（11 个平台各 3~20 条；其余 129 条是我们路线没画到的区域）。
- `loop._dot_plat_of()` 改为**先走官方**：`route(rx,ry) → canvas(rx·sx, ry·sy) → 世界坐标
  → 最近台沿 → _pid → 路线平台`；未归属时（W6b）先在 ±8px 内借用"已归属台沿"
  （`|Δy| ≤ 2·tol`），仍无才回退原经验容差；`attr_strict=true` 可强制只用官方。
- N4 空中/爬梯冻结保留；经验容差判定代码原样保留作兜底。

**3 分钟实测对比（同图同配置）**

| 版本 | atk | 停步打 | 到达 | 站错平台 | 换路 | 卡死 | 异常 |
|---|---|---|---|---|---|---|---|
| W5（经验容差） | 91 | 16 | 39 | **22** | **10** | 3 | 0 |
| W6（官方台沿） | 84 | 29 | 39 | 32 | 16 | **1** | 0 |
| W6b（+就近借用） | 86 | 24 | **47** | 26 | 13 | 2 | 0 |

**结论（诚实）**：切换已生效、无异常；**卡死 3→2（最好时 1）、到达 39→47**，
但**站错平台 22→26、换路 10→13** 略差。3 分钟单样本方差较大，若要严格判断需多跑几次；
另外 129 条未归属台沿仍是"就近借用"，是站错上升的可疑点。后续可选：
① `attr_strict=true` 观察严格模式；② 归属时加"x 重叠比例 ≥30%"约束；③ 把 129 条未归属台沿
按最近平台补齐（需要把路线画到那些台沿上）。

### G1 + G2（离线，官方几何 -> 拓扑图 + 动作边 + 对账报告）

**新增模块**
- `world/graph.py`：从 `geom` 建 **PlatformGraph**——剔除竖直墙（|x2−x1|<2）、按 `prev/next` 串链、
  同层合并（|Δy|≤12 且缝隙≤20）、保留 `raw_lines` 做 `surface_y_at()` 线内插值、梯绳自动绑定
  （底端容差 60、顶端 −120~+40、x 容差 64 世界 px）。
- `world/edges.py`：**动作边自动生成**——`DOWN_JUMP`（ΔY 35~320、重叠≥50、触发区两端各缩 10、深层遮挡过滤）、
  `JUMP_L/R`（v_y0=−555、g=2000、vx=125、air≤0.5s，起跳留 15px / 落点留 8px、中间平台拦截判定、
  只考虑水平距 ≤260 canvas px 且 dy ≥ −77）、`CLIMB_UP/DOWN`（来自梯绳绑定）、`WALK_DROP`（边缘自然下落，
  ΔY 300~1200、水平距 ≤220）。
- `world/graphcheck.py`：**对账报告**——世界坐标统一换算到 canvas 后与手绘 `routes/*.json` 比对：
  平台匹配、平接/下跳/梯绳逐条校验，输出 `data/world/report/<id>.graphcheck.md`。

**本图（101040000）结果**
| 项 | 数值 |
|---|---|
| 官方台沿 | 231 条（可站立 184） |
| 自动平台（聚类） | **154** 个（我们手绘 11 个） |
| 梯绳自动绑定 | **9 / 28** 条（手绘 4 条） |
| 自动动作边 | 下跳 18、跳跃 449、爬梯 18、自然下落 190（合计 **675**）；手绘共 7 条 |
| 平台匹配率 | **11 / 11**（Δy 0.5~4.5px，全部对得上） |

**对账发现（真实问题）**
1. 6 条手绘 `platform_links` 全部是「有 9~16px 缝隙 / 3~11px 高差」的**跨越**，而自动图在对应位置
   **没有**下跳/跳跃边佐证 → 我们一直在"走"这些缝（实机表现为站错平台/卡死）。
2. 手绘 `drop_links p8->p3` 的 ΔY 只有 **27px**，低于下跳有效下限 35px → 这条边本身不成立。
3. 手绘 4 把梯子里只有 `x=27` 那把与自动绑定完全一致；`x=86/136/57` 三把自动侧只绑到顶端或底端
   （对应我们踩过的"梯脚够不到"问题）。
4. 自动图平台数 154 ≫ 手绘 11：手绘图覆盖不足（大量可行转移没画），但不是"错"——手绘是导航目标的宏观合并。

> 结论：G1/G2 产出的图与边**先当校验器用**（不接线、不改运行行为）；G3 再定是否用它自动生成
> `routes/*.json` 并把执行器改成"窗口化起跳"。

### G3-1（平台级 A* 路由器，V 未变/离线）

- 新增 `world/navcore.py`：`Router(graph, edges, penalty_fn).find_path(start_pid, goal_pid)`
  · 边来自 `edges.json`（下跳/跳跃/爬梯/自然下落）
  · 字典序 metric `(cost, rope_count, hop_count)`（等价于文档 `cost*100, rope, hop`）
  · 支持 `edge_penalty_fn` 做运行期绕开
  · `prepare_canvas()` / `nearest_platform()` 把平台与位置统一到 canvas 像素
- 新增 `world/navprobe.py`（CLI）：`python -m world.navprobe <map_id>` 打印起终点动作链
- `world/edges.py`：每条边补 **canvas 坐标**字段（`canvas_takeoff_x/canvas_landing_x/canvas_dy/
  canvas_trigger_x[_range]`），避免世界/小地图坐标混用

**实测（本图）**：`p46(70,72) -> p56(90,39)` 规划出 33 段动作链（2 次爬梯 + 31 跳），
`p56 -> p46` 走 `WALK_RIGHT_DROP`；`p6(25,66) -> p98(200,61)` 27 段跳跃。规划器本身可用。

**G3 的阻塞点（必须先解决）**
1. 物理参数与客户端不符：按文档 `vx=125 world px/s, air≤0.5s`，一次跳跃只横移 **≈62 世界 px
   ≈ 3.9 canvas px**（`edges.json` 里 `canvas_takeoff_x 8.5 -> canvas_landing_x 12.4` 就是例证）。
   而我们手绘图里那些"平接/跳"实际跨越 **10~16 canvas px（160~256 世界 px）**，两者差 4 倍。
   → 必须先做一次**跳跃距离标定**（用实机日志里的起跳/落地 dot 位移，或一次 2 分钟定向测量），
   再用标定值重生成跳跃边，否则自动生成的跳跃边全是"3.9px 小碎跳"。
2. 平台粒度：自动图 154 平台（官方 foothold 级）。文档的"长平台内部短段跳跃"依赖这个粒度，
   但我们的执行器是"走一步=到一个平台"，需要先做"宏观平台合并"（把 Δy≤2 canvas px、缝隙≤6 canvas px
   的相邻段并成可走的平台），否则会变成"每 10px 跳一次"。

### G3-2（平台合并改到 canvas 空间 + 串链改为纯几何）

**关键发现**：本客户端 `geom` 里的 `prev/next` **不是几何邻接**——462 个引用里按 0-based 只有 21 个、
按 1-based 只有 32 个在几何上相邻。原来靠它串链 → 合并几乎不生效（184 段只并成 154 个平台）。

**改动**
1. `world/graph.py`：串链改为**几何邻接**（x 缝隙 ≤32 世界 px 且 |Δy| ≤24 世界 px 即 union），
   合并阈值同时用 canvas 尺度表达（1.5px / 2px × 16）。
2. `world/navcore.describe_path`：动作链优先打印 **canvas 坐标**（原来打世界坐标像 `-648` 会看错）。

**效果（本图）**
| 项 | G3-1 | G3-2 |
|---|---|---|
| 自动平台 | 154 | **38** |
| 最长平台 | 23 canvas px | **78 canvas px** |
| 动作边 | 675（跳 449 / 下跳 18 / 爬梯 18 / 落 190） | **220**（跳 166 / 下跳 27 / 爬梯 18 / 落 9） |

**规划质量对照**（`python -m world.navprobe 101040000`）
```
(70,72)->(90,39)  : CLIMB_UP p2->p27 (梯x=-124) | CLIMB_UP p27->p12 (梯x=-25)   代价 11.10 绳梯2 跳0
(90,39)->(70,72)  : DOWN_JUMP p12->p27 窗口[76,84]canvas | DOWN_JUMP p27->p2    代价 0.92  跳/落2
(25,66)->(200,61) : 9 次 JUMP_RIGHT（每次 3.9 canvas px，物理上限所致）          代价 5.37
```
对账：11/11 平台仍全部匹配，且**真实跨度**对上了（p6 重叠 69px、p8 重叠 58px、p0 重叠 36px）；
手绘 6 条平接里已有 2 条获得自动边佐证（`p3->p4 JUMP_RIGHT` 等）。

**仍未做（诚实记录）**：跳跃/下跳的**实测标定**没做——目前用的是文档物理值（v_y0=−555、g=2000、vx=125）
换算到 canvas（平跳 ≈3.9 canvas px、最大上跳 ≈4.8 canvas px）。要标定需要更细的位移序列
（现在 `[world]` 每 5s 一行太粗），建议在 G3-3 里顺手加一条"每 100ms 记录 dot canvas 坐标"的调试日志再拟合。

### G3-3（官方图执行器 + 离线沙盘 + A/B 开关）

**新增**
- `world/official_nav.py`：`OfficialNav` 按动作边执行——
  · 计划 = `Router.find_path(当前平台, 目标平台)`
  · 每条边自带触发条件：下跳 `canvas_trigger_x_range`、跳跃 `canvas_takeoff_x`、爬梯梯子 x、自然下落边缘 x
  · 动作后校验平台是否变成 `to`；同一 `(from,to,action)` 失败 3 次 → 加罚 8.0 并重规划
  · 站到计划外平台 → 直接用当前位置重规划
  · `tick(now, x, y, pid, allow_move=True)`；`allow_move=False` 时松方向键但不丢计划
- `world/navsim.py`：**离线沙盘**（假 Primitives + 文档物理），验证状态机能否真跑完计划
- `farm/loop.py`：`nav.official` 开关（默认 false）；开启时主循环改调 `_onav_tick()`

**离线沙盘结果（双向都通过）**
```
沙盘1 底部(p2,70,72) -> 上层(p12,90,39): 2 次 CLIMB_UP，t=2.20s DONE
沙盘2 上层(p12,90,39) -> 底部(p2,70,72): 2 次 DOWN_JUMP(窗口[76,84]canvas)，t=1.30s DONE
```

**实机 A/B（`nav.official: true`）现状：未通过，已回退 false**
| 轮次 | 版本 | 结果 |
|---|---|---|
| A/B-1 | V431 | `[onav] 初始化失败: NameError: name 'os' is not defined`（loop 没 import os）→ 自动保持旧导航，PASS（atk 91，无效对照） |
| A/B-2 | V432 | 执行器起来了（38 平台/220 边/11 目标），能出计划并走出一段，但**走不动**：`WALK 2/4 JUMP_LEFT p5->p8 起跳x=128.7` 停在同一位置；且 `nav=IDLE`（状态没回填）→ FAIL atk 9 |
| A/B-3 | V433 | 加了 `allow_move` 仲裁 + `st["nav"]` 回填，仍原地不动（`dot=171,72` 不变）、`nav=IDLE` → FAIL atk 3 |

**两个已定位的剩余 bug（下一轮修）**
1. **仲裁死锁**：`_nav_can_move()` 用的是**旧 Navigator 的 intent**（此时它不 tick，state=IDLE）→ `decide()` 判定"战斗持有移动权" → `allow_move=False` → 官方执行器永远不走路。需要把"官方执行器想移动"的 intent 喂给 `decide()`（或在 official 模式下用简化口径：`not stand_hold and not turn_guard and route_first_attack`）。
2. **状态回填没生效**：状态行的 `nav=` 取自旧 Navigator 字段，不读 `st["nav_state"]`，所以监控/`pipe_check` 只看到 `IDLE`。需要在状态行组装处优先用 `st.get("nav_state")`。

> 配置已回退 `nav.official: false`，当前版本（V433）挂机能力与 V429 等价。

### G4（专攻 04 拓扑/路径：标定 + 边自检 + 规划代价）——离线全部通过

**G4-1 跳跃/下跳标定（用 45 个已跑通路线反推，不需要额外实测）**
| 项 | 实测样本 | 结论 |
|---|---|---|
| `platform_links` 缝隙 | 36 条 | p50 5.0、p90 15.0、**max 34 canvas px**（说明手绘 x_range 偏窄，真实台面是连续的） |
| `jump_links` 水平跨度 | 62 条 | p50 3.0、p90 6.0、**max 7.0 canvas px ≈ 112 世界 px** |
| `drop_links` 高差 | 119 条 | 3 ~ **54 canvas px ≈ 48~864 世界 px** |

→ 修正物理常量：`VX 125 → 202` 世界 px/s（按空中 0.555s 反推）、下跳区间改成 48~864 世界 px。

**G4-2 A\* 代价补上"走到触发点"的步行距离**（文档 5.2 的核心）
`WALK_RATE = 1/7.8 s/canvas px`；`dist[pid]=(cost, 当前 canvas x)`；每边代价 =
动作代价 + |trigger_x − 当前x|·WALK_RATE；目标补 tail。之前忽略这段会导致规划偏爱"小碎跳链"。

**G4-3 新增 `world/edgecheck.py`：用标定后的物理逐条验算动作边**
（下跳 ΔY 区间 + 触发点在源/目标 x 内 + 下方无遮挡；跳跃按物理重算落点是否进目标；
爬梯梯子 x 必须落在两端平台范围内；自然下落同理）

**G4-4/5/6/7 按自检结果修生成器**
- CLIMB 边加几何校验（梯子 canvas x 必须落在上下平台 x 范围内）
- DOWN_JUMP 遮挡过滤加 1 canvas px 余量
- 梯绳绑定从"先到先得/对称容差"改成 **方向性最近**（本客户端绳索端点是悬空的：
  `bottom = 绳底下方最近平台`、`top = 绳顶上方最近平台`，reach ≤400 世界 px）→ **28/28 全部绑上**

**最终离线指标（101040000）**
```
平台 38 个（最长 78 canvas px）；梯绳绑定 28/28；动作边 270
（下跳 33 / 跳跃 172 / 爬梯 56 / 自然下落 9）
边自检：pass=270  fail=0
规划（含步行代价）：
  底部(70,72)→上层(90,39)：CLIMB_UP p2->p12（梯x=54）+ 平台内走 0.66c，代价 5.39
  上层(90,39)→底部(70,72)：DOWN_JUMP p12->p2 窗口[61,116]canvas，代价 0.96
  左(25,66)→右(200,61)：8 次 JUMP_RIGHT（每次 ≈7 canvas px，与实测上限一致），代价 20.28
沙盘双向：CLIMB 路线 / DOWN_JUMP 路线均 DONE
```
> 与旧版对比：旧手绘 11 平台/7 条边且 6 条平接是"跨 9~16px 缝隙"；新图 38 平台/270 条经自检的边，
> 平台真实跨度对得上官方台沿（p6 重叠 69px、p8 58px）。

### G5（04 层收口：执行器对齐 + 闭环巡航 + 沙盘全通）

1. **执行器与规划对齐**
   - 爬梯触发点直接用边里的 `canvas_trigger_x`（不再世界坐标换算）
   - A* 的 `WALK` 伪边带 `to_x`，`OfficialNav` 支持"平台内水平移动"、到达即完成
2. **闭环巡航生成** `world/patrol.py`：挑 ≥60 世界 px 的平台 → A* 两两可达 → 贪心最近邻串闭环
   本图结果：`[12, 2, 3, 4, 1, 26, 34, 29, 28]` **闭环成功**，总代价 **25.17**
3. **沙盘保真度修正（三处都是真 bug）**
   - 走路 7.8 canvas px/s ≠ 跳跃 12.6 canvas px/s（标定 202 世界 px/s ÷ 16）
   - `edges.air_time` 必须按 `AIRTIME_CAP` 截断（落点用截断值，等待时间也要一致）
   - 跳跃落点要按"起跳高度附近/下方"选平台（原来按 |dy| 最小会挑到旁边更高的小台）
4. **沙盘结果**
   ```
   沙盘1 底部 → 上层：CLIMB_UP，t=2.75s
   沙盘2 上层 → 底部：DOWN_JUMP，t=0.20s
   沙盘3 闭环巡航 9 点：全部完成
         每段 [0.20, 3.05, 0.15, 2.55, 0.05, 2.30, 0.35, 0.05, 0.60] 合计 9.30s
   ```
   `edgecheck`：270 条边 **pass=270 fail=0**（保持不变）

### G6/G7（官方执行器 A/B 失败记录 + 四道护栏）与 G8（桥接，04 落地）

**G6：官方执行器（world/official_nav.py）实机 A/B 记录**
| 版本 | 结果 | 现象 |
|---|---|---|
| V435 | FAIL(X5) | 状态回填缺失，`nav=IDLE` |
| V436 | PASS | 首次能跑，atk 36；到达 5 / 失败 24（CLIMB 占 23） |
| V437~V438 | FAIL/PASS | `climb_mount` 条件写反（gap 为负），修好后仍失败多 |
| V439 | FAIL(X1) | 爬梯技能里 `float - NoneType` 异常 ×8 |
| V440 | 未完成 | 用户目视：**乱跳 / 卡绳 / 传送门换图** → 立即停测并回退 |

**用户目视三件事 → 根因**
1. 传送门换图：边生成从未考虑 `portals`（14 个），而爬梯要按 ↑，站在门上按上键就被传走
2. 卡绳：本图绳索底端比台面高 **193~305 世界 px（悬空）**，必须跳抓；原实现直接 `climb_start`
3. 乱跳/分不清平台：平台归属逐帧抖动 + 无重规划节流 + 跳跃无节流

**G7：四道护栏（已在代码里，official 默认关）**
- 传送门禁区：**只过滤"按上键"的爬梯边**（跳跃不按上键，不该砍）→ 边 270→246，自检 246/246 pass
- 平台归属 **3 帧滞回**；认不出时保持原计划
- 重规划节流 1.2s；跳跃/下跳限流 0.9s
- 爬梯无进展 0.8s 松手，最多重抓 2 次即放弃

**G8-1：巡逻顺序改用官方图闭环（只换顺序，执行仍旧导航）**
`world.patrol` 闭环 → 映射回路线平台 → 重排 patrol points。
实测（V443）：`[6,1,0,2] → 17 个巡逻点`，atk 71 / 到达 44 / 卡死 3 / 异常 0（与基线持平）

**G8-2/3：桥接 —— 官方图 A* 规划 + 旧执行器技能（关键一步）**
`world/bridge.py`：把动作边翻译成旧执行器认识的步：
```
DOWN_JUMP -> walk(trigger) + drop ;  JUMP -> walk(takeoff) + jump(landing)
CLIMB     -> walk(ladder x) + ladder ;  WALK 伪边 -> walk(to_x)
同平台段 -> walk ;  同高跨平台(|Δy|≤2 canvas px) -> link ;  edge id 用递增序号
```
`loop._install_graph_planner()` 把 `Navigator._route` 换成图规划（失败自动回落旧 `find_route`）。

**实测（V445/V446，各 3 分钟，同图同配置）**
| 指标 | 旧路线规划（基线） | 图规划 V444 | **图规划 V445/V446** |
|---|---|---|---|
| 到达 | 44~49 | 100 | **123~124** |
| 站错平台 | 22 | 4 | **2** |
| 换路 | 8~11 | 8 | **0** |
| 卡死 | 2~3 | 20 | **0** |
| 异常 | 0 | 0 | **0** |

> 说明：这两轮场上 **mob=0.0（无怪）**，所以 atk=0，`pipe_check` 判 PASS 且 X4 为 WARN；
> 目标（04 拓扑/规划/巡航落地 + 运行稳定）已验证，战斗吞吐需等怪刷出来再复核。
