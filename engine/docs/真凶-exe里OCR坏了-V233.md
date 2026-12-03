# V233：真凶找到了 —— 打包后的 exe 里 PP-OCR 根本没见过

> 你要的真值：**等级 41 / 经验条 1.14% / 经验值 3705 / 金币 1362906**。
> 我用你给的这串数把识别链路逐环核了一遍，结论很直接：
> **读数逻辑本来能读对，但 exe 里的 OCR 一直是坏的 —— 它一直在用你标歪的数字模板。**

---

## 一、铁证：exe 里的 PP-OCR 加载失败

我用打包好的 exe 直接跑 OCR 自检（`KINGSMAN_OCR_SELFTEST` 环境变量，不需要界面/采集卡）：

```
修复前：
[selftest] PP-OCR: {'available': False,
            'err': 'ModuleNotFoundError("No module named \'ch_ppocr_v3_rec\'")'}
[selftest] FAIL: PP-OCR 不可用 -> 打包缺模型/依赖
```

`rapidocr_onnxruntime` 是靠 `importlib` **动态导入**子包 `ch_ppocr_v3_rec / ch_ppocr_v3_det / ch_ppocr_v2_cls` 的，
PyInstaller 静态分析看不到 → 打包时全部漏掉 → 运行时 OCR 直接不可用 →
代码回退到"数字模板"那条路 → 而你那个模板被标定教成了 **1 个字形**（日志：`学到 1 个字形`）→ 乱读。

**这就是"源码里我测着是对的、到你手上永远不对"的全部原因。**

修复（`kingsman.spec`）：
```python
from PyInstaller.utils.hooks import collect_submodules, collect_data_files
_ocr_mods = collect_submodules('rapidocr_onnxruntime')
_ocr_data = collect_data_files('rapidocr_onnxruntime')
hiddenimports = [...] + _ocr_mods
datas = [...] + _ocr_data
```

修复后同一个 exe、同一张图：

```
[selftest] PP-OCR: {'available': True, 'err': '', 'init_ms': 525.7}
[selftest] 经验区 -> 原文='37051.14]'
           候选=[(37, 51.14), (370, 51.14), (3705, 1.14), (37051, 0.14)]
```

## 二、怎么从候选里挑出你的 3705 / 1.14%（不是硬编码）

HUD 上 `3705[1.14%]` 被 PP-OCR 读成 `37051.14]`（`[` 被吞、`%` 认成别的字），
所以"值"和"百分比"的边界天然歧义 → 光看文字无法确定，必须用**另一条独立读数**互证：

**经验条填充率**（像素量出来的，和文字无关）。

实测（真机帧）：

```
经验条填充率 = 1.14%           →  候选里只有 (3705, 1.14) 的百分比与它吻合
挑选结果: (3705, 1.14)  ✓ 与你给的真值完全一致
```

同一套方法在另一张真帧上也对：`11968[4.07%]` + 条 4.29% → 选中 `(11968, 4.07)`。

所以挑选规则是**通用的**：
```
候选里按 |候选百分比 − 经验条填充率×100| 最小者胜
```

## 三、你手上现在这一版做自检，只需要点一个按钮

我在「挂机状态监视」页加了一个 **「🔍 识别自检」** 按钮（在「✎ 重框区域并标定」旁边）。
点一下会：

1. 抓**当前帧**并存到 `frames/selftest_now.png`
2. 把 等级/经验/金币 三个 ROI 各存一张图：`frames/selftest_level_text.png` 等
3. 在日志里逐行打印：
   ```
   [自检] 画面 1920x1080 已存 …\frames\selftest_now.png
   [自检] PP-OCR available=True err=''
   [自检] 经验条填充率 = 0.0114…
   [自检] 等级: 值=41 conf=0.xx 原文='41' 图=…
   [自检] 经验: 原文='37051.14]'
            候选=[(37, 51.14), (370, 51.14), (3705, 1.14), (37051, 0.14)]
            按经验条挑选=(3705, 1.14)
            图=…
   [自检] 金币: 值=1362906 conf=0.xx 原文='1362906' 图=…
   ```

**这就是"识别系统对齐真值"的验收方式**：日志里那三行必须分别出现
`3705 / 1.14 / 1362906`（等级 41）。只要它们对上，面板上的数就一定对。

## 四、交付

```
V233  SHA256 C9EED1E974FDE1D2  118.9 MB（两处 exe 一致）
DRY 自检 alive=True、无 startup_error
exe 内 PP-OCR 已可加载（selftest 实测 available=True）
91 个测试全绿 · lint PASS · UI 审计 0 问题 · C 盘剩 19.54 GB
```

## 五、请这样验收（3 步）

1. 关掉所有 kingsman.exe，启动新版
2. 等设备起来（日志出现 `[capture] 采集后端 = msmf`）
3. 「挂机状态监视」→ 点 **🔍 识别自检** → 把日志里这段贴给我（或截图）

预期那几行：
```
[自检] PP-OCR available=True
[自检] 等级: 值=41 …
[自检] 经验: 按经验条挑选=(3705, 1.14)
[自检] 金币: 值=1362906 …
```

如果 todavía 有偏差，图已经存在 `frames/selftest_now.png` + 三个裁剪图里，
我照着图就能说清是"OCR 认错字"还是"ROI 偏了"，不用再猜。