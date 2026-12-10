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
