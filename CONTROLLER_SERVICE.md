# 常驻 Xbox 手柄服务

双击 [启动](Start-Controller.cmd) 会启动锁定输出的服务，已在运行时返回当前实例。双击 [状态](Status-Controller.cmd) 可检查进程、设备实例、创建时间和当前租约。双击 [急停](Emergency-Stop-Controller.cmd) 或按 F12 会锁定并断开设备。双击 [关闭](Stop-Controller.cmd) 会中立释放设备并退出服务。退出玩家或测试程序只释放控制权。

下一次实际需要允许游戏输入时，显式运行 `.venv\Scripts\python.exe -m controller.pad_service unlock`。该命令只解开服务的输出锁。客户端仍须单独获得互斥控制权，且游戏窗口必须在前台。若已触发急停，关闭服务后显式执行 `reset`，然后按需再次启动和解锁。服务不随 Windows 自动启动。

|操作|语义|
|---|---|
|连接并查询状态|检查服务标识、设备实例及连接状态。|
|获取控制权|认证通信，取得独占租约。服务独立核验目标窗口和前台。锁定模式只允许获取审计租约。|
|更新状态|同一份完整状态携带左右摇杆、按键、左扳机和右扳机。需要当前租约、新鲜时间戳和动作截止时间。|
|心跳|续租；每个实际输入报告另有独立截止时间。|
|归零|清除按钮和轴值，保留设备。|
|释放控制权或客户端掉线|清除输入及租约，保留设备。|
|急停、手动关闭或严重设备故障|清空输入并释放虚拟设备。|

服务只绑定本机回环地址。通信采用带长度限制的逐行 JSON，不使用可执行对象反序列化。端点密钥使用 Windows DPAPI 保护，客户端通过同一 Windows 用户身份解密。端点文件不是操作入口，不要分享或手工修改。

服务端每次发送动作前复核前台。心跳有效期 400 毫秒，摇杆、按键及扳机状态最多有效 110 毫秒，客户端的更早截止时间优先。窗口失焦时撤销租约。正式玩家、移动及导航测试、菜单校准和旧 Xbox 测试面板均使用同一服务，继续执行原有的本地画面和动作保护。普通结束后设备仍在线且置中。

Windows 设备实例变化、服务创建时间、XInput 槽位变化、客户端加入及退出、实际归零和设备释放分别写入 `private-local/controller-service`。状态日志中的 `service_id` 每次实际创建都会变化。Windows 实例 ID 和槽位都可能在下一次创建时复用，需结合创建、释放和 PnP 事件核对。游戏提示由只读观察器记录，`.venv\Scripts\python.exe -m controller.pad_hints --seconds 10 --snapshot` 可在游戏已处于前台时取证。提示识别与设备状态不互相推断。

Windows 设备事件使用 [CM_Register_Notification](https://learn.microsoft.com/windows/win32/api/cfgmgr32/nf-cfgmgr32-cm_register_notification)，实例列表使用 [CM_Get_Device_ID_List](https://learn.microsoft.com/windows/win32/api/cfgmgr32/nf-cfgmgr32-cm_get_device_id_listw)。

## 实机验收

最终验收服务 PID 为 11404，服务标识为 `ad572f04b3a54772a4599d3b0e6d4f2f`，槽位为 0。Windows 主设备实例为 `USB\VID_045E&PID_028E\01`。验收前后进程、创建时间及实例一致。

|验证项|结果|
|---|---|
|十次常规连接和退出|通过|
|独立客户端进程重启|通过，两次|
|规划失败、模型超时、低置信度|模拟通知通过，未下发游戏动作|
|互斥和禁止非中立输入|均拒绝预期应拒绝的请求|
|心跳超时和异常退出|均撤销租约，未断开设备|
|纯空闲以及新客户端重获控制权|180.020 秒，通过|
|最终验收设备创建及断开次数|1 次创建，0 次断开。15 次成功取得控制权|
|独立 XInput 与 PnP|独立读取器只记录到槽位 0 初始在线、中立。服务验收时累计 11,590 次采样，最大采样间隔 17.65 毫秒。Windows 无本设备移除事件|
|游戏画面|暂停菜单显示 Xbox 按键提示。没有实际键鼠切换，未验证提示切换检测的灵敏度|
|验收进程退出后的状态|在线、置中、输出锁定、无控制客户端|

前期两次初始化在驱动初始轴值未归零时安全停止，各产生一次创建和释放。恢复一单位轴值的驱动初始化后，首个成功服务通过三分钟空闲。随后通过急停入口主动断开一次，观察到 Windows 实例移除及 XInput 槽位清空，复位后启动最终版本。整个开发过程共有 4 次创建和 3 次释放。最终验收未出现意外断开。实际按下 F12 和游戏前台的非中立输出未在这次验收中触发。

- [最终验收记录](private-local/controller-service/acceptance-20261228-143334-276759.jsonl)
- [最终服务与 PnP 日志](private-local/controller-service/service-20261228-143333-920214.jsonl)
- [独立 XInput 记录](private-local/controller-service/xinput-20261228-143334-276759.jsonl)
- [急停前后的设备日志](private-local/controller-service/service-20261228-142931-906405.jsonl)
- [暂停画面](private-local/controller-service/verified-pause.jpg)
