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