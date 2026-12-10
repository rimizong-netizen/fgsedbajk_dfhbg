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