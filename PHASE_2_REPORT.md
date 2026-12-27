# 第二阶段：基础运行环境

检查日期：2026-12-27（香港时间）。本阶段没有启动游戏、安装虚拟手柄驱动、修改系统安全设置、搜索攻略或调用额外付费 API。

## Python 与依赖

原先能找到的 Python 是无法启动的 WindowsApps 别名。已从 [Python 官网](https://www.python.org/downloads/release/python-31210/) 下载并验证 Python Software Foundation 的 Authenticode 签名，以当前用户身份将 Python 3.12.10 x64 安装至 `.python`。3.12.10 是 3.12 系列最后一个完整维护版本，官网还列有更新的安全修复版本。项目使用独立的 `.venv`。已实测解释器为 64 位，pip 25.0.1，`pip check` 成功，七个依赖均可导入。

| 依赖 | 已安装版本 |
| --- | --- |
| numpy | 2.5.5 |
| opencv-python | 5.1.0.95 |
| mss | 10.2.0 |
| pillow | 13.0.0 |
| psutil | 7.2.2 |
| pywin32 | 312 |
| pynput | 1.8.2 |

`requirements.txt` 也锁定了传递依赖 `six==1.17.0`。

## 显示与控制器

Per-Monitor V2 DPI 感知下，Win32 枚举到一台主显示器 `DISPLAY1`。当前物理显示模式为 **1920×1080，60 Hz，125%**，矩形为 `(0, 0)–(1920, 1080)`，没有第二台显示器参与排列。Windows PnP 同时列出一个已启动的 Integrated Monitor，驱动为 `monitor.inf`。

四个 XInput 槽位均返回 `1167`。PnP 的 XnaComposite 类没有连接设备，USB 枚举也没有发现匹配的游戏控制器。HID 枚举发现 **XBOX Synthetic Gamepad Bus**（Started，驱动 `oem84.inf`）。这个总线记录未提供可用手柄轴或按钮的证据。当前没有验证到可操作的手柄，非 XInput 设备及虚拟手柄的实际输入功能仍未验证。

## 专用窗口捕获实测

`phase2_probe.py capture` 用 `PrintWindow(PW_CLIENTONLY)` 只让自有测试窗口绘制到内存位图，每一帧轮换四色图案，并逐像素比对 BGR 与预期。无截图落盘。每种分辨率测试约 3 秒。

| 客户区 | 帧数 | 像素校验失败 | 平均 FPS | 捕获 P95 | 进程 CPU（单核为 100%） | 采样峰值 RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1280×720 | 319 | 0 | 106.25 | 7.708 ms | 67.65% | 55.95 MiB |
| 1920×1080 | 155 | 0 | 51.42 | 13.102 ms | 76.72% | 73.55 MiB |

P95 覆盖调用与位图读回。FPS 和 CPU 包含全帧校验。RSS 每 10 帧及结束时采样。该窗口通过请求即时绘制，吞吐可超过显示器的 60 Hz。结果不能用于估算游戏帧率或画面从呈现到模型的延迟。

本机自有窗口适合用 PrintWindow 跑通测试。未来优先试验 Windows Graphics Capture 的窗口源和实际捕获延迟。mss 已安装，但它按屏幕区域采样，遮挡窗口可能进入画面，未用于本次专用窗口测试。游戏的 GPU 渲染、全屏和遮挡行为仍待验证。 [Microsoft PrintWindow 文档](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow) · [Microsoft Windows Graphics Capture 文档](https://learn.microsoft.com/en-us/windows/apps/develop/media-authoring-processing/screen-capture)

## 安全控制实测

测试输入由定向 Win32 消息发给本进程的专用窗口，发送前检查目标是否处于前台。整个过程只操作测试窗口内部的模拟键状态。该路径尚未验证系统级键鼠注入或游戏输入兼容性。

| 检查 | 结果 |
| --- | --- |
| 键盘与鼠标 | 分别测 20 次键盘按下/释放、鼠标按下/释放。失焦测试场次的按下响应中位数分别为 0.0093 ms 和 0.0089 ms。测量的是本地同步消息从决策到窗口处理的时间。 |
| 前台限制和失焦 | 第二个专用窗口成为前台后，原窗口锁定停止，拒绝下一次按下，已收回模拟按键并确认收到 key-up。 |
| 异常释放 | 模拟 A 键按下后注入测试异常，收到 key-up，剩余模拟按键数为 0。强制终止和 OS 级模拟键释放尚未验证。 |
| 全局 F12 | 用户在专用窗口前台按下实体 F12 后，Windows 异步键状态轮询触发停止。实测日志为 `reason: global_F12`、`remaining: 0`、`received_key_up: true`。失焦后的停止行为已由独立失焦测试验证。 |

手动验证 F12 时，在 PowerShell 运行以下命令。四色窗口出现后保持前台，35 秒内按 F12（需要功能键组合的键盘使用 Fn+F12）。通过条件为输出 `reason: global_F12`、`remaining: 0` 和 `received_key_up: true`。

```powershell
cd D:\Detroit-AI
.\.venv\Scripts\python.exe phase2_probe.py input --mode f12 | Tee-Object phase2-results\input-f12.jsonl
```

## 订阅交互实测

`codex login status` 返回 ChatGPT 登录。第一次 `codex exec` 在沙箱内初始化本地状态数据库失败。随后在批准的系统权限下重试，CLI 内部仍使用只读沙箱。启动前移除了相关 API Key 和自定义端点环境变量，使用现有登录。未读取或记录登录凭据。

已实测单次双向文本往返。本地程序输出合成的 `idle` 状态，官方 CLI 接收后返回 `ACKNOWLEDGE`。适配步骤只接受这个精确文本，把它映射成白名单 JSON 指令，交回本地程序。程序验证条件并报告 `acknowledged`。没有向 Windows 窗口发送输入。 [Codex 官方认证文档](https://developers.openai.com/codex/auth/)

持续对话、图像输入、MCP 接入、时延上限和可用订阅额度仍待验证。使用订阅推理依赖网络。本次同步窗口消息时延不能用来估算模型往返或游戏 QTE 时延。

## 后续验收

下一阶段在专用窗口扩展安全验证，包括真正执行游戏输入之前的独立看门狗、焦点切换时的输入竞态和崩溃处理。正式游玩允许游戏自动保存。程序禁止直接编辑、删除或替换存档。若已有存档，开始新游戏前单独确认。
