# V503 日志确认 + V504：02 方向性攻击盒 + MainViewResult

## V503 手动日志（20:31，最终 scans=639）

- `hit=568/639`（88.9%），`hold=86`，`reject=71`
- `anchor` CPU 占比约 20~25%（V501 约 50%，V502 约 31~33%），总 CPU 约 580~600%
- 启动/运行日志中已无旧 `NameTagDetector`/灯泡自动标定输出；仅 `[name2] 主锚点` 日志
- 期间出现过 `last=False` 的短时全图重捕窗口，随后恢复；未出现旧名牌/灯泡回退

第 3 步（名字牌多部件化 + 删旧双锚）完成。开始第 4 步。

## V504 改动

1. 新增 `vision/mainview.py`
   - `AttackBoxes` / `make_attack_boxes()`：按 02 几何公式生成
     - `attack_box`：朝右 `Px-behind_x .. Px+reach_x`，朝左 `Px-reach_x .. Px+behind_x`
     - `rear_attack_box`：反方向镜像盒（身后怪只需转身即可打）
     - `front_skirmish_box` / `rear_skirmish_box`：贴身前后窄盒（默认宽度 =
       `mob.reverse_max_distance`，也可用 `mob.skirmish_near_px` 覆盖）
   - `MainViewResult`（frozen dataclass，字段按 V4/02 文档）：
     `player_found/player_pos/player_bbox/feature_bbox/facing_direction/facing_confidence/
     is_facing_locked/attack_box/rear_attack_box/front_skirmish_box/rear_skirmish_box/
     monsters/locked_target/proc_time_ms/timestamp`
2. `combat/controller.py`
   - `_attack_boxes_at(px,py,facing,band_y=None)`：`reach_x` 默认跟随 `engage_range`，
     `reach_y_up/down` 默认跟随 `engage_band_y`（均可用 mob 的 `attack_reach_*` 覆盖），
     `behind_x` 取 `mob.attack_behind_x`（默认 40）
   - `set_facing_intent()/current_facing()`：控制器持有注入意图；有视觉朝向时优先视觉
   - `in_attack_box(mob, frame, facing)`：主攻击盒方向性判定
   - `_center_in_engage_at()`：改为 `attack ∪ rear_attack`，在默认 reach/behind 下
     数学上等于原左右对称交战范围，保持目标锁定/夹怪行为不变
   - `note_attack()`：反向走位条件改用前/后游击盒判定（等价原 `abs(dx)<=reverse_max_distance`）
   - `main_view_result(facing=None)`：锁内拷贝玩家/怪物/目标，锁外生成不可变 MainViewResult
3. `combat/attacker.py`：`face_gate` 通过后，实际出刀前再校验 `in_attack_box(...)`；
   背向/超出主攻击盒时不出刀（朝向正确后下一帧再打）
4. `farm/loop.py::_set_facing()` 同步 `combat.set_facing_intent(direction)`，让
   MainViewResult/攻击盒在无视觉朝向模板时也能拿到正确的注入意图
5. `config/farm.yaml` 的 `mob` 新增 `attack_behind_x: 40`
6. 新增 `tools/test_mainview_result.py`

## 验证

- `test_mainview_result.py` PASS：右/朝左攻击盒公式、回身盒、前后游击盒、
  MainViewResult 字段/拷贝/frozen、主攻击盒方向性、交战并集、游击盒反向走位
- 其余相关测试（anchor / anchor_hz / nametag2 / player_locate / preflight /
  visual_facing / face_first / face_gate_drop / combat / mob_save / map_identity /
  mobtpl_logic）全部 PASS

## V504 需要的手动验证

重启 V504 挂机 1~2 分钟，重点观察：

- 正面怪是否正常出刀、命中率是否正常（主攻击盒朝前，宽度 = 射程 + 40px 身后）；
- 背后怪：先转身再打是否正常，不能出现原地反向空挥；
- 远程/近战贴脸时是否有“后退一步”但仍有攻击，不被游击盒误判；
- 有无异常掉锚、走位/爬梯明显错乱（同时确认 V503 锚点删除后的稳定性）。

若这轮稳定，则 1~4 步全部完成。
