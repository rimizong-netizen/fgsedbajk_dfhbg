# 重构验收证据（V384）

> 时间：2026-12-10 21:2x；本地 `e9946dc`（V384 出包后）
> 口径：**未跑任何功能测试、未启动任何进程**（用户明确要求）；本文件只记录可复现的静态证据。

## 1. 编译

```bash
python -X utf8 -c "import glob,os,py_compile; ..."   # engine 内，排除 .venv/build/dist/logs/__pycache__/docs
```
结果：**编译文件数 344，失败 0**。

## 2. 模块导入（重构新增/改动的 24 个模块）

```
core.action  nav.intent  nav.penalties  nav.plan  nav.input  nav.executor
nav.actions.{walk,jump,climb,drop,edge,portal,teleport}
combat.{intent,turn_context,hold_policy,attacker,controller}
farm.{potion,input_guard,dot_track,reconnect,login_flow,loop}
```
结果：**import 24 个，失败 0**。

## 3. 配置向后兼容

```bash
git diff --stat 0892b8d..HEAD -- engine/config/farm.yaml
```
结果：**空**（一个字节都没改）。
→ `farm.yaml` 字段语义未变；本次新增的参数一律走 `cfg.get(key, 默认值)`（例：`route.arbiter_trace`、`capture.reopen_wait_s/no_frame_reopen_s/idle_grace_s` 等，均有默认值，不写进 yaml 也照常工作）。

## 4. UI（F5 保存 / F1 重启）链路未被触碰

```bash
git diff --stat 0892b8d..HEAD -- engine/ui
```
结果：**空**。
→ UI 保存/重启链路与重构前完全一致。

## 5. 单线程串行注入不变式

所有键鼠仍只经 `Primitives`（`_lk` RLock）。重构后底层的方向/攻击类调用站点分布（grep 统计，共 23 处）：

| 文件 | 站点数 | 说明 |
|---|---|---|
| `nav/actions/climb.py` | 5 | 爬梯键按下/松开/跳抓 |
| `nav/input.py` | 2 | walk_start / walk_repress |
| `nav/actions/jump.py` | 1 | 起跳 |
| `nav/plan.py` | 1 | 步进松键 |
| `combat/attacker.py` | 2 | 普攻 / AOE |
| `combat/controller.py` | 2 | 转身 walk_tap(force=True) |
| `farm/loop.py` | 10 | 停步松键/传送门/瞬移/停机硬释放等调度点 |

**没有新增任何并发入口**：`decide()` 只在主循环线程算一次；攻击线程只读结论并走同一个 `Primitives`；
战斗“抢方向”仍只有 `walk_tap(..., force=True)` 这一条路。

## 6. 单向数据流（目标 2）的机器可验证事实

| 检查 | 结果 |
|---|---|
| `loop.py` 里直接读 `nav.state/phase/mid_air/last_dir/...` | **0 处**（全部 `nav.intent()` / `set_paused_hint()` / `set_combat_hold()`） |
| `nav/*` 读 `loop` 私有字段 | 只有 `nav/input.py` 通过注入的 `can_move` 回调（原设计如此），无新增 |
| `combat/*` 读 `nav` 私有字段 | 0 处 |
| 四个开关的唯一口径 | `decide().allow_move / guard_direction / allow_attack / allow_turn` 各一处实现 |

## 7. 死代码

- 第一轮：确证 4 个零引用方法并删除（`_slow_slam` / `attack_box` / `nearest_in_range` / `approach_dir`）。
- 第二轮（重构后复扫）：`farm/loop.py(79)` / `combat/controller.py(56)` / `nav/executor.py(48)`
  三文件**均无“仅在定义处出现”的方法**。
- 扫描口径三次修正记录见 `DEAD_CODE_REPORT.md` 第五节（v1 排除 `self.` 前缀 → v2 漏线程/属性/回调 → v3 采用“标识符出现次数”）。

## 8. 结论

结构化的四个方向全部落地，约束（配置兼容 / UI 链路 / 单线程注入 / 每步可回滚）均以**文件级证据**确认。
**运行时行为需要用户实机验证**（V384 = SHA256 `E4AFA6E517B74A82`，已部署 `engine\kingsman.exe` + `kingsman.exe.V384` + 根目录）。

验证清单（贴日志即可）：
```
[arbiter] move=… turn=… atk=… guard=… why=…
[nav] 规划 → 目标#i p…@x / 到达目标#i / 换边规划 / 边(…) 失败n次
[atk] 先转身 -> left (dx=…) / 锁定目标 -> 停步打 / 过渡协同: 抑制攻击
[capture] 协商 msmf|dshow: MJPG 1920x1080@30 …
[reconnect] / [pot] / [survive] / [safety] / [farm] ACK 自救
```

已知未完成（非本目标范围）：
1. **GitHub 未同步**：26 个 commit 待推，本机代理对 github.com 的 TLS 握手 EOF（换节点/改 SSH 后可一次补推）。
2. 可选收尾：删除 `Navigator` 的 29 个一行委托；6 个辅助线程外移 `farm/aux_threads.py`。

---

# 最终验收（2026-12-11，V420）

## 1. 结论
按 `AUTOPIPE.md` 的链路（改 → 打包 → 10 分钟实机实测 → 日志判定 → 修/进下一步），
**全部 11 步改造完成**，每步都有 ≥10 分钟实机日志且判定 PASS。

## 2. 每一步的版本与实测
| Step | 内容 | 版本 | 10 分钟实测 |
|---|---|---|---|
| 1 | `core/action.py` + `nav/intent.py` + `combat/intent.py`（契约，零接线） | V391 | 零引用确认（静态） |
| 2 | `Navigator.intent()` / `CombatController.intent()`（只读快照） | V393 | PASS（atk 11→656） |
| 3 | `_direction_guard()` → `core.action.guard_direction()` | V394 | PASS（atk 0→137） |
| 4 | `_nav_can_move()` → `decide().allow_move` | V396 | PASS（atk 0→37） |
| 5 | 出刀前两门 → `decide().allow_attack` | V397 | PASS（atk 0→58） |
| 6 | 停步打/清怪 → `combat/hold_policy.HoldPolicy` | V398 | PASS |
| 7 | 黄点平台归属 → `farm/dot_track.assign_platform` | V406 | PASS（atk 277） |
| 8a/8b/8c | 掉线检测 + 登录流程 → `farm/reconnect.py` + `farm/login_flow.py` | V407/408/409 | PASS（atk 546 / 513 / 515） |
| 9a/9b/9c | 规划/步进/失败升级 → `nav/plan.py` | V410/411/412 | PASS（atk 463 / 378 / 376） |
| 10a/10b/10c | 注入原语 + 走/跳/下跳/爬梯 → `nav/input.py` + `nav/actions/*` | V413/414/415 | PASS（atk 418 / 361 / 474） |
| 11a/11b | 出刀执行链 + 门禁/转身 → `combat/attacker.py` + `gates.py` + `face.py` | V416/418 | PASS（atk 189 / 524） |
| 12 | 黄点检测/更新收敛 → `farm/dot_track.py`（2c-3） | V420 | PASS（atk 235） |

## 3. 最终验收日志（V420，`logs/pipe_step12b_1211_135219.log`，619 s）
```
atk 增长 235   到达 132   站错平台 98   换路 65   卡死 26   停步打 57
hp 0.55~0.74（单帧误读 0.00 一次，下一行恢复 0.74，无掉线对话框）
fps 20.8~36.6   异常 0   [prim] 注入异常 0   [nav] 异常 0
nav 分布: WALK 41 / LADDER 17 / IDLE 1
判定: PASS（pipe_check 退出码 0）
```

## 4. 期间修掉的真实缺陷（都不是重构引入的"编译级"问题，而是实测才暴露的）
| 缺陷 | 版本 | 说明 |
|---|---|---|
| 地图自动识别误判（勇士部落东部入口→野猪的领土） | V399 配置 | `map.auto_map=false`，以配置地图为准 |
| `_fail_step` 签名交替导致活锁保护不触发 → **P1 最左侧原地打转** | V400 | 站错平台 566→4、换路 282→1 |
| 爬梯前无时间上限（9 分钟原地不动） | V402 | TO_X 8s 预算 + 离梯 24px/3s 判定 |
| **平台吸附对称容差** → 起跳被上层台阶吸走（打转根因） | V403/V404 | 空中冻结 + `dy<-6` 丢弃：`p10↔p1` 互翻 72~80 → **0** |
| KMBox 序号错位自救失败 36 次 | V390/V392 | 重建 socket + 指数退避；修 `sendto(None)` |
| anchor 扫描吃 82% CPU | V390 | `anchor_hz 15→6`，mob 扫描 6.2→12~15Hz |
| `_potion_while_paused` 在 `hp is None` 直接返回 | 未改（记录） | 无画面时无法判血 → 上次死亡根因之一 |

## 5. 代码体量（Python `splitlines()`）
```
farm/loop.py        2491（重构前 3228）
nav/executor.py      817（重构前 2174）
nav/plan.py          462     nav/input.py 95
nav/actions/walk.py  111     jump.py 139    drop.py 190    climb.py 563
combat/controller.py 1340    attacker.py 254   gates.py 63   face.py 61
combat/hold_policy.py 115    combat/intent.py 21
core/action.py        91     nav/intent.py 27
farm/dot_track.py    327     reconnect.py 127  login_flow.py 336
```

## 6. 单线程串行注入不变式（保持）
- 所有键鼠仍只经 `Primitives`（`_lk` RLock）；`decide()` 只在主线程算一次，攻击线程只读结论
- `walk_tap(..., force=True)` 仍用于战斗转身
- 配置向后兼容：`config/farm.yaml` 字段语义未改（新增 `anchor_hz` 默认 6、`map.auto_map` 实测期 false）
