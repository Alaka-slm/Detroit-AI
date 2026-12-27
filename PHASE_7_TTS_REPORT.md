# 第七阶段补充验收 · 高自然度中文语音

2026-12-27 ｜ 本地离线合成 ｜ 正式音色待试听

本次把普通话实况的自然程度放在选型首位。试听使用用户提供的五段原台词及模型预设音色。场景依次为发现线索、惊吓、笑着自嘲、犹豫和兴奋聊天。各段之间加入 0.85 秒静音方便比较，合成耗时和实时率统计不包含这段静音。没有提供任何参考音频、克隆真人或操作游戏。现有语音控制模块未改动。

## 试听和性能

<!-- MEASUREMENTS -->

### 计时与资源口径

- 首段 PCM 可用耗时从提交当前台词到官方 Python 调用返回完整波形。这个路径一次返回整句。流式首包和扬声器端到端延迟未测。连续生成按单进程、单模型、顺序处理各条台词，模型加载单独计时。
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
.\.venv-tts\Scripts\python.exe -m tts_lab.audition 0.6B --precision bf16
.\.venv-tts\Scripts\python.exe -m tts_lab.audition 0.6B --precision int8 --smoke
~~~
