# -*- coding: utf-8 -*-
"""更新 AUTOPIPE_LOG.md：Steps 3~6 判定 + N1 尝试 + 路线几何诊断"""
import io

P = r"C:\Users\Administrator\Desktop\kingsman\engine\docs\AUTOPIPE_LOG.md"
s = io.open(P, encoding="utf-8").read()

ADD = """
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
"""

if "### Step 3 重测" not in s:
    s = s.rstrip() + ADD
    io.open(P, "w", encoding="utf-8", newline="\n").write(s)
    print("+ AUTOPIPE_LOG.md 已更新 Steps 3~6 + N1 + 路线诊断")
else:
    print("已存在")