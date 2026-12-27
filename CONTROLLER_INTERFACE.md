# 本地控制器接口

## 启动测试面板

在 PowerShell 执行：

```powershell
cd D:\Detroit-AI
.\.venv\Scripts\python.exe -m controller.panel --mode sim
```

点击「手动启用」，再点击「运行组合演示」。面板展示控制器状态、按键、摇杆、扳机、当前动作及步骤，以及本地指令从接收到首个调度周期的耗时。按 F12 或点击「停止」会锁定输出。重新启用前，保持面板在前台并松开 F12。

| 模式 | 用途 |
| --- | --- |
| `sim` | 在内存中更新状态。 |
| `keys` | 向专用面板的接收区域定向发送 Win32 消息。左摇杆按阈值映射 WASD，右摇杆映射客户区鼠标位置，扳机按阈值映射左右鼠标键。方向键、空格、Esc、E、F、Q、R、Enter、Tab、Shift、Ctrl 的映射见 `controller/backends.py`。此阶段的映射用于面板验证。 |
| `xbox` | 手动启用后创建一个虚拟 Xbox 360 控制器。要求用户先批准并单独安装 ViGEmBus。该设备由系统枚举，其他程序也可能读到其状态。控制器失焦停机时先归零，再尝试移除设备。 |

## JSON Lines

由本地客户端启动 `python -m controller.panel --mode sim --jsonl`，用子进程的 stdin 写入单行 UTF-8 JSON 并 flush，持续消费 stdout 的状态快照。该接口不监听网络。操作者仍需在窗口内手动启用。JSON 端拥有动作、心跳、停止能力。启用、改变后端、改变目标窗口均不是 JSON 操作。

| 消息类型 | 字段与行为 |
| --- | --- |
| `heartbeat` | `sent_ms` 为当前 Unix 毫秒，例如 Python 的 `time.time_ns() // 1_000_000`。客户端建议每 100 ms 发送一次。消息到达时最多可有 200 ms 的年龄。启用后没有持续心跳，最多约 400 ms 后锁定。 |
| `action` | 一条包含动作 ID、发送时间、过期时间、步骤的组合指令。两条指令的 `issued_ms` 必须严格递增。 |
| `stop` | `{"type":"stop"}`。主动停止并锁定。 |

示例中的时间戳是示意。发送前用当前 Unix 毫秒覆盖 `issued_ms`，再用它加 1500 填写 `expires_ms`。传输时把整个对象序列化为一行。

```json
{
  "type": "action",
  "id": "look-and-tap",
  "priority": "normal",
  "issued_ms": 1800000000000,
  "expires_ms": 1800000001500,
  "steps": [
    {"op": "move", "ms": 250, "state": {"left": {"angle": 90, "strength": 0.75}}},
    {"op": "hold", "ms": 120, "state": {"buttons": ["A", "LB"], "lt": 0.4, "rt": 1}},
    {"op": "tap", "ms": 50, "count": 3, "gap_ms": 70, "state": {"buttons": ["X"]}},
    {"op": "spin", "ms": 500, "side": "right", "angle": 0, "sweep": 360, "strength": 0.6}
  ]
}
```

- 每一步使用完整状态。未给出的控件回到中立。按键名称为 `A B X Y LB RB UP DOWN LEFT RIGHT START BACK LS RS`，支持同时按下。LT、RT 为 `lt`、`rt`，范围为 0 至 1。十字键可以斜向组合（例如 `UP` 与 `RIGHT`）。
- 双摇杆以度数和 0 至 1 的力度表示。0° 向右，90° 向上，180° 向左，270° 向下。`hold` 立即设置状态，`tap` 在每次按下后插入中立间隔。`move` 以平滑曲线过渡到指定摇杆位置，其他控件立即采用该步设置。`spin` 按指定角度扫过，负值顺时针。要平滑回中，可在序列末尾添加 `{"op":"move","ms":150,"state":{}}`。序列结束自动回中并释放。
- 单个动作最多 32 个输入步骤、64 个展开步骤和 5 秒计划时长。每步最短 10 ms。`tap` 最多 25 次，间隔至少 10 ms。过期窗口最多 6 秒，建议覆盖动作时长和调度余量。轮询目标约 5 ms，实际精度取决于 Windows 调度；特别短的步进需要真机验证。
- `"priority":"qte"` 使用独立的高优先级队列，可替换运行中的普通动作。替换时先归零，旧动作不会恢复。普通动作不能打断普通动作或 QTE，运行中的 QTE 也不会被另一条 QTE 替换。F12、失焦和超时优先于动作。该通道仅预留执行能力。
- stdout 状态包括 `armed`、`connected`、`reason`、`active`、`step`、`last_command`、`latency_ms`、`sampled_ns`、`notice` 与完整控制器 `state`。可用 `last_command` 和 `result` 判断最近接收的动作。状态为周期快照，可能跳过中间帧。语法错误、无效消息类型、队列溢出或 EOF 会锁定输出。结构不合法或已过期的动作会拒绝执行，可从 `notice` 观察。

## 测试命令

```powershell
.\.venv\Scripts\python.exe test_controller.py
.\.venv\Scripts\python.exe test_controller.py --benchmark
.\.venv\Scripts\python.exe -m controller.xinput_reader
```

面板集成测试会打开专用窗口并自动运行，期间保持窗口在前台：

```powershell
.\.venv\Scripts\python.exe -m controller.panel --mode sim --smoke
.\.venv\Scripts\python.exe -m controller.panel --mode keys --smoke
.\.venv\Scripts\python.exe -m controller.panel --mode sim --smoke --smoke-check focus
.\.venv\Scripts\python.exe -m controller.panel --mode sim --smoke --smoke-check lease
.\.venv\Scripts\python.exe -m controller.panel --mode sim --smoke --smoke-check ttl
```

Xbox 设备验收使用独立读取进程，要求开始前所有 XInput 槽位均空闲。只在游戏关闭的专用窗口复测：

```powershell
.\.venv\Scripts\python.exe -m controller.xbox_acceptance
.\.venv\Scripts\python.exe -m controller.xbox_acceptance --f12
```

F12 模式中，点「开始 F12 验收」后保持窗口在前台，再按 F12。第三方应用也可能看到虚拟设备，验收期间避免同时运行会读取手柄的应用。读取器在状态变化时记录独立的单调时钟、槽位、包号、按键位掩码和原始轴值。可单独运行 `python -m controller.xinput_reader --seconds 90` 观察设备。真实延迟以本地指令收到到独立进程首次读取其状态计算。
