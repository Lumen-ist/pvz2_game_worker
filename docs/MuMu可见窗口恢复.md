# 电脑看不到MuMu窗口：Headless残留、动态ADB端口与恢复记录

2026-12-17 17:01–17:06 排查修复。**用户截图“MuMu安卓设备 #0 未开机”是对的：可见窗口进程已不在。之前仅凭ADB任务成功判断“设备已在稳定主页”不完整，现已补上可见实例要求和动态端口。**

## 发生了什么

1. 16:03:51 左右，原有可见设备窗口前端 `MuMuNxDevice.exe` 结束，`vms/MuMuPlayer-12.0-0/logs/shell.log` 此后无新记录；但底层 `MuMuVMMHeadless.exe`（PID 28344，15:26:46启动）和安卓继续在后台运行，ADB两个别名`127.0.0.1:16384`与`emulator-5554`读到同一boot id，安卓uptime持续增长、PZ进程2479存在、ADB截图还是功夫世界地图。
2. 因此16:56–16:59用户点「启动/接管游戏」时，`Context.ensure_device()`看到ADB在线就提前返回；`OpenGame`看到后台VM里PZ在home，等8秒报成功，`clicks=0`。实际桌面上没有MuMu设备窗口。这不是旧按钮完全没响应，而是只证明了ADB层可操作，**没有证明可见窗口存在**。
3. 17:01实拍：`MuMuManager info -v 0`明确返回`is_android_started=false, is_process_started=false`；系统只有Headless进程、无`MuMuNxDevice.exe`。证据：`docs/images/mumu_headless_adb_still_online_1701.png`（后台ADB仍能读到真实游戏地图）。
4. UI反馈缺失是附加问题：之前已补顶栏“接管中…”及右栏接管进度，但那不会把消失的桌面窗口恢复，不能用“界面已显示成功”掩盖物理窗口缺失。

## 恢复动作与副作用

- 17:02尝试官方`MuMuManager control -v 0 show_window`返回`errcode=-201 unknown error`，因为管理器认为实例未启动。
- 17:03:01执行官方`MuMuManager control -v 0 launch`返回errcode0；新可见进程`MuMuNxDevice.exe`出现（PID29264，窗口“MuMu安卓设备”），但这是**重新启动VM**：VMM PID28344→22744，窗口先显示MuMu安卓桌面，旧ADB16384端口下线，新实例上报`adb_port=16385`。账号画面余额仍1,331,678，说明云/本地存档未丢失；当时无金币/探索任务在运行。需如实说明此恢复发生过一次模拟器重启，不是简单刷新窗口。
- 旧配置硬编码`127.0.0.1:16384`，新可见实例只在16385/emulator-5554在线，所以17:03:37的第一个恢复任务`33dbf33d3b5f`失败于未找到新端口（不盲点）。
- 修复后17:04:54任务 **`6a3ebfffb143`**：日志自动采用`MuMuManager当前上报ADB地址127.0.0.1:16385`，`device_startup.mode=already_running_attached,adb_serial=127.0.0.1:16385,visible_restart=false`；发现游戏进程未运行后正常启动PZ、官方登录、开始游戏、关2个公告弹窗，17:05:45成功到稳定主页，51.1秒，clicks4。桌面CUA实拍：`docs/images/mumu_visible_game_restored.webp`，MuMu安卓设备标签页“植物大战僵尸2”在功夫世界地图。窗口1924×1142位于桌面(507,245)，isOnScreen=true。Windows拒绝CUA强制抢前台（FOREGROUND_DENIED），窗口未最小化可见；若被浏览器挡住，点任务栏MuMu安卓设备即可。
- 之后检查ADB：当前服务无活动任务，余额1,331,678，游戏已到稳定主页。

## 代码修复（`pvz2/context.py::ensure_device`）

1. **ADB端口动态发现**：首次建连即查询`mumu_info()`；若返回合法`adb_host_ip/adb_port`，更新`self.adb.serial`与运行期`cfg["adb"]["serial"]`（不写回项目文件），再探端口/连接。新可见实例16385不会再因旧16384被误判没开机。
2. **Headless残留识别**：即使ADB在线且Android boot_completed，只要管理器明确上报`is_process_started=false`或`is_android_started=false`，就不再当“已恢复”；日志明确提示窗口进程不在，调用一次官方launch重新拉起可见实例。
3. **等待新可见实例**：重新拉起后过渡期旧ADB可能仍响应，必须轮询管理器直到明确`is_process_started=true && is_android_started=true`，自动采用新`adb_port`，再连新端口等待boot。不会误用旧Headless的在线响应。
4. **兼容性与证据**：前台可见且确认在线时只多一次管理器查询，之后同Context仍缓存快返；管理器不可用/信息为空时沿用ADB快路径，不误重启。`device_startup`新增`adb_serial / visible_restart`，Headless重启模式记为`restarted_visible_from_headless`。OpenGame动作本身未改，仍只做登录、开始游戏、关弹窗与稳定确认。

## 回归

`tests/test_startup_speed.py::DeviceFastPathTest`更新既有快路径预期并新增两项：动态发现16385不重启可见实例；ADB在线但管理器报Headless残留时只launch一次/采用新端口/等待可见状态/记录mode。全量**83项通过**。
