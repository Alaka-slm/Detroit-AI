# 中文实况解说接口

## 试听与设置

在项目目录打开 PowerShell。

~~~powershell
.\.venv\Scripts\python.exe -m commentary.panel
~~~

面板可选择音色、音量、语速、解说密度和演练间隔，可试听或运行原创演练。默认试音选项为 Windows 慧慧，解说密度为健谈型，最终音色由你试听后选择。

- 安静型仅播报线索、关键决定与紧急反应。自然型增加正常探索内容。健谈型也会在有新话题时主动聊天。普通解说的初始最短间隔依次由优先级门槛和 15、12、7 秒基准约束。
- 面板演练间隔可调，选择范围 5 至 30 秒。独立模型交互由 ChatSchedule 综合模式、有效话题、对白、队列积压和模型延迟调节。主动请求限一个待答，失败后至少等待 30 秒，模型仍繁忙时直接跳过闲聊。
- 「启用解说」与「静音」控制本程序的播放，不修改系统音量。独立音量作用于生成的 PCM，当前句播完后应用新的音量，静音立即请求中止。F12 会停止播放并清空队列。松开 F12 后点击「重新启用」解除锁定。
- [慧慧](phase7-results/samples/Huihui.wav)、[康康](phase7-results/samples/Kangkang.wav)、[Kokoro 女声](phase7-results/samples/zf_001.wav)、[Kokoro 男声](phase7-results/samples/zm_010.wav)。每个 WAV 都以同样的台词依次演示普通聊天、紧张、幽默与沉思。音色有各自的停顿和重音，实时情绪字段只对语速作小幅调整。
- Kokoro 模型需在 phase7-models/kokoro-int8-multi-lang-v1_1。从 [Sherpa-ONNX 官方模型页](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html)下载 kokoro-int8-multi-lang-v1_1.tar.bz2，提取到 phase7-models。参照其中的 LICENSE 使用。Windows 音色使用已安装的 WinRT 普通话组件。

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
