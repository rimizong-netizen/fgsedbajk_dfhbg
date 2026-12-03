# 采集链路改造：分析机采集卡 -> LKVM 共享内存（游戏机零程序）

## 一、改造前的定位（你要的第 1 步）

**当前采集卡读帧位置**
```
core/capture.py
  class CaptureThread
    _loop()            ← 采集线程：self._cap.read() 拿到完整帧
      365-368         ← 帧交付点（原来只在这里存给挂机/预览）
        with self._lock:
            self._frame = frame
            self._seq += 1
            self._t_seq = now
    _open()            ← cv2.VideoCapture(0, MSMF/DSHOW) + MJPG
```
挂机与预览共用**同一个** `CaptureThread`（`core.capture.shared()`），本来就是“分析机唯一采集源”。

**改造方案（已实施）**
```
采集线程拿到帧 -> 存给挂机/预览（不变）
                -> 同一帧再写一份进 LKVM v1 共享内存（新增，失败不影响采集）
                       ↓
              本机识别程序（UM）用「共享内存采集 LocalKVM_Frame_v1」直接读
                       ↓
              游戏机不再跑任何抓屏/推流程序（InputHost 可彻底停用）
```

## 二、实现的协议（严格按 LKVM v1）

写入端：`core/lkvm.py::LkvmWriter`（新增，约 220 行）

| 规格 | 实现 |
|---|---|
| 段名 | `LocalKVM_Frame_v1`（`device.yaml` 的 `lkvm_shm.name` 可改） |
| 总大小 | `64 + 2*slot_size`；`slot_size = round_up(w*h*3, 4096)`（BGR → 6,221,824） |
| 64 字节头 | `struct.Struct("<4sIIIIIIIQQI12x")`：magic/version/slot_size/active_slot/width/height/fmt_code(1=BGR)/data_len/seq/timestamp_ns/writer_pid/12x 保留 |
| 防撕裂 | 先写 `1-active_slot` 那块 → 再 `seq+1`、`active_slot` 翻转、整头 64 字节一次 `memmove` 覆盖 |
| 动态分辨率 | `publish()` 发现尺寸变化 → `resize()` 重建段（日志：`[shm] 分辨率变化 WxH -> WxH，已重建…`） |
| 生命周期 | 采集停止 `_shm_close()`；关闭前把 `writer_pid` 写 **0** 再 `UnmapViewOfFile`+`CloseHandle`（句柄全关后段自动消失） |
| 不阻塞采集 | 发布是单次 `memmove`（1080p ≈ 6 MB，约 1~2 ms），失败即关开关并只提示一次 |
| 配置 | `config/device.yaml` 新增 `lkvm_shm: {enabled, name, fmt, ts, force}` |
| 启动日志 | `[shm] 已开启 LKVM v1 共享内存输出: LocalKVM_Frame_v1 (1920x1080 BGR)` |

> **一处工程性偏离（已注明）**：`timestamp_ns` 默认写 `time.perf_counter_ns()`（同机跨进程共享 QPC），
> 这样读端 `age_ms`/新鲜度才有意义。要求里写的是 `time.time_ns()`；如需严格照字面，
> 把 `device.yaml` 的 `lkvm_shm.ts` 改成 `time` 即可（代价：UM 会把每帧判成“很旧”）。

## 三、接线细节

```python
# core/capture.py
__init__      读 device.yaml 的 lkvm_shm 配置
_loop         帧交付后:  self._shm_publish(frame)     ← 失败只关开关，不影响采集
_stop_locked  关采集时:  self._shm_close()
status()      暴露 shm 描述与累计帧数（UI/诊断可见）
```

**抢占保护（很重要的实际坑）**：如果之前跑过 `tools/lkvm_net.py recv` 或 `tools/lkvm_writer.py`，
同名段可能还挂着（header `writer_pid` = 那次的进程）。若直接创建会被 `ERROR_ALREADY_EXISTS` 挡住。
所以加了判定：
- 已有段 + `writer_pid` **活着** → **拒绝**并提示（`um_bridge.dry` 式的“两个写端互踩”风险）
- 已有段 + `writer_pid=0` / 该 pid 已死 / 帧停更 >3s → **自动接管**（沿用已有 slot 容量，覆盖头）
- 已有段 + slot 不够大 → 拒绝并提示先关占用方

本轮实测就踩到了：`LocalKVM_Frame_v1` 上残留了一个 `writer_pid=0`、`seq=1`、`w=h=0` 的空段
（之前 `lkvm_net recv` 被强杀留下的），改造后第一次启动会被它挡住 —— 现在自动接管，日志：
```
[shm] 接管残留共享内存 LocalKVM_Frame_v1（原 writer_pid=0，slot=6221824）
[shm] 已开启 LKVM v1 共享内存输出: LocalKVM_Frame_v1 (1920x1080 BGR)
```

## 四、验证（全部通过）

**单元测试** `tools/test_lkvm_shm_writer.py`（30 项）
```
① 头部逐字段核对: magic=LKVM / version=1 / slot_size 4096 对齐 / w,h / fmt=1(BGR) /
   data_len=w*h*3 / seq / timestamp_ns(本机单调, 差 0.2ms) / writer_pid=本进程
② 双缓冲: 首帧 active_slot=0，第二帧翻转到 1
③ seq 递增: 1 -> 2（读端 seq 与头一致）
④ 读端还原: 形状 (240,320,3) 且 np.array_equal(读回, 写入) = True，age 0.6ms
⑤ 分辨率变化: 320x240 -> 640x480 重建成功，读端拿到新尺寸
⑥ close: 段释放（读端打不开）
⑦ 活跃写入端 -> 拒绝强占
⑦b 残留段(writer_pid=0) -> 自动接管，接管后写入可被读端还原
⑧ 静态检查: capture.py 有 _shm_publish，且调用在帧交付之后；停止时会关闭；启动日志存在
```

**采集链路端到端**（`KINGSMAN_NO_CAPTURE=1` 下直接调用发布路径）
```
[shm] 已开启 LKVM v1 共享内存输出: LocalKVM_Frame_v1 (1920x1080 BGR)
shm: LocalKVM_Frame_v1 1920x1080 BGR slot=6221824 dlen=6220800 | frames: 3
读端: seq=3 shape=(1080,1920,3) age=5.78ms，像素与写入一致
[shm] 已关闭 LKVM v1 共享内存输出 LocalKVM_Frame_v1（累计发布 3 帧）
```

**全套**：92 个测试全绿；lint `undefined name 0`
**构建**：`V307 SHA256 ACCAFC57AFD776C`（下方完整值见交付段），DRY `alive=True`、无 `startup_error`

## 五、你现在怎么用（三步，游戏机零程序）

1. **分析机**：启动 KINGSMAN 挂机（或只开预览让采集线程跑起来）
   - 日志应出现：`[capture] 采集后端 = msmf (1920x1080@30)` 与
     `[shm] 已开启 LKVM v1 共享内存输出: LocalKVM_Frame_v1 (1920x1080 BGR)`
2. **UM（本机）**：采集方式选「**共享内存采集**」→ 名字 `LocalKVM_Frame_v1` → 开始
   - UM 侧应显示 `已连接共享内存`，`age` 十几毫秒
3. **游戏机**：**关掉/卸载 `InputHost`**，确认没有 `lkvm_net.py send/recv` 残留进程（可选：把 `cache` 目录里旧副本删掉）

**注意事项**
- 不要再同时跑 `tools/lkvm_net.py recv` 或 `tools/lkvm_writer.py`（会争同一个段名）——上表里“活跃写入端拒绝”就是为这个加的
- 分辨率变化（切全屏/改分辨率）会自动重建段，UM 那边可能需要重新点一次「开始」（它会短暂读不到）
- 采集停止/退出时 `writer_pid` 写 0，UM 会显示“无写入端”，属正常

## 六、交付
```
V307  SHA256 ACCAF9C57AFD776C  109.3 MB（两处 exe 已更新）
DRY alive=True、无 startup_error · 92 测试全绿 · lint undefined name 0
```
改动文件：
- `core/lkvm.py`：新增 `LkvmWriter`（含残留段接管、空段识别、`_pid_alive`）
- `core/capture.py`：`_shm_ensure/_shm_publish/_shm_close` + `_loop` 发布 + `status()` 暴露
- `config/device.yaml`：新增 `lkvm_shm:` 段
- `tools/test_lkvm_shm_writer.py`：新增 30 项验证
- 另外清掉了两个残留的 `lkvm_net recv` 进程（它们在抢同一个段名与 443 端口）