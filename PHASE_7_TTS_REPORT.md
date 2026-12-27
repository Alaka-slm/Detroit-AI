# 第七阶段补充验收 · 高自然度中文语音

2026-12-27 ｜ 本地离线合成 ｜ 正式音色待试听

本次把普通话实况的自然程度放在选型首位。试听使用用户提供的五段原台词及模型预设音色。场景依次为发现线索、惊吓、笑着自嘲、犹豫和兴奋聊天。各段之间加入 0.85 秒静音方便比较，合成耗时和实时率统计不包含这段静音。没有提供任何参考音频、克隆真人或操作游戏。现有语音控制模块未改动。

## 试听和性能

两种 0.6B 音色均完整生成五句，通过 24 kHz 单声道 PCM、有效长度和非静音检查。单句文件及原始请求见 [试听清单](phase7-tts-results/auditions/Qwen3-TTS-0.6B/manifest.json)。

| 0.6B GGUF Q8_0，CPU 四线程 | Vivian 女声 | Dylan 男声 |
|---|---:|---:|
| 试听文件 | [Vivian.wav](phase7-tts-results/auditions/Qwen3-TTS-0.6B/Vivian.wav) | [Dylan.wav](phase7-tts-results/auditions/Qwen3-TTS-0.6B/Dylan.wav) |
| 首句合成出完整 PCM | 9.98 秒 | 15.69 秒 |
| 冷启动到首次观察 WAV 数据 | 11.41 秒 | 17.39 秒 |
| 单句合成范围 | 7.79–18.90 秒 | 9.08–22.94 秒 |
| 五句连续生成，含加载与文件写出 | 65.06 秒 | 80.11 秒 |
| 成片语音，扣除拼接静音 | 28.48 秒 | 31.60 秒 |
| 合计 RTF，扣除加载 | 2.22 | 2.47 |
| 采样进程常驻内存峰值 | 4158 MiB | 4234 MiB |
| 系统剩余可用 RAM 最低采样 | 2708 MiB | 2614 MiB |
| 整卡显存采样范围 | 2713–2720 MiB | 2711–2736 MiB |

两套样本足以用于音色选择。当前离线整句方案生成速度只有约 0.40–0.45 倍实时速度，突发解说会落后，并且对同机游戏留出的 RAM 有压力。目前不宜直接接入实时解说队列。实时表现、发音和自然程度分开评估，听感以用户试听为准。

[Vivian 原始指标](phase7-tts-results/auditions/0.6B-native-q8-gguf-vivian-1-2-3-4-5/metrics.json) · [Dylan 原始指标](phase7-tts-results/auditions/0.6B-native-q8-gguf-dylan-1-2-3-4-5/metrics.json) · [1.7B 内存保护记录](phase7-tts-results/auditions/1.7B-native-q8/metrics.json)

### 硬件与精度

- 本机为 i7-10750H、16 GB RAM、GTX 1650 4 GiB。专项开始时整卡已有 3168 MiB 显存占用。所有合成固定在 CPU，保留 GPU 给游戏。没有测 CUDA FP16 或 BF16。CPU FP32 的权重占用估算超过当时的可用物理内存，未运行。
- 0.6B 官方 BF16 下载包为 2,498,386,873 字节，含编解码器。原生 PyTorch BF16 及局部 INT8 均完成模型加载，因首句长时间未返回而结束这两条路线。局部 INT8 用 x86 内核转换了 231 个投影，仍用 BF16 运行其他模块。便携运行时直接加载 Safetensors 的 Q8 测试生成前三句后因内存保护终止。
- 最终将同一份 Qwen 官方权重转换为约 1.71 GB 的独立 GGUF Q8_0，通过 audio.cpp 0.9.9 的 Windows CPU 版本运行，保留敏感音色嵌入和码本 BF16。实际语音使用预设 Vivian 和 Dylan，台词原样提交。没有使用参考语音。
- 1.7B 实际尝试了 audio.cpp 发布者提供的 2,817,055,200 字节 Q8_0 文件。启动批次采样常驻内存达到 5225 MiB，整机可用内存最低 106 MiB，内存保护终止了本次子进程。未生成任何一段，暂无原生风格指令的本机试听及 RTF。原版 checkpoint 页面标注约 4.52 GB，未重复尝试更重的原版。整机显存样本约 2859 MiB，内存停止原因来自 RAM。[1.7B 官方权重](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice/tree/main) · [Q8_0 发布来源](https://huggingface.co/audio-cpp/audio.cpp-gguf/tree/main/Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF)

### 计时与资源口径

- 表中首句 PCM 耗时来自通过 CLI 的离线请求计时，一次返回整句。另列从冷进程启动到首次观察 WAV 数据就绪的耗时。流式首包和扬声器端到端延迟未测。连续生成按同一进程、同一模型顺序合成每种音色的五句，过程总时长含加载和文件写出。
- RTF 为合成墙钟时间除以生成的语音秒数，1.0 表示生成与播放等速。合计 RTF 按总合成时间除以总音频时长。
- 内存为合成进程定期采样的常驻集。显存采样来自 GTX 1650 整卡，包含后台应用。试听使用 PyTorch CPU 版，实际模型参数位于 CPU。游戏保持暂停，无法据此估计实际游戏帧率。
- 官方 0.6B 模型卡展示了风格指令示例，官方 Python 实现却明确清空 0.6B 的 instruct。本次 0.6B 以等文本、等参数比较自然韵律，1.7B 设计上支持原生中文风格指令。不能将台词情绪或标点带来的变化归为指令控制。[官方 Python 实现](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py) · [Qwen 官方仓库](https://github.com/QwenLM/Qwen3-TTS)

### 其他离线候选

CosyVoice 300M SFT 官方提供预设音色接口，适合进一步比较内存预算及普通话口语。Fun-CosyVoice 3.0 支持流式与风格指令。官方示例多依赖参考语音，本专项优先采用内置音色。两者本次只做文档调研，未生成试听。GGML 运行时已有 Q8_0 和 Q4_K_M 的 Qwen3-TTS 实验路径，编解码器与运行时开销仍要计入，Windows 本机性能要实测。[CosyVoice 官方 300M SFT](https://huggingface.co/FunAudioLLM/CosyVoice-300M-SFT) · [CosyVoice 项目](https://github.com/QwenAudio/CosyVoice) · [qwentts.cpp](https://github.com/ServeurpersoCom/qwentts.cpp)

## ChatGPT Plus 实时语音

| 路线 | 官方依据与本机验证 |
|---|---|
| ChatGPT Voice 与 Codex 桌面语音 | 官方帮助说明桌面语音能启动任务、询问进度与协调代理。Plus 的 Voice 依计划和账户开放，桌面语音文档没有把它描述为供本地程序持续嵌入的生产级 TTS。[ChatGPT Voice 官方帮助](https://help.openai.com/en/articles/20001274-chatgpt-voice) |
| Codex App Server 语音 | 官方源码定义了实验性的语音方法。本机 codex-cli 0.171.0-alpha.13.2 的默认 ClientRequest schema 未列出实时语音方法，experimental schema 列出 start、appendSpeech、appendText 等，实验通知包括音频输出。仅离线验证协议声明，未登录探测账户权限、开启语音会话或使用订阅额度。现有 Plus 能否可靠支持本项目持续调用，仍无实测或稳定支持承诺。[App Server 官方文档](https://learn.chatgpt.com/docs/app-server) · [官方协议源码](https://github.com/openai/codex/blob/main/codex-rs/app-server-protocol/src/protocol/v2/realtime.rs) |
| OpenAI Realtime API | 官方开发接口提供音频输入输出，但 API 用量和 ChatGPT 订阅分开计费。这条路线不符合本专项的费用约束。[Realtime 官方指南](https://developers.openai.com/api/docs/guides/realtime-conversations) · [官方计费说明](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform) |

## 复测入口

原始日志、独立环境、模型清单和 WAV 保留在项目目录。权重从 Qwen 官方 Hugging Face 仓库的固定提交下载，逐个核对大文件的官方 LFS SHA-256。

~~~powershell
.\.venv\Scripts\python.exe -m tts_lab.download_qwen 0.6B
.\.venv-tts\Scripts\python.exe -m tts_lab.native_audition 0.6B --gguf phase7-tts-results/models/audiocpp-0.6B/customvoice-q8.gguf --voice Dylan --clips 1 2 3 4 5
.\.venv-tts\Scripts\python.exe -m tts_lab.native_audition 0.6B --gguf phase7-tts-results/models/audiocpp-0.6B/customvoice-q8.gguf --voice Vivian --clips 1 2 3 4 5
.\.venv-tts\Scripts\python.exe -m tts_lab.assemble
~~~
