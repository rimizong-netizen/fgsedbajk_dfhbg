# 开启游戏机的 SSH（一次性，2 条命令）

游戏机当前 **22 端口不通**（只有 3389 RDP 开着），要在游戏机上装 OpenSSH Server 才能让我连进去。

## 步骤 A：在游戏机上装 sshd（管理员 PowerShell）
```powershell
# 1) 装服务并设开机自启
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd
Set-Service sshd -StartupType Automatic

# 2) 开防火墙 22
New-NetFirewallRule -Name sshd -DisplayName 'OpenSSH Server (sshd)' -Enabled True `
  -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22

# 3) 确认在听
Get-NetTCPConnection -LocalPort 22 -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess
```

## 步骤 B：把分析机的公钥装到游戏机（免密登录）
在游戏机（管理员 PowerShell，**整段粘贴**）：
```powershell
$pub = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIArhAGVUbJQfqgmi+nKu0h1PDM78s5/kr4/S2tpjyERX kingsman@gametest'
# 管理员账号走这个文件（Windows 特有）
New-Item -ItemType Directory -Force "$env:ProgramData\ssh" | Out-Null
Add-Content -Path "$env:ProgramData\ssh\administrators_authorized_keys" -Value $pub -Encoding ascii
icacls "$env:ProgramData\ssh\administrators_authorized_keys" /inheritance:r `
  /grant "Administrators:F" /grant "SYSTEM:F" | Out-Null
Restart-Service sshd
```
> 如果你登游戏机用的是**普通账号**（非管理员），改用：
> ```powershell
> New-Item -ItemType Directory -Force "$env:USERPROFILE\.ssh" | Out-Null
> Add-Content "$env:USERPROFILE\.ssh\authorized_keys" $pub -Encoding ascii
> Restart-Service sshd
> ```

## 步骤 C：告诉我两件事
1. 游戏机登录用户名（例：`Administrator` 或 `game`）
2. 是否为管理员账号（决定用哪个 authorized_keys 文件）

然后我在分析机上直接连：
```powershell
ssh -i "$env:USERPROFILE\.ssh\id_ed25519_kingsman" <用户名>@192.168.31.182
```

## 连上后我会做的事（只读 + 一次设置）
1. 读 `HKCU\Control Panel\Mouse`：`MouseSpeed / MouseThreshold1 / MouseThreshold2 / MouseSensitivity`
2. 读显示设置（分辨率、缩放比例、是否全屏独占）——分辨率不对也会让绝对坐标偏移
3. 读是否有第三方鼠标软件（罗技/雷蛇驱动、`SetPoint`、`Razer Synapse`）在改加速
4. 关掉指针加速（`MouseSpeed=0`、`Threshold1/2=0`、`Sensitivity=10`）
5. 用 `GetCursorPos` 做**闭环验证**：撞角 → 记位置 → 移动 600px → 读实际位移 → 算出真实 `abs_gain` 并写回配置
   （这一步是这次问题的关键：游戏机上能直接读光标坐标，就不用再靠肉眼看落点）
6. 最后一次 `verify_abs_repeat` 三次落点核对，把三次 `GetCursorPos` 的像素值贴给你

## 备选：不装 SSH 也行
- 你人在游戏机前：直接跑 `engine\tools\fix_mouse_accel.ps1`（我已放在仓库里）→ 注销重登 → 分析机重跑验证
- 或者你把游戏机的「鼠标设置截图」+「显示设置截图」发我，我按图判断