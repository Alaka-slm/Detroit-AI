# 中文实况解说接口

## 试听与设置

在项目目录打开 PowerShell。

~~~powershell
.\.venv\Scripts\python.exe -m commentary.panel
~~~

用户已选定 Vivian。正式面板只提供 Qwen3-TTS 0.6B 的 Vivian 原生语速，可调应用音量、密度和演练间隔，默认健谈型、22 秒。历史试听引擎仅保留用于回归，加载失败会显示错误，不自动换声。

- 安静型仅播报线索、关键决定与紧急反应。自然型增加正常探索内容。健谈型也会在有新话题时主动聊天。普通解说的初始最短间隔依次由优先级门槛和 15、12、7 秒基准约束。
- 面板演练间隔可调，选择范围 14 至 30 秒。Vivian 普通动态发言另设至少 14 秒、至少上句合成耗时 1.25 倍的门槛。独立模型交互由 ChatSchedule 综合模式、话题、对白、积压和延迟调节。主动请求限一个待答，失败后至少等待 30 秒。决策请求不等待发言资格。
- 「启用解说」与「静音」控制本程序的播放，不修改系统音量。独立音量作用于生成的 PCM，当前句播完后应用新的音量，静音立即请求中止。F12 会停止播放并清空队列。松开 F12 后点击「重新启用」解除锁定。

## Vivian 常驻接入

以 `with Resident(8, gentle=True) as synth` 管理本机生命周期，在块内创建 `Session(path, run, synth, emergency)`，退出前务必 `session.close()`。Resident 来自 commentary.vivian，使用本地 audio.cpp 0.9.9 CPU 版和选型时转换的 GGUF。仅监听 127.0.0.1 的临时端口，使用结束立即退出。默认不上传文字或音频。面板不启动控制器。

Session.observe 从当前场景的导航和 QTE 增量事件触发少量白名单反应。明确确认的事件用 `session.audio.react(kind, event_id, scene, observed, "confirmed")`，其中 observed 为事件发生时的 time.monotonic()，时间窗 800 毫秒。只在上游确认对应事实后调用。事件类别与文案见 commentary/reactions.py。相同事件与已播文案抑制 180 秒，同类冷却 22 秒，跨类至少 3 秒。缓存仅提供简短反应。情节分析和选择使用 Session.accept 中已通过票据校验的当次回答。

独立生产线程最多保留一个待合成请求和一个进行中的请求。已收到的合适文案可在对白期间准备，播放前复核场景、时间和对白。切换场景、停用或急停会使未返回的任务失效。不会为了等解说延长动作授权。短时限请求可能来不及播完，调用方应接受静默。设备播放用 waveOut，每 4 毫秒轮询取消。缓存文件 SHA-256 与文本启动时核对。复测命令和音频见 [专项报告](PHASE_7B_REPORT.md)。

## 数据接入与对白

Session.observe(scene, vision_state, pilot) 消费第四阶段结构化状态（status、scene 或 ui、subtitles、timed_event），以及可选的第五、六阶段事件。字幕字段来自已有 Fusion 时间线的状态。调用方以当前场景及最新观测驱动，返回的事件带 source、kind、at 和优先级。读取前台安全锁时应继续使用原有流程。

- 有字幕、对话、限时选择、过场或不可靠画面时暂停输出。由新帧确认恢复后，保留 1.25 秒避让。正在说的句子中断，普通待播内容清理，较重要内容可以等到安静且仍未过期再播。
- 优先级从高到低为安全停止、urgent、choice、clue、analysis、explore、chat。较高优先级的紧急或重要句子可以抢占低优先级语音。入队最多 6 项。每句在场景、时限、F12 及对白检查下单独合成和播放。
- 安全锁、心跳或焦点处理仍由控制器执行。Session 观察到控制器锁定后也锁定语音。语音工作线程调用 TTS 和播放器。F12 另有本地轮询。合成中的工作可能完成本句，此时结果会被丢弃，后续不会播放。播放器取消检测的轮询间隔最多 10 毫秒，实际停止耗时受调度和驱动影响。
- 最近 180 秒对规范化台词去重，并在重开时载入最近已播完的台词。语义近似的改写还需要靠模型遵守提示和主题调度。突发机械 QTE 可用本地简短反应，机械成功或失败须由已有控制日志证明。
- 对白避让只使用已有字幕与视觉。没有打开输入设备，也沒有读取系统回放流。无字幕语音、游戏对白起点和 OCR 滞后都需要在未来实机验收。

## 一次联合回复

在 Python 中由高层消费者创建 Ticket(scene, epoch, event, deadline)，deadline 使用 time.monotonic() 同源的截止时间。Session.request(ticket, observation, event, priority) 返回候选提示或 None。必需的动作决策可传 decision=True，独立于语音开关，同时仍经过场景、急停、有效期和单请求检查。不要从实时控制线程发起网络操作。

应按联合 JSON 的 schema 返回以下字段。action 是高层动作名称，target 和 authorize 描述目标及显式授权。goal 是当前目标。commentary 可为空，emotion 提供口语语气，priority 表示解说优先级。updates 包含来源为模型的推测和待证实条目。observe 表示是否还需观察。

~~~json
{
  "action": "OBSERVE",
  "target": "灯塔档案",
  "authorize": false,
  "goal": "查清便签来源",
  "commentary": "号码对上了，我想再看看这张便签从哪儿来。",
  "emotion": "好奇",
  "priority": "clue",
  "updates": [
    {"key":"note-link","category":"clue","kind":"inference","text":"纸条可能与这扇门有关","confidence":0.7}
  ],
  "observe": true
}
~~~

Session.accept(ticket, current, response, elapsed) 重新校验场景、代次、事件和时限，只接收本会话发出的票据一次。返回待其他模块验证的高层意图和提交回执。导航参数、动作时限、窗口安全以及限时选择的具体选项必须由原有控制协议验证。语音优先级不能授权任何动作。加入真实游戏前需要实现并测试外部适配层。SubscriptionClient 默认仅允许一次请求，需显式构造并在后台线程调用，参见 commentary/codex_probe.py。

## 本地复测

~~~powershell
.\.venv\Scripts\python.exe -m unittest test_commentary test_navigation test_qte test_vision test_controller
.\.venv\Scripts\python.exe -m commentary.smoke
.\.venv\Scripts\python.exe -m commentary.bench --engine windows --samples --seconds 600
.\.venv\Scripts\python.exe -m commentary.bench --engine kokoro --samples --seconds 600
~~~

长测默认使用定时静音输出，仍合成真实音频并模拟其播放时长。单独的 commentary.playback_probe 会向默认扬声器短暂低音量播放，测试中断。订阅探针只用于明确指定的一次验证，不在面板或长测中自动运行。
