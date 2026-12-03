# V293：反编译 UnifiedMonitor 的共享内存链路，并把这套技术搬进 KINGSMAN

## 一、反编译方式与证据来源（说明清楚，便于复核）

`UnifiedMonitor` 是 **Nuitka 编译的 Python 3.12**（`bin\UnifiedMonitorCore.exe` 20.9 MB +
`bin\python312.dll` + `bin\site_runtime\*`）。Nuitka 把 Python 编成本机码且**不保留 .pyc**，
所以"还原源码"没有意义也没必要——我提取的是**符号表 + 常量池 + 前端 JS 文案**（这些在
Nuitka 的常量 blob 中是明文的），再用**运行时实测**互相印证。

命令（可复现）：
```powershell
python - <<'PY'
# 提取 ASCII / UTF-8 / UTF-16 字符串，按关键字过滤
# 详见 TEMP\scan_um2.py / scan_um3.py
PY
```
证据偏移（`UnifiedMonitorCore.exe` 内的常量串，供你核对）：

| 偏移 | 字符串 | 含义 |
|---|---|---|
| `0x139803f` | `LocalKVMShmClient` | SHM 客户端类名 |
| `0x1398fbf` | `_quick_peek_lkvm_header` | 只 peek 64 字节头判活 |
| `0x132bfc1` / `0x132cc93` | `normalize_shm_name` / `resolve_shm_name` | 名字规范化/解析 |
| `0x132e4df` | `discover_shm_streams` | **自动发现** |
| `0x132e540` | `probe_shm_status` | 状态探测 |
| `0x13984fc` | `NtQueryDirectoryObject` | 枚举方式 |
| `0x13983bd` | `\BaseNamedObjects` | 枚举根 |
| `0x13985bf` / `0x13985e0` | `OpenFileMappingW` / `MapViewOfFile` | 只读映射 |
| `0x1397cba` / `0x1397cdc` | `MIN_SHM_SLOT_SIZE` / `MAX_SHM_SLOT_SIZE` | slot 上下限 |
| `0x13989ef` | `_is_writer_pid_alive` | 写入端存活判定 |
| `0x132d0f1` | `ThreadedShmCapture` | 后台采集线程 |
| `0x139a380` / `0x139a3ca` / `0x139a3fc` | `writer_stalled` / `stall_reason` / `snapshot_health` | 断流健康度 |
| `0x1398cd7` | `writer_pid=0` | 退出标记 |
| `0x132d5b0` | **`shm_requires_external_ipc`** | **关键结论：用 SHM 源时，UM 必须靠外部 IPC 发指令** |
| `0x132b041` | `ScriptBridge TCP NDJSON move_px (Paced 60Hz …)` | 对外指令通道①（TCP 24910 NDJSON） |
| `0x132a1b9` | `Encrypted NamedPipe IPC MOVE (Paced 60Hz …)` | 对外指令通道②（加密命名管道） |
| `0x13617cb` | `UGP1 安全命名管道通道` | 管道协议名 |
| `0x132be66` | `AESGCM` + `heartbeat_interval` | 加密 + 心跳 |
| `0x132c52` | `正式发行版仅支持实时窗口捕获或共享内存采集` | 采集源白名单 |

UI 文案（前端 JS 常量，原文）：
`正在自动扫描本机活跃的 LKVM v1 共享内存源...`、`已自动发现 N 个源`、
`未扫描到活跃的 LKVM v1 共享内存源`、`检测到对方程序已停止向共享内存写入新画面`、
`目标共享内存: X  请先启动写入端程序…`、`兼容任意 LKVM v1 写入程序`。

## 二、UM 的链路长什么样（结论）

```
【采集（三选一，白名单）】
   ① 实时窗口采集 (GDI / WGC / mss)
   ② 共享内存采集（LKVM v1，**自动发现**本机活跃段）   ← 我们走的这条
   ③ 录像回放

【识别】YOLO(ONNX) + 轨迹/物理
【出指令（跨机只有这一层）】
   A. ScriptBridge TCP NDJSON move_px / CLICK（paced 60Hz，端口默认 24910）
   B. Encrypted NamedPipe IPC MOVE / CLICK（UGP1 + AES-GCM + 心跳）
   → 所以字符串里有 shm_requires_external_ipc：
     **喂进来的画面走 SHM（本机零拷贝）；发出去的指令走 IPC**
```

这条结论正好解释你们的"双机共享内存方案"：**画面跨机靠"SHM 兼容接口"在本机写成
LKVM 段**（UM 只认本机段），**指令跨机靠 IPC/脚本桥**。也就是说 UM 本身**不做**跨机抓屏。

## 三、我把 UM 这套"读侧三件套"搬进了 KINGSMAN（V293）

| UM 能力 | KINGSMAN 现在 |
|---|---|
| `normalize/resolve_shm_name` | `core.lkvm.resolve_name()`：裸名 / `Local\` / `Global\` 前缀剥离 + 正则校验 |
| `discover_shm_streams`（`NtQueryDirectoryObject` 枚举 `\BaseNamedObjects`） | `core.lkvm.discover_streams()`：枚举本会话对象目录 → 逐个 `OpenFileMappingW` + peek 64 字节头 → 只留 `magic=LKVM & version=1` |
| `probe_shm_status` | `core.lkvm.probe_status()`：返回 `ready/message/age_ms`，文案与 UM 对齐 |
| `ThreadedShmCapture.stall_reason` | `LkvmFrameSource.status()` 里的 `stalled / alive / age_ms` |
| 自动选择活跃源 | `core.lkvm.pick_active()`（优先 `alive` 且 `seq` 最大） |
| 配置里不填名字也能用 | `farm/minigame_service.py`：`auto_discover: true` → 连不上/没填名字就自动发现并采用 |
| UI 里的"自动发现" | 「测谎代打」页新增 **🔍 自动发现** 按钮，列出 `名字 / 分辨率 / seq / pid / age` 并自动选用；状态行显示 `探测: …` |

### 枚举的关键坑（实测三个都踩了，已修）
1. 内核对象路径**必须带前导反斜杠** → 否则 `0xC000003B`（路径语法错）
2. `NTSTATUS` 由 `c_long` 读回是**有符号**，`0xC0000023`（缓冲不足）会被当成负数 → 先 `& 0xFFFFFFFF` 归一化
3. 条目是**固定 32 字节**步长（两个 `UNICODE_STRING`），字符串 Buffer 指向**同批返回缓冲区的尾部**；按 32 步进 + 指针边界校验 + 遇全零条目结束，否则会读越界崩（我第一版就 AV 了）

## 四、实测数据

```
扫描本机：\Sessions\1\BaseNamedObjects -> 884 个内核对象
  deep=False（只试名字含 kvm 的）: 11 ms
  deep=True （全部试 open+peek） : 32 ms
发现: LKVMDISC_A 320x240 seq=96 alive=True
自动选择: LKVMDISC_A
probe(): 共享内存已开启并正在写入
probe(关闭后): 共享内存未开启或无写入信号（LKVMDISC_T1）
验收: ①LKVM 9 项 + ①b UM 链路 10 项 + ②真实帧跟随 中位 5.1px/<20px 88.4%
全套 89 测试全绿 · lint undefined name 0
```

## 五、交付

```
V293  SHA256 2FE51A849F9D3D8D  109.3 MB（两处 exe 已更新）
DRY 自检 alive=True、无 startup_error
```
改动：
- `core/lkvm.py`：`resolve_name` / `_nt_directory_objects`（实测可用版）/ `discover_streams` / `pick_active` / `probe_status`
- `farm/minigame_service.py`：`auto_discover` 自动发现并采用；`status()` 带 `probe` 文案
- `ui/pages_mini.py`：「🔍 自动发现」按钮 + 状态行显示探测结果
- `config/farm.yaml`：`auto_discover: true`
- `tools/test_mini_lkvm.py`：新增 ①b UM 链路 10 项检查

## 六、下一步（可选，我随时能加）

1. **UM 的 `ThreadedShmCapture.snapshot_health()` 同款健康快照**：把 `seq 增速 / age 抖动 / 撕裂丢帧数` 汇总成一行健康分，UI 上直接看到"链路好不好"
2. **`shm_requires_external_ipc` 的对位**：UM 用 IPC 下发 MOVE/CLICK；KINGSMAN 现在是 KMBOX 直连，不需要；但如果你想**同时**喂 UM（让它做识别、KINGSMAN 只出画面），我可以让 KINGSMAN 的 `lkvm_net recv` 写成**双方都能读**的段（现在已经是标准 LKVM v1，UM 直接能认）
3. 若要让 KINGSMAN **冒充** UM 的 script_bridge 客户端（TCP 24910 NDJSON paced 60Hz）去驱动别的脚本，也可以加（协议名已在二进制里确认）