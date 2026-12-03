# 对比：Aynamuk/GameAutoLevelUp-CN vs 我们（kingsman）

> 采集时间：2026-11-16　·　仓库：https://github.com/Aynamuk/GameAutoLevelUp-CN
> 已读：README.md(319行)、config_default.yaml(856行)、src/main.py、src/states/hunting.py、
> src/engine/FiniteStateMachine.py、src/utils/{potions,bars,bar_smoothing,route_audit,stuck_alert}.py、
> .github/workflows/ci.yml、README_用户版标题结构
> 源码只读拷到 `_ref/msalu/`

---

## 0. ⚠️ 这是三个项目里唯一「同一个游戏」的

前两个（GameAutoDS、GameWorldsArtale）做的都不是国服怀旧服；
**这一个和我们一样，目标是「国服怀旧服（Unity 重制版）」**，而且——
我们的 `core/input_interception.py` 文件头写着"移植上游 `src/input/InterceptionController.py`"，
**那个上游就是它**。也就是说我们已经在它身上拿过东西了。

| 项 | 值 |
|---|---|
| 血统 | fork 自 `kenyu910645/GameAutoLevelUp`（台服 Artale，MIT），按国服 Unity 客户端改造 |
| 许可 | **MIT**（这是三个里唯一有明确许可的） |
| 热度 | **92 ★ / 29 fork** |
| 规模 | 2.75 MB，**100 个 py**，引擎单文件 **305 KB**、UI 单文件 **206 KB** |
| UI | PySide6（`src/main.py` → `QApplication` + `MainWindow`） |
| 取帧 | `windows-capture`（Windows Graphics Capture API，**窗口模式**必须） |
| 注入 | **Interception 内核驱动**（免买 KMBox）—— 我们已移植 |
| 架构 | **有限状态机**（`FiniteStateMachine` + `states/hunting.py`） |
| 配置 | `config_default.yaml` **856 行，全注释**，18 个段 |
| 发布 | PyInstaller onedir，**完整包 ~106 MB**，GitHub Release 附件 |
| 开发周期 | 2026-09-25 建 → 2026-10-01 最后推送（一周密集提交） |

作者自述：角色只练到 25 级、本机依赖齐全、"首次使用很可能碰到各种 bug"。

---

## 1. 它比我们强的地方（4 条，按对我们的实际价值排序）

### ① 血条闪烁处理 —— ★ 这条最重要，因为我们有真 bug

**他们的做法**（`bars.py` + `bar_smoothing.py` + `potions.py`，三段协同）：

```
① 一帧命中像素 < min_pixels(4)  → 判为「闪烁帧」，返回**未知**，不是 0%
② ReadingSmoother：最近 N 个**有效**读数取 **最大**（不是 EMA）
③ 连续无效帧 >= 10             → 返回 None（切图/读不到）→ 什么都不做
④ 读数不在 (0, 100]            → 当读错，跳过
⑤ 连续 confirm_frames(2) 帧同档 → 才真的按键
⑥ 多档药水：危险 30% 用大药(pageup)、偏低 60% 用普通药(home)
```

config 里还有一句实测依据：*"血条在低血量时会闪烁，闪烁那一帧抠不到颜色，读数直接掉到 0"*。

**我们现在的问题（已实测确认）**：

`vision/extractor.py::bar_fill` 读不到颜色时返回 **0.0**（不是 -1，只有 ROI 越界才 -1）；
`farm/decision.py:61` 的 `_mix` 只把 `v < 0` 当无效 —— **0 会被接受**；
`ema_alpha = 0.6`。

数值推演（62% 真血 + 一帧闪烁）：

| 帧 | 情况 | 我们报出的 HP | 后果 |
|---|---|---|---|
| 1 | 闪烁读到 0 | **0.248** | 远低于阈值 0.55 → **喝药** |
| 2 | 正常 | 0.471 | 还在阈值下 → latch 到点后又喝 |
| 3 | 正常 | 0.560 | 才回到阈值上 |

也就是**一次闪烁 = 至少一瓶药白喝**，连续闪就连续喝。
我们的 `latch/rearm/retry`（上一批抄 ADS 的）只防"连喝"，**防不了"单帧误读"**。

> 结论：这不是"能不能借鉴"，是**同一款游戏里别人真机踩过、我们现在还踩着的坑**。

### ② 看门狗「别乱动，弹窗告诉我」—— 我们有反向实现

他们 `watchdog.on_stuck` 默认 **`alert`**，配置里写了两条用户实测证据：

> *① 在窄平台上乱抽 = 直接掉下去（实测抽到 `right none jump`，右边正好是悬崖）；
> ② 它把真因盖住了 —— `stuck 10.08s` 后随机跳，把角色从 (100,122) 踹到 (100,118)，
> 症状从"在原地蹭"变成"跳到另一层"，日志上看"它动了"，反而更难查。"*
>
> ⇒ *用户定：**别乱动，弹一个置顶窗口告诉我**。*

**我们 `farm/loop.py:1256` 注释写的就是**：`看门狗: 长时间原地不动 -> 随机动作破解`。

他们的弹窗实现细节（全是踩出来的）：
- 弹窗必须跑 daemon 线程（`MessageBoxW` 阻塞到点掉，主循环调 = 挂机卡死）
- 只给 `MB_TOPMOST`，**不给** `MB_SETFOREGROUND`（会抢走游戏前台 → 按键送不进去）
- 光 TOPMOST 不够：后台进程的框会被前台锁压在游戏下面 → 还要 `SetWindowPos` 顶一次 + `FlashWindowEx` 闪任务栏
- 单实例 + `alert_cooldown: 60` 防刷屏

另外 `attack_grace: 5`（刚出过招的 5 秒内不算卡死）—— **这条我们已有**（`_last_atk_t` 放行）。

### ③ 发版工程 —— 我们完全没有

| 机制 | 他们 | 我们 |
|---|---|---|
| CI | GitHub Actions + **`verify_ci_green` 按当前 commit sha 查最近 CI，非 success 一律拦** | 无 |
| 增量补丁 | `make_patch --universal`（一份覆盖所有旧版本）；`patch.json` + `应用补丁.bat`；自动备份 `_backup_补丁前` | 每次全量拷 219MB |
| 补丁禁忌（脚本自检拒绝） | ① 依赖变了不许发补丁 ② 补丁必须放 `_补丁文件/` 子目录（否则"解压即覆盖"，备份拿到的是新文件） | 无 |
| 补丁排除用户数据 | config_custom / config_data / log / minimaps / monster / nametag | 每次手动小心 |

他们那条"本地 13 项自检全绿 ≠ CI 绿"的教训很实在：`config_data.yaml` 是用户数据不进仓库，
本地有、CI 没有，本地永远测不出来 —— 于是把"看 CI"做成机器检查而不是靠人记得点。

### ④ 配置可读性 + 双份 README

- `config_default.yaml` **856 行**，每个键带**单位、默认值理由、真机实测依据、踩过的坑**
  （例：`span: [0,164]` 那段注释解释了"没有它读数会封顶，血满显示 60% → 疯狂喝药"）
- README 分**开发者版 20 KB** + **用户版 22 KB**，用户版是完整的"下载→装驱动→首次配置→排查"图文流程
- `tools/diagnose.py` 一键收环境+日志

我们 `farm.yaml` 也有注释，但密度和"为什么"差一截；文档是 docs/ 里几篇对比/审计。

---

## 2. 我们比它强的地方

| 维度 | 他们 | 我们 |
|---|---|---|
| 部署形态 | 单机前台（`windows-capture` 抓本机窗口 + Interception 发键，**游戏必须前台**） | **双机**：采集卡 HDMI + KMBox 物理注入，游戏可后台 |
| 分辨率 | **锁死 1366x768 窗口化 + 缩放 100%**（血条 roi 是一个像素一个像素量的） | 1920×1080 采集卡，换分辨率重新标定即可 |
| 怪物检测 | 纯模板匹配 | MIMI 三层校验 + **YOLO** + hybrid 融合 + 排除区 + 血条补框 |
| 导航 | 颜色线 + **回正线**（`home_route.py` 68 KB，单独画一条"回正线"） | 平台图 + 类型化边 + **A* 规划** + 6 类审计（概念等价、能力更强） |
| 逐图参数 | 全局配置 + `config_data.yaml` 登记表 | **逐图参数写进路线 json**（阈值/颜色/边缘/确认帧） |
| 掉线重连 / 卖装 / 任务 | 无 | 有 |
| 代码组织 | 引擎**单文件 305 KB**、UI **单文件 206 KB** | 151 文件最大 2.7 KB×…（最大 `pages.py` 1.2k 行），分区清楚 |
| 测试 | 13 个 `verify_*.py`（离线自检） | **57 个断言式测试** + `ui_smoke`（但**没有 CI**） |
| 启动 | onedir 106 MB 包，未实测 | onedir 热启 **0.87s** |
| GUI | PySide6 单页巨文件 | Tk 10 页分模块（观感不如 Qt，但可维护） |

> 状态的取舍：我们是"重引擎 + 宽功能"，它是"轻引擎 + 硬工程"。

---

## 3. 三条值得做的（按价值排序，都还没动）

| 优先级 | 事项 | 为什么 | 预估 |
|---|---|---|---|
| **P0** | **喝药读数防闪**：`bar_fill` 返回有效像素数或 None；`_mix` 拒绝 0 值；读数窗口取最大而不是 EMA；`(0,1]` 之外跳过 | 我们有实测确认的误喝（一次闪烁报 0.248）；同款游戏别人已踩过 | ~80 行 |
| **P1** | **药水多档**：`potion.hp` 改成档位列表（危险 30% 大药 / 偏低 60% 普通药），每档一个键 | 低血时用大药、中血用小药，省药且更稳 | ~60 行 |
| **P1** | **看门狗默认 `alert`**：不乱动 + 置顶弹窗（daemon 线程 / 只 TOPMOST 不抢焦点 / SetWindowPos+FlashWindowEx / 60s 冷却），保留 `random` 选项 | 我们现在的"随机跳/走"正是他们实测否定的做法（会掉下窄平台、盖住真因） | ~100 行 |
| P2 | **`confirm_frames` 喝药确认**：连续 2 帧同档才按键 | 和上面前两条配套，单帧误读的第三道闸 | ~20 行 |
| P2 | 配置注释密度对齐（给 `farm.yaml` 关键段补"实测依据/坑"） | 排障时省时间 | ~文档 |
| P3 | CI + 发版门禁 + 增量补丁 | 工程化，但我们目前是单人本地发版，收益不如前三条 | ~大 |

---

## 4. 一句话结论

**前两个项目基本抄不到东西；这一个不一样 —— 它是同一个游戏，而且我们已经在它身上拿过 Interception。**
它比我们强的地方集中在**"真机踩坑后的收口"**（血条闪烁、看门狗别乱动、发版门禁），
而不是功能面。其中**血条闪烁**这条不是"可借鉴"，是**我们现在就有的 bug**。

---

## 附：本次读取的对方源码（只读）
`_ref/msalu/`：README.md、config__config_default.yaml、src__main.py、src__states__hunting.py、
src__engine__FiniteStateMachine.py、src__utils__potions.py、src__utils__bar_smoothing.py、
src__utils__bars.py、src__utils__route_audit.py、src__utils__stuck_alert.py、
config__config_custom.yaml、requirements.txt、ci.yml