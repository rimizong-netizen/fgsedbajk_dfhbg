# V227：照「枫记」的做法重做读数 —— PP-OCR 当主读数器

> 你的质疑是对的：**模板切字这条路治不好**。我去翻了 `kingsman\fj-research`
> （枫记前端源码），关键差别一句话：
> **枫记用 PaddleOCR（PP-OCR 模型）读 HUD，再做格式恢复 + 准入校验；我们一直在用"数字模板切格子"。**

---

## 一、枫记是怎么做的（源码依据）

`fj-research/src/services/ocr-engine.ts`
```ts
import { PaddleOCR } from '@paddleocr/paddleocr-js'
...
const prediction = engine.predict(image, { textDetLimitSideLen: ..., textRecScoreThresh: 0.35 })
```
配套还有一整层"读数治理"，比我之前写的复杂得多、也更有用：

| 枫记文件 | 作用 | 我们的对应 |
|---|---|---|
| `ocr-engine.ts` | PP-OCR 推理（det+rec+cls），带超时/重试/取消 | `vision/ocr_paddle.py`（新建） |
| `core/reading-validator.ts` (26 KB) | 读数校验：格式、跨字段一致性、可信台账 | `_exp_sane` / `_level_sane` / `_exp_plausible` |
| `core/exp-admission.ts` (28 KB) | 经验值准入（反推需求区间、连续性） | 反推需求 + 中位数 + rebase |
| `core/exp-requirement-estimator.ts` | 升级需求估计（GCW/区间交集） | 反推需求（`v*100/pct`） |
| `core/ocr-recovery.ts` | OCR 失败分类（image-error/cancelled/…） | OCR 不可用→降级模板 |
| `core/percentage-exp-progress.ts` | 用百分比推进度（不依赖绝对值） | 10 秒百分比采样 → `%/小时` + ETA |
| `core/session-exp-readout.ts` | 会话内读数台账/回退 | `_exp_stable` / `exp_rebase` |

**结论：枫记把"像素→文字"交给 PP-OCR，"是否可信/怎么换算"交给上层校验。我们之前想用一层模板全包，方向错了。**

---

## 二、这次实测（真机 1920×1080，你的游戏画面）

HUD 经验区实际长这样（我存了 `frames/hud_exp_now.png`）：

```
3705[1.14%]
```

| 方案 | 读数 | 耗时 |
|---|---|---|
| 数字模板（旧） | **3705114**（把 `[1.14%]` 也当数字） | ~8ms |
| PP-OCR rec（新） | 原文 `3705[1.14岁]`（`%` 被认成"岁"），候选 `[(3705,1.14) …]` | **16~25ms** |
| PP-OCR 等级 | `41`（模板曾经读成 `4`） | **6ms** |

**关键坑**：PP-OCR 偶尔吞掉 `[`、把 `%` 认成 `岁` →
`3705[1.14%]` 变成 `37051.14岁`，值与百分比的边界就歧义了。
所以不能"猜一个"，而要**枚举所有切分 + 用反推需求挑自洽的那组**：

```
候选: [(37, 51.14), (370, 51.14), (3705, 1.14), (37051, 0.14)]
反推需求 = 值÷(%/100):   723   724   324,999   26,000,000
等级 41 的下限 = 20×41² = 33,620  -> 只有 (3705, 1.14) 通过
```

---

## 三、代码改动

| 文件 | 改动 |
|---|---|
| `vision/ocr_paddle.py`（新，~230 行） | PP-OCR 单行识别：懒加载、`use_text_det=False`（只跑 rec，5~25ms）、多预处理配方（gray/otsu/inv ×1~3）、`read_number` / `read_num_pct`（返回**候选表**） |
| `stats/live.py` | ① **OCR 优先**：等级/经验先走 PP-OCR；② 校验层复用（`_exp_plausible` 增加 `lv` 参数，用当前等级算需求下限）；③ OCR 值通过校验后**直接采信并校正基线**（`exp_rebase`）；④ 模板路径保留为备份，但经验值只喂**左侧值区**（`patch[:, :62%]`），避免把 `[1.14%]` 当数字；⑤ 百分比从 `exp_pct` 专用 ROI 读 |
| `ui/pages_stats.py` | 速度 `0.00%` 也显示（不再空白） |
| `kingsman.spec` | 打包 PP-OCR rec/det 模型 + `config.yaml`，hiddenimports 加 `rapidocr_onnxruntime/pyclipper/shapely` |

---

## 四、真机验证（刚跑，24 秒，你的游戏在跑）

```
 2s 等级=41 条=1.14 值=3705 速度=None %/h=0.0 ocr={try:17,hit:13}
24s 等级=41 条=1.14 值=3705 速度=None %/h=0.0 ocr={try:32,hit:24}
```
**等级 41 / 经验条 1.14% / 经验值 3705 —— 与 HUD 画面完全一致，连续 24 秒不跳。**
（速度/ETA 为 0 是因为角色站桩没打怪、百分比不动，打怪后就会出数。）

离线回归：**91 个测试全绿**（`test_exp_stats` 43 项），lint PASS，UI 审计 0 问题。

---

## 五、交付

```
V227  SHA256 8461CD63DE800387  118.4 MB（两处 exe 一致；PP-OCR 模型已打进包里）
DRY 自检 alive=True、无 startup_error · C 盘剩 20.10 GB
```

---

## 六、你验收

1. 打开「挂机状态监视」页，等 5 秒：
   - **当前等级** = 41（不会再变 4）
   - **经验条** = 1.14%（和你 HUD 一致）
   - **经验值** = 3,705（和 HUD 一致）
2. 打怪 30 秒后：**经验速度** 出现 `%/小时`（或点数），**预计升级** 出现 `Xm`
3. 升级瞬间：等级 41→42，经验值归零，本次升级 +1

如果还有哪个数是错的，把那次 `frames/hud_exp_now.png` 和面板截图一起发我——现在每个字段都有 PP-OCR 原文 + 候选表可查（`snapshot()["ocr"]`），定位会非常快。