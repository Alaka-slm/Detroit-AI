# 第四阶段视觉接口

本模块只读，不连接手柄、键鼠注入器或决策器。默认演示完全使用自制画面。命令在项目根目录的 Windows PowerShell 运行，使用已配置的 Python 3.12 虚拟环境。Windows OCR 需要交互式桌面及已安装的简体中文 OCR 语言包。离线 RapidOCR 使用 CPU 和随包模型。

## 本地演示和测试

```powershell
Set-Location D:\Detroit-AI
.\.venv\Scripts\python.exe -m vision.live --demo --panel --seconds 15
.\.venv\Scripts\python.exe -m vision.live --demo --engine rapid --roi 0 0.68 1 0.32 --seconds 15
.\.venv\Scripts\python.exe -m unittest test_vision test_controller
.\.venv\Scripts\python.exe -m vision.benchmark fixture --seconds 4 --label controlled
.\.venv\Scripts\python.exe -m vision.benchmark windows --label clean
.\.venv\Scripts\python.exe -m vision.benchmark rapid --label clean
```

第一条演示循环六张自制界面。第二条只分析底部 32%，因此场景可能为 unknown。fixture 会短暂显示两个专用测试窗口。OCR 基准只读自制图片。运行一个 live 实例即可，多实例共享 latest.json。使用 F12 或 Ctrl+C 退出，重新启动需要手动执行命令。F12 不会让游戏自动暂停。

## 实机入口与限制

当前游戏已由用户暂停，不能自行继续、创建存档或确认设置。只有在明确获准的非剧情界面，才使用下列入口。程序不会启动游戏或抢回焦点。

```powershell
.\.venv\Scripts\python.exe -m vision.live --game --fps 15 --interval 0.45 --seconds 30 --panel
```

- 必须明确给出 --demo 或 --game。游戏源要求唯一可见窗口，标题为 Detroit: Become Human，进程路径为 D:\steam\steamapps\common\Detroit Become Human\DetroitBecomeHuman.exe。安装位置改变时先人工核实路径。仅使用窗口级 WGC，无桌面回退。HWND、PID、进程存活或窗口类校验失败时停机。
- 默认 15 FPS，上限 30，实际速率受游戏呈现、调度和负载影响。--seconds 0 表示持续运行。--interval 控制两次 OCR 提交的最短间隔，最低 0.15 秒。--max-age 默认 3 秒，过期结果丢弃。失焦、纯黑、断帧与大幅切换会清空旧识别。重新聚焦只恢复观察，不能启用控制。
- --panel 可选。面板置顶、点击穿透、不激活，最多约每 150 ms 更新一次。预览为当前帧，绿框来自最近有效 OCR，快速运动时可能错位。下方显示前七行，完整内容见 JSON。GPU 和显存来自 nvidia-smi 的第一张整卡，3 秒一次，失败显示横线。面板无法保证在所有独占全屏下可见。
- --roi 为相对全帧的 x y w h，原点左上，范围 0 到 1。使用 Per-Monitor V2 和 WGC 物理像素，125% 下不另乘缩放系数。坐标框为全图 [左,上,右,下]，可用 x-local = x-origin[0]、y-local = y-origin[1] 映射到裁剪图。
- 程序接口用 `with Source(fps=15) as src`，在运行中调用 `src.configure(10, (0, .68, 1, .32))` 可同时切换频率和裁剪。每次只取 `src.latest`，按 Frame.number 去重。Frame.image 为 BGR uint8，origin 为裁剪左上角，full_size 为原始宽高。先检查 src.valid()、src.focused()、src.closed，不得将裸帧当作允许输入的信号。
- 实时入口不存截图。诊断命令 vision.benchmark game 仅在明确加 --snapshot 时保存最后一张合规窗口图及其缩略图。vision.compare 只从本地读取本次留存的 startup.png 与 loading.png，缺少样本时请跳过。测试结果与字幕保存在被 Git 忽略的 phase4-results 下。默认无网络请求。

## 统一状态

live 将最新状态写入 phase4-results/latest.json，采用临时文件替换，周期约 125 ms，重要变化提前写入。该文件不是可靠消息队列。消费者须检查更新时间，进程意外中断时旧文件可能残留。每次启动生成独立的字幕时间线，停止时写入 stopped。下例为精简的模拟结果。

```json
{
  "time_ms": 1798370041628, "frame": 109, "frame_time_ms": 1798370041628,
  "size": [1280,720], "origin": [0,0], "demo": true, "focused": true,
  "status": "ok", "scene": "timed_choice", "scene_confidence": 0.65,
  "engine": "windows", "ocr_frame": 103, "ocr_time_ms": 1798370041160,
  "text": [{"text":"询问路线","box":[365,252,493,284],"confidence":null,
            "reads":1,"frame":103,"time_ms":1798370041160}],
  "names":["陈宁"], "subtitles":["天快黑了。"], "options":["询问路线","原地等待"],
  "objectives":[], "prompts":[], "timed_event":true, "change":0,
  "events":["repeated"], "text_events":[], "ocr_confidence":null,
  "needs_model":false, "fps":13, "visual_ms":1.17, "ocr_ms":23.47,
  "cpu_one_core":15.1, "rss_mib":68.2
}
```

| 字段 | 语义 |
| --- | --- |
| time_ms / frame_time_ms / ocr_time_ms | Unix 毫秒，分别为状态发布时间、采集时间、OCR 来源帧时间。耗时使用单调时钟。 |
| frame / ocr_frame | 当前源帧序号及文字来源序号，可不同。空结果允许 null。 |
| status | ok、unfocused、no_signal、black、static_or_frozen 或 stopped。超过 2 秒无帧为 no_signal，连续约 3 秒极少变化只是静止或冻结候选。 |
| scene | main_menu、settings、loading、cutscene、exploration、dialogue、timed_choice、investigation、qte、paused、chapter_end、unknown。后续可扩展 analysis.classify。 |
| text / reads | 原文、全图坐标、置信度、时间、帧号和连续匹配次数。近邻同文合并，1.8 秒内优先保留较高置信度文本，数字差异不模糊合并。 |
| scene_confidence / ocr_confidence | 前者为规则命中占位分 0.65，未知为 0，未经概率校准。后者为有效行分数均值。Windows 不提供行分数，返回 null。 |
| names / subtitles / options / objectives / prompts | 基于布局、冒号和中英文关键词的候选数组。timed_event 仅表示已识别的倒计时文字，false 不能排除限时风险。 |
| change / events | 降采样灰度平均绝对差归一到 0 至 1。scene_cut、camera_motion、repeated、revisited、lower_region_changed、black、static_or_frozen 均为启发式。 |
| text_events | new_subtitle、new_prompt、options_changed、objective_changed、scene_label_changed。 |
| needs_model | 低频分析建议。无信号、失焦、黑屏、疑似冻结、加载或无 OCR 时禁止。全局间隔 2 秒，同一语义 30 秒抑制。不会自动调用模型或授权动作。 |
| fps / visual_ms / ocr_ms | 最近 1 秒收到的帧数、当前帧到变化检测结束的毫秒数、最近一次 OCR 计算时间。cpu_one_core 以一逻辑核为 100%，rss_mib 为进程工作集。 |

## 时间线与模型

字幕候选出现时追加 start 记录，包含 start_ms、frame、names、text。替换、连续两次未检出、画面失效或正常停止时追加 end，按 start_ms 配对，end_ms 为最后识别时刻。异常强退可能只有 start。记录全部**已检出的**字幕，短于采样周期或 OCR 漏掉的内容无法恢复。时间线在本地保存，无自动上传。

vision.codex_probe 是单独的可选订阅验收工具，显式执行会使用三次订阅交互。它重新生成三张自制图，用已登录 ChatGPT 的官方 Codex CLI 依次读取，限制只读沙箱和 JSON Schema，上一轮只传结构化摘要。输出是观察建议，不进入控制层。日常回归不运行该工具。本阶段不需要 API Key。
