# 第三阶段：虚拟 Xbox 手柄控制层

日期：2026-12-27（香港时间）。在专用窗口完成模拟、定向键鼠和真实虚拟 Xbox 360 测试。游戏未启动，游戏文件和存档未访问或改动。

## 本机与技术选型

本机为 Windows x64 build 26200。安装前，ViGEmBus、LuminalVGBus、vJoy 和 HidHide 的服务查询均返回 1060，独立的 `XInputGetState` 读取程序对四个槽位均返回 1167。设备枚举另见 Xbox Synthetic Gamepad Bus（`oem84.inf`，Started），尚未验证有公开的输入馈送接口。

| 方案 | 评估 |
| --- | --- |
| vgamepad 0.2.0 + ViGEmBus Setup 1.22.0 | 本阶段的可选 Xbox 360 验证后端。直接模拟 XInput，配套 Python 接口。驱动及客户端已归档，未来 Windows 更新可能影响兼容性，后续缺陷也没有维护承诺。Setup 1.22.0 移除了旧版自动更新器，驱动版本未随该安装器更新。 |
| HIDMaestro | 活跃维护、MIT、支持 Windows x64 和 Xbox 360 XInput。其常见 x64 路径使用 UMDF2，项目文档说明 SDK 会在机器上创建证书来签署驱动，部分路径使用额外的 USB/IP 驱动。需要单独审查证书、驱动安装及撤销行为，当前主机未采用。 |
| VIIPER + usbip-win2 | 活跃维护、免费、支持 Xbox 360，值得作为长期替代评估。依赖独立的 USB/IP 服务路径和签名驱动，安装、过滤驱动及重启的系统影响需要另行验证。若后续采用，应固定官方签名版本，仅限回环，避开会自动装驱动的安装脚本。本机未验证。 |
| LuminalVGBus | 开源的 ViGEm 后继分支。上游标为 alpha，尚未签名或加载验证，且换了设备接口 GUID，不能直接替换 vgamepad 的驱动。 |
| libvirtualhid、Nefarius VirtualPad | 前者有活跃的 x64 预发行与 Xbox 360 路径，但 Windows 驱动及 broker 使用单独许可，当前尚未验证许可及主机兼容性。后者是商业框架。 |
| vJoy、Steam Input | 通用虚拟 HID 或输入重映射各有用途。未找到满足本项目所需的、无实体设备且可独立馈送 Xbox 360 XInput 的直接方案。 |

来源：[ViGEmBus 官方发布](https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0) · [ViGEm 生命周期公告](https://docs.nefarius.at/projects/ViGEm/End-of-Life/) · [HIDMaestro 平台说明](https://hidmaestro.org/docs/start/platform-support/) · [VIIPER 上游](https://github.com/Alia5/VIIPER) · [usbip-win2 上游](https://github.com/vadimgrn/usbip-win2) · [LuminalVGBus 上游](https://github.com/NortheBridge/LuminalVGBus) · [libvirtualhid 上游](https://github.com/LizardByte/libvirtualhid) · [Nefarius VirtualPad](https://docs.nefarius.at/projects/VirtualPad/)

## 签名、安装、卸载及影响

经用户确认后，已从项目的 `phase3-results` 运行官方 ViGEmBus Setup 1.22.0。执行前复核了 SHA-256 `89220A7865076B342892F98865F3499FB7C4CFD673159E89D352C360FD014C6A`、Authenticode `Valid` 和发布者 `Nefarius Software Solutions e.U.`。安装程序返回 0，采用不自动重启参数。没有关闭 Windows 安全功能或改变驱动签名策略。

安装后 `ViGEmBus` 服务处于 Running，总线实例 `ROOT\SYSTEM\0002` 已启动，使用 `oem89.inf`。实际 `ViGEmBus.sys` 版本为 **1.21.442.0**，其目录签名为 `Valid`，签名人为 Microsoft Windows Hardware Compatibility Publisher。二者版本差异符合官方发布说明。驱动能在本机加载仍需与实际输入准确性分开验收。

已从 PyPI 下载并核对 `vgamepad 0.2.0` 源码包的 SHA-256。上游安装脚本可能调用 `msiexec` 安装捆绑的旧驱动。它有 `VGAMEPAD_SKIP_VIGEMBUS_INSTALL=true` 跳过选项，本项目实际采用更直接的办法：校验固定归档后，只将所需 Python 文件、许可证和 x64 用户态 DLL 放入项目 `.venv`。没有执行 `pip install vgamepad`、构建脚本或 MSI，也没有复制驱动安装器。实测 ViGEmBus 不存在时，适配器拒绝启用，连该库都不会导入。 [vgamepad 发布归档](https://pypi.org/project/vgamepad/0.2.0/#files) · [v0.2.0 安装脚本](https://github.com/yannbouteiller/vgamepad/blob/v0.2.0/setup.py)

后续如需重装或卸载，可按以下步骤操作：

1. 关闭 Steam 和可能使用手柄的软件，记录当前实体控制器及 XInput 槽位。使用已验证的官方安装包 `phase3-results\ViGEmBus_1.22.0_x64_x86_arm64.exe`。如果重新下载，先重复 Authenticode 和 SHA-256 检查。
2. 交互式运行安装器，仅在 Windows 显示匹配发布者时确认 UAC。按安装器提示完成，如要求重启，由用户安排。保持现有系统安全设置。
3. 用 `sc.exe query ViGEmBus` 及设备管理器检查总线和驱动版本、签名，再按接口文档在专用面板和独立读取器之间验收。验证关闭面板后新增槽位消失，实体控制器仍可正常枚举。
4. 若要卸载，先关闭使用该总线的程序。通过 Windows「设置 → 应用 → 已安装的应用」卸载 Nefarius Virtual Gamepad Emulation Bus Driver，按需重启。若仍有重复条目，先核对设备名称与签名，再参照官方移除文档。 [官方安装及移除说明](https://docs.nefarius.at/projects/ViGEm/How-to-Install/)

故障恢复顺序：先按 F12 或关闭专用面板，用独立读取器确认虚拟槽位消失。若仍有残留，先关闭本项目的手柄测试工作进程以及其他已知使用该总线的程序，再按上述 Windows 卸载流程处理。重新启用前可从已核验的官方安装包重装，复核服务和目录签名后先跑专用窗口验收。卸载和重装是恢复步骤，本次未执行。

虚拟设备可能改变玩家槽位顺序，或被其他游戏、Steam 输入映射和实体控制器工具同时读取。带实体转发软件时可能出现双重输入。项目不会隐藏实体设备或修改其驱动。卸载同一总线也会影响依赖该总线的其他程序。虚拟 Xbox 报告由系统分发，代码能限制发送时机，无法按进程隔离接收者。

## 模拟及专用窗口实测

13 项自动化测试与 5 项 Windows 面板集成试验通过。

| 项目 | 验证结果 |
| --- | --- |
| 按键与组合 | 模拟状态及 Xbox 报告编码检查通过。包括组合按键、十字键、肩键、扳机强度和归零。 |
| 摇杆 | 测试了每个整数角度与四档力度、平滑过渡、旋转和自动回中。 |
| 连续操作 | 确定性时钟下 25 次 10 ms 按下/10 ms 释放顺序正确。真实时钟另跑 100 次持键，全部收到模拟状态。 |
| 安全逻辑 | 注入 F12 信号、失焦、通信超时、动作过期、调度停顿和异常清理均通过。验证停止后必须手动重新启用、拒绝重放或过期动作、QTE 优先且旧动作不恢复。 |
| Windows 面板 | 模拟组合演示正常完成。键鼠模式专用窗口实际收到 20 个按键/按鼠标键消息。另一测试窗口抢占前台、面板心跳停止和动作超时均实测锁定并使全部状态归零。 |
| 全局 F12 | 无驱动阶段通过注入 F12 状态验证锁定。安装后的实体按键结果见真实设备验收。 |

100 次模拟基准在 Windows 真实时钟下测量。第一项含一个刻意等待的约 5 ms 调度周期，不含虚拟驱动、XInput 读取、游戏、模型或 GUI 刷新。

| 指标 | 平均 | P95 | 最大 |
| --- | ---: | ---: | ---: |
| 本地收到指令至写出模拟状态 | 5.463 ms | 5.764 ms | 6.186 ms |
| 指定 15 ms 的模拟持键实际时长 | 16.276 ms | 16.969 ms | 17.330 ms |

独立进程负责输出并监控面板和客户端心跳。目标检查组合了窗口句柄、PID、每次启动生成的窗口标记和前台状态。失焦时限于轮询和 OS 调度，设备 API 阻塞或强制杀进程时的清理行为仍需真实驱动验收。

## 真实 Xbox 设备验收

验收期间独立读取进程以约 5 ms 间隔轮询 XInput，对接入、输入变化、归零和移除分别留证。安装后普通 Codex 命令沙箱无法查询驱动服务，真实设备测试使用获批的本地执行权限，未更改系统安全策略。

| 真实设备检查 | 结果 |
| --- | --- |
| 设备创建 | 基线四槽位均为空，启用后在槽位 0 读到虚拟 Xbox 360。 |
| 全部已映射数字键 | A、B、X、Y、LB、RB、四个十字键方向、Start、Back、LS、RS 均独立验证。另验证 12 键组合及其释放。 |
| 双摇杆和扳机 | 读到了摇杆的正负满幅、半幅、斜向，以及两个扳机同时使用时的精确原始值。 |
| 行走、转镜头和交互 | 专用窗口覆盖了模拟前行与平滑回中、右摇杆完整旋转和 100 次连续交互，独立读取器未漏读任何一次按下或释放。 |
| 失焦、心跳丢失和动作超时 | 均观察到全零报告后槽位断开，锁定期间拒绝新动作。 |
| 可捕获的异常 | 模拟驱动所有者异常后，独立读取器观察到全零和断开。手动重新启用可恢复。 |
| 实体 F12 | 实际按键触发 `F12`。独立进程先读到按钮、两根摇杆与两个扳机全部归零，约 17.5 ms 后读到槽位断开。 |
| 工作进程强制退出 | 使用实际生产工作进程，确认按键、扳机和摇杆处于活动状态后只终止该测试进程。独立读取器在约 6.75 ms 后看到槽位断开。进程被硬终止时未验证到归零包，验收依据是系统移除设备。 |

首次枚举时曾读到固定的非零启动轴值（`-3356, -1869, -3255, -848`），反复写相同的全零报告没有清掉它。ViGEm 上游实现会发送预置的启动数据，并抑制重复报告。现在仅在专用前台窗口授权且 F12 未按下时，后端发送一个最小摇杆单位（满幅约 0.003%），立即追加全零。实际验收在调度动作前由独立进程确认全零。启动期间仍可能读到短暂的底层初始状态。 [ViGEmBus 上游实现](https://github.com/nefarius/ViGEmBus/blob/master/sys/XusbPdo.cpp)

端到端延迟以同一机器的单调计时器测量，从本地调度器收到已组装指令，到独立读进程首次读到相应 XInput 状态。100 个样本，平均 **5.39 ms**、P95 **6.36 ms**、最大 **6.61 ms**。包含独立轮询间隔。模型往返、游戏取样及画面呈现不在这条测量链路内。

两轮额外全量复测分别因调度间隔超过 100 ms 与测试窗口失焦而停止。此事件与已完成的 100 次连续操作样本分开记录，保留原有安全阈值。最终版另完成失焦、无心跳、过期、异常、实体 F12 和强制结束进程的针对性复测。末次独立扫描四个槽位均返回 1167，已无虚拟设备残留。原始记录在项目 `phase3-results` 的 `live-xinput.jsonl`、`live-f12.jsonl`、`live-hard-exit.jsonl` 与 `live-stops-final.jsonl`。
