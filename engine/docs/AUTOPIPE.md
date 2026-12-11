# 自动化改造链路（AUTOPIPE）

> 目标：按 `REFACTOR_PLAN.md` 的模块接口设计图，把**战斗**与**寻路**逐块解耦改造，
> 每一块都走「改 → 实测 → 读日志 → 判定 → 修 bug 或进下一步」的闭环，
> 全程可回滚、可复现，判定标准写在脚本里而不是靠感觉。

## 0. 前置条件（用户提供）
1. **一张安全挂机地图**（不会死），以及它的 `farm.yaml`（`mob.map` / `route.file`）配置；
2. 允许我在该地图**无人值守启动挂机**（已获授权）；
3. 每次实测时长（建议 3~5 分钟）。

## 1. 工具

| 工具 | 作用 |
|---|---|
| `tools/pipe_run.py` | 起一次受控实测：启动 `run_farm.py --minutes N` → 到时 terminate → 自动调判定 |
| `tools/pipe_check.py` | 日志自动判定，输出 `PASS` / `FAIL: X#`，退出码 0/1 |
| `engine/logs/pipe_<tag>_<stamp>.log` | 每次实测日志留档（不进版本库） |

调用示例：
```bash
python tools/pipe_run.py --minutes 4 --tag step3 --expect-atk-min 300
```

## 2. 判定规则（pipe_check 里的 X1~X8）

| 项 | 规则 | 级别 |
|---|---|---|
| X1 | `Traceback` / `[prim]` 注入异常 / `[nav] 异常` / `攻击线程异常` / `序号错位自救失败` | **FAIL** |
| X2 | 出现 `sendto`（socket 被置空的典型症状） | **FAIL** |
| X3 | `确认掉线` 或 任意状态行 `hp=0.00` | **FAIL** |
| X4 | 状态行 `atk` 增长 < `--expect-atk-min` | **FAIL** |
| X5 | `nav=IDLE` 占状态行 > 70% | **FAIL** |
| X6 | 采集 `fps` 最低值 < 15 | WARN |
| X7 | `暂停注入: OFF_ROUTE` 次数 > 状态行一半 | WARN |
| X8 | 覆盖时长不足 `--min-minutes` | WARN |

> 阈值可以按地图/等级调整，但**X1/X2/X3 永远是不可接受的硬失败**。

## 3. 单步闭环（一次只改一块）

```
① 取下一步（REFACTOR_PLAN 的 Step N，只动一个模块/一个函数）
② 改代码（给 diff；语义要求：与旧实现逐条等价）
③ 静态自检：py_compile + import + "零引用/句柄一致性/未定义名" 扫描
④ 打包 V### + 部署三处（engine\kingsman.exe / .V### / 根目录）
⑤ python tools/pipe_run.py --minutes 4 --tag stepN
⑥ 读判定结果：
     PASS  → 记录指标基线，进入 Step N+1
     FAIL  → 用日志定位 → 修复 → 回到 ③（同一 Step 内最多 3 轮）
     连续 3 轮仍 FAIL → 回滚该 Step（git revert 单步 commit），改用更小粒度
```

## 4. 每步必须记录的指标（写进 `docs/AUTOPIPE_LOG.md`）

| 指标 | 来源 | 用途 |
|---|---|---|
| `atk` 增长量 | 状态行 | 战斗是否真的在打 |
| `nav` 状态分布 | 状态行 | 是否在走/爬/跳（不能是 IDLE 为主） |
| `hp` 最低值 / 是否 0.00 | 状态行 | 是否濒死/死亡 |
| 异常计数 | X1/X2 | 是否有回归 |
| `fps` 最低 | 状态行 | 采集是否稳定 |
| `anchor=` / `scan=` | `[perf]` 段 | CPU 负载是否恶化 |
| `OFF_ROUTE` 次数 | 日志 | 门禁是否抖动 |

## 5. 硬性红线（任一条出现立刻停手回滚，不继续下一步）
1. 出现 `hp=0.00` 或 `确认掉线`；
2. 出现 `sendto` / `[prim] 注入异常`（发键中断）；
3. `atk` 增长 < 50（基本不打了）；
4. `nav` 全程 `IDLE`（完全不走了）；
5. 同一 Step 连续 3 轮 FAIL。

## 6. 回滚
每一 Step 一个独立 commit：
```bash
git revert <step-commit>      # 代码回滚
# 重新打包部署，跑一次 pipe_run 确认恢复
```

## 7. 当前进度（更新于 V393）

| Step | 内容 | 状态 |
|---|---|---|
| 1 | `core/action.py` + `nav/intent.py` + `combat/intent.py`（只定义） | ✅ 完成（V391） |
| 2 | `Navigator.intent()` / `CombatController.intent()`（只读快照，零接线） | ✅ 完成（V393） |
| 3 | `farm/loop.py::_direction_guard()` 接 `core.action.guard_direction()` | ⏳ 待做 |
| 4 | `_nav_can_move()` 接 `decide().allow_move` | 待做 |
| 5 | 出刀许可接 `decide().allow_attack`（`_attack_gates` 合并） | 待做 |
| 6 | 停步打/清怪 → `HoldPolicy` | 待做 |
| 7 | 黄点（平台归属/候选/静态干扰/更新）→ `DotTracker` | 待做 |
| 8 | 掉线检测+登录流程 → `ReconnectDetector` + `LoginFlow` | 待做 |
| 9 | `nav/plan.py`（选点/规划/失败升级） | 待做 |
| 10 | `nav/actions/{walk,jump,drop,climb}.py` | 待做 |
| 11 | 出刀执行器 → `combat/attacker.py` | 待做 |

> Step 3~5 属于“接线”（第一次改变判定来源），风险最高，必须每步实测；
> Step 6~11 属于“搬迁”（逐字符等价），实测主要看 X1~X5 是否出现回归。

## 8. INVALID（实测作废）—— 2026-12-11 05:05 新增

判定器引入 `X9 采集失效`：
- 触发条件（**持续证据**）：状态行中 `fps<5` 占比 ≥50%，或出现 `黑屏已 … 重启设备` ≥2 次
- 结果：退出码 **2 = INVALID**，**既不算通过也不算失败**，必须重跑
- 原因：采集卡无信号时 `hp` 会被读成 0.00、`atk=0`、`nav=IDLE`，这些**全是采集坏导致的假象**，
  旧规则会把它们误判成「死亡 / 战斗无效 / 导航发呆」

同轮修正：`X3 死亡` 只在**采集健康**（该状态行 `fps>=10` 且 `conf>=0.9`）时统计。

### 实测前置检查（每次 pipe_run 之前先做）

```bash
python tools/cap_probe.py --backend dshow --frames 15
# 期望: 亮度 > 0 且 不同画面 > 1
# 若 "亮度 0.0 标准差 0.0" = 无 HDMI 信号 -> 先修画面, 否则实测只会得到 INVALID
```

2026-12-11 05:27 探测矩阵（记录为环境阻塞）：
- `dshow` 1080p30 / 1080p60 / 720p30 / 720p60 → 全部 **亮度 0.0 标准差 0.0**
- `msmf` 同上四种 → 全部 **一帧都没读到**（`grabFrame ... Error: -2147483638`）
- 结论：**游戏机侧无输出 或 采集卡需拔插**，与代码无关

## 9. 节奏调整（2026-12-11 16:00 用户指定）

- **每步实测改为 3 分钟**（原 10 分钟）：`pipe_run --minutes 3`。
- `pipe_check` 的 X4 刀数阈值按 `--minutes / 10` 缩放（3 分钟 → 硬底线 9、期望按 30% 折算），
  X1/X2/X3/X9 等硬失败口径不变。
- 功能性仍看五项对比：到达数、站错平台、卡死、换路、停步打。
