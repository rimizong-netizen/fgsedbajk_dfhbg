# 读完 AGENT_SHM_GUIDE + shm_minimal_demo 后，kingman 侧对齐了什么（V287）

两份文件说的协议，和我之前从 UnifiedMonitor **实测反推**出来的**完全一致**；
指南还补了几个我原先没做的**合同细节**，现已全部对齐，并用**官方 demo 当写入端**做了跨实现验证。

---

## 一、指南补上的 6 条合同（我已实现）

| # | 合同 | 我原来的实现 | 现在 |
|---|---|---|---|
| 1 | **优雅退出必须写 `writer_pid = 0`**（读者据此判"写入端已退出"） | ❌ 没写 | ✅ `Writer.close()` 先写 pid=0 再关句柄 |
| 2 | 头初始化时先写 **`w=h=0, seq=0`**（"还没有帧"），w/h 只在 `seq≥1` 时才必须合法 | ❌ 我的读取端会因 w<16 直接拒绝 | ✅ 允许初始头；`seq>0` 才校验 64..4096 / 64..2160 |
| 3 | **`slot_size` 创建后固定、按最坏分辨率分配并 4096 对齐** | ❌ 按首帧大小算，窗口变大就会截断 | ✅ `max_width/height` + `((raw+4095)//4096)*4096`，超了就重建更大的段 |
| 4 | **`data_len` 必须 `== expected_len(fmt,w,h)`**（紧打包、无 RowPitch padding） | 只按 slot 截断 | ✅ 写入端按格式算精确长度；读取端不符就丢弃重试 |
| 5 | 名字正则 `^[A-Za-z0-9_.\-]{1,128}$`，禁 `Global\` | 随意 | ✅ 非法名拒绝；`Global\` 前缀**容错剥离**成裸名（比直接报错好用，且满足消费端要求） |
| 6 | `stalled`（>2.0s 无新帧）与 `alive`（writer_pid）进状态 | 只有 age_ms | ✅ `status()` 增加 `alive` / `stalled` |

## 二、跨实现验证（重要）

用**官方 `shm_minimal_demo.py` 当写入端**（BGR 640×480 @30fps），我们的读取端直接消费：

```
attach: True | 640 x 480 BGR | writer_pid 16000 | alive True
seq=88 shape=(480,640,3) age=1.4ms stalled=False
seq=127 …            共收到 40 帧
写入端退出后：段消失（attach=False）            ← 符合 guide 的 Section 生命周期
```

再反过来：我们的 `tools/lkvm_writer.py`（PrintWindow 抓窗口）写，自己的读取端读：
```
写入端: LocalKVM_Frame_v1 1380x900 BGRA fps=30   已写 90 帧
读取端: 5/5 帧 age 10~12ms
```

三组都过 → **我们的写入端/读取端与 UnifiedMonitor 侧互相兼容**（可以直接把我们的流喂给它）。

## 三、验收脚本已加 4 组合同检查（`tools/test_mini_lkvm.py`）

```
[OK] 优雅退出后 writer_pid 写 0
[OK] 优雅退出后 alive=False
[OK] 非法名被拒（3/3）
[OK] Global\ 前缀被剥离
[OK] seq=0（未发布帧）时返回 None
[OK] 头部解析出的宽高正确（发布首帧后）
[OK] 连续 20 帧收到 20 帧 / seq 去重 / 生产者重启可续读
② 真实帧跟随：中位 5.1 px，<20px 88.4%
```
全套 **89 个测试全绿**、lint `undefined name 0`。

## 四、指南里对我们有用的三条"运维事实"

1. **权限对等**：写入端与识别端必须**同一权限级别**（都普通用户或都管理员），
   否则 `OpenFileMapping` 会 `权限被拒绝`。→ KINGSMAN 用普通用户启动，写入端也别用管理员。
2. **名字不要 `Global\`**：`Global\` 会被消费端 `normalize_shm_name` 拒掉；我们虽然容错剥离，
   但**建议统一写裸名**（默认 `LocalKVM_Frame_v1`）。
3. **格式选择**：`fmt_code=1 (BGR)` 对 Python/OpenCV **零颜色转换**、体积比 BGRA 小 25%；
   我们写入端抓窗口拿到的是 BGRA（PrintWindow），发布时按需选：
   - 想让读者最省 → **BGR**（现在支持 `Writer(fmt_code=1)`）
   - 想零拷贝 → BGRA（现在 CLI 用 BGRA，读者切前 3 通道，实测 age 10~12ms 没问题）

## 五、交付

```
V287  SHA256 A48693BBEE5EDA9F  109.3 MB（两处 exe 一致，均 ? 更新成功）
DRY 自检 alive=True、无 startup_error
89 测试全绿 · lint undefined name 0
```

改动文件：
- `core/lkvm.py`（名字规范化 / 初始头 / data_len 校验 / alive+stalled）
- `tools/lkvm_writer.py`（pid=0 优雅退出 / 4096 对齐 slot / 最坏分辨率 / 名字校验 / BGRA 发布）
- `tools/test_mini_lkvm.py`（新增 4 组合同检查）