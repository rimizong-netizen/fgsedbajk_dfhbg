# 自动 Buff（5 键 · 各自间隔 · 固定长按 1 秒）V196

> 控制中心 → 自动行为 → ☑**自动加Buff**
> 下方多出「自动 Buff（5 键 · 固定长按）」卡片：5 个键槽，每槽独立间隔。

---

## 一、界面

**勾选框**（自动行为，右列末项）：
```
☑ 自动加Buff
```

**卡片**「自动 Buff（5 键 · 固定长按）」：

```
键1 [ NUM4 ]  间隔 [ 60 ] s
键2 [      ]  间隔 [ 120 ] s
键3 [ NUM6 ]  间隔 [ 180 ] s        键4 [ F9 ]  间隔 [ 240 ] s
                                    键5 [    ]  间隔 [ 300 ] s
按键模式：固定长按 1 秒（按键留空 = 该键不用）
```

| 字段 | 含义 | 范围 |
|---|---|---|
| 键1~键5 | 按键名（`NUM4` / `F9` / `F5` …）；**留空 = 该槽不用** | 任意键名 |
| 间隔 | 这个键**隔多久按一次**（各槽独立） | 1~86400 s |
| 长按时长 | 固定按住多久（`buff.hold_ms`，默认 **1000 ms = 1 秒**） | 100~5000 ms |

---

## 二、行为（关键点）

1. **固定长按 1 秒**：`key_down → sleep(1000ms) → key_up`（`inj.hold` 实现，
   抬起放在 `finally`，中途异常也不会卡住物理键）。**不抖动**——buff 技能要按住才生效，
   抖动可能导致读条不足。
2. **每个键独立计时**：5 个槽各自 `interval_s`，互不影响（不像旧版共用一个 CD）。
3. **一次只按一个**：长按会占用 buff 线程 1 秒，所以到期时只做**最久没按的那一个**，
   下一轮（0.2 s）再做下一个 —— 避免 1 秒内连按 5 个键把游戏指令丢掉。
4. **不抢攻击**：`inj.hold` 在 sleep 期间**不持锁**，攻击线程照常 tap。
5. **安全条件**：勾选 **且** 门禁通过 **且** 未被暂停才按；暂停/掉线时不动。
6. **保存立即生效**：线程每轮重读 `buff` 段，不用重启挂机；勾上就立刻按第一轮。
7. 日志：`[buff] NUM4 长按 1000ms` → `[buff] NUM4 完成, 下一次 60s 后`

---

## 三、配置（config/farm.yaml）

```yaml
features:
  buff: false          # 开关（界面勾选同步这里）

buff:
  hold_ms: 1000        # 固定长按 1 秒
  slots:
  - {key: '', interval_s: 60}     # 留空 = 该槽不用
  - {key: '', interval_s: 120}
  - {key: '', interval_s: 180}
  - {key: '', interval_s: 240}
  - {key: '', interval_s: 300}
  # 旧写法仍兼容（slots 为空时才用）: keys / cooldown / default_cooldown
```

---

## 四、改动文件

| 文件 | 改动 |
|---|---|
| `core/primitives.py` | 新增 `hold_key()`（固定长按，`@_serialized` 串行）；`key_tap` 装饰器复位 |
| `farm/loop.py` | `_buff_loop` 重写为 5 槽版（`_buff_slots()` / `_buff_hold_ms()`），旧 `keys/cooldown` 兜底 |
| `ui/pages_center.py` | 勾选「自动加Buff」+ 新卡片（5 键 × 各自间隔，两列排版） |
| `ui/common.py` | `FEATURE_KEYS/LABELS/OFF_BY_DEFAULT` 加 `buff`；`SAVE_KEYS.buff` 含旧字段 |
| `ui/params.py` | 5 组 StringVar + `v_buff_hold` + `_p_buff()`（旧字段透传、`default_cooldown` 取界面值） |
| `config/farm.yaml` | `buff.slots ×5` + `hold_ms: 1000` + `features.buff` |
| `tools/test_buff5.py` | 新增回归 18 项 |
| `tools/test_threads_p0.py` | 假 prim 增加 `hold_key`，断言改新口径 |

---

## 五、验证

`tools/test_buff5.py`：**18/18 PASS**

```
slots 解析(空槽跳过) / 固定长按 1000ms / 关着不按 / 三键各按一次且都 1000ms
计数器 buff+1 / 暂停不按 / 门禁关闭不按 / hold_ms 可调 500ms / 下限 100 上限 5000
旧写法 keys+cooldown 兜底 / 配置段 5 槽齐全 / hold_key 走 inj.hold(down→sleep→up)
```

整套：**80 个离线测试全绿**、lint PASS、**AUDIT PASS**、UI 审计对 Buff 卡片零截断告警。
V196 已部署两处 exe，SHA256 `78E80672A1E408D7`，自检 alive=True 无 startup_error。

> 过程中测试抓到并修掉 3 个真问题：`key_tap` 的 `@_serialized` 被新方法顶掉、
> `buff.default_cooldown` 保存丢失、旧 `keys/cooldown` 兼容被跳槽回归。

---

## 六、可继续加（等你定）

- **技能 CD 校验**：Buff 图标变灰表示 CD 中 —— 需要你框一个图标，我接模板匹配后再按（避免空按）
- **顺序一次施法**：5 个键在同一时刻只按一个（当前行为），若你想要"按 1→2→3 连续读条"，可以加 `burst: true`
- **不同长按时长**：现在全局 1 秒；要每槽独立可加 `slots[].hold_ms`