# Detroit-AI

让 AI 只通过**屏幕画面**和**正常输入设备**（虚拟 Xbox 手柄 / 键鼠）观察、推理并逐步自主游玩《底特律：变人》的实验项目。

> **当前状态：第八阶段准备工作已完成，等待第九阶段（正式首次游玩）指令。** 控制、视觉、QTE、导航、记忆和中文解说已在原创模拟环境中联合验收，虚拟 Xbox 手柄已在真实游戏菜单中验证可用；真实剧情中的角色控制、镜头、QTE 等尚未测试。全自动通关、可用性、延迟与兼容性均**不作保证**，必要时停在人工监督模式。

## 原则与边界

- 只以屏幕画面和正常输入作为游戏接口：**不读写游戏内存、不修改游戏文件**，不编辑、删除或替换存档。
- 不搜索攻略、剧情或结局，剧情选择只依据本次游玩的现场观察。
- 不购买或调用额外付费 API，决策使用已有的 Codex 订阅（GPT-6.1 Terra Low）；任一额度窗口剩余不超过 5% 时停发新请求。
- 存档保护：游玩前对存档做快照与 SHA-256 核验，程序从不直接写入存档；正式游玩使用独立新会话和空记忆库，不带入开发或模拟经历。
- 安全优先：紧急停止（F12）独立于模型推理，随时可触发并释放全部输入；输入只在目标窗口处于前台且身份校验通过时生效，失焦、心跳丢失或动作过期即锁定。

## 进度

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 1 | 环境检查 | ✅ 已完成（[ENVIRONMENT_REPORT.md](ENVIRONMENT_REPORT.md)） |
| 2 | 运行环境、专用窗口捕获与输入安全测试 | ✅ 已完成（[PHASE_2_REPORT.md](PHASE_2_REPORT.md)） |
| 3 | 虚拟 Xbox 控制层与安全底座 | ✅ 专用窗口验收完成（[PHASE_3_REPORT.md](PHASE_3_REPORT.md)） |
| 4 | 实时视觉、OCR、字幕时间线与只读面板 | 基础版已交付，实机部分验证（[报告](PHASE_4_REPORT.md) · [接口](VISION_INTERFACE.md)） |
| 5 | 本地实时 QTE 与限时决策接口 | 模拟验证，真实 XInput 与游戏待测（[报告](PHASE_5_REPORT.md) · [接口](QTE_INTERFACE.md)） |
| 6 | 自主导航、探索与交互 | 原创模拟环境验收完成（[报告](PHASE_6_REPORT.md) · [接口](NAVIGATION_INTERFACE.md)），实机待测 |
| 7 | 长期记忆与实时中文解说 | ✅ 本地和原创模拟验收（[报告](PHASE_7_REPORT.md) · [记忆](MEMORY_INTERFACE.md) · [解说](COMMENTARY_INTERFACE.md)） |
| 7+ | 中文语音选型与性能：Qwen3-TTS 0.6B · Vivian 女声 | ✅ 音色已选定，动态合成 RTF 约 1.7，采用缓存反应 + 异步合成（[选型](PHASE_7_TTS_REPORT.md) · [7B 实测](PHASE_7B_REPORT.md)） |
| 8A | 自主实况综合模拟验收 | ✅ 真实 Codex 在原创场景《雾港最后一班船》连续 10 轮决策完成任务，30 分钟压力测试通过（[报告](PHASE_8A_REPORT.md) · [决策](PHASE_8A_DECISIONS.md) · [稳定性](PHASE_8A_STABILITY.md) · [恢复](PHASE_8A_RECOVERY.md)） |
| 8B1 | 存档保护与真实视觉只读适配 | ✅ 存档快照核验，真实暂停菜单捕获与 OCR（[报告](PHASE_8B1_REPORT.md) · [存档保护](SAVE_BACKUP_REPORT.md) · [视觉接口](REAL_VISION_INTERFACE.md)） |
| 8B2 | 真实菜单控制与设置检查 | ✅ 游戏识别虚拟 Xbox，方向键 / 摇杆 / A / B 菜单操作验证（[报告](PHASE_8B2_REPORT.md) · [手柄配置](GAME_CONTROLLER_PROFILE.md) · [游戏设置](GAME_SETTINGS_REPORT.md)） |
| 8B3 | 正式游玩前最终准备 | ✅ 准备面板、隔离配置、资源与暂停策略（[报告](PHASE_8B3_REPORT.md) · [就绪检查](FINAL_READINESS_REPORT.md) · [启动说明](FORMAL_START_GUIDE.md)） |
| 8B4 | 录像与发布准备 | ✅ OBS 本地录像在真实主菜单验证：1080p30、NVENC、三轨音频路由、30 分钟自动分段、无损转 MP4（[报告](PHASE_8B4_REPORT.md)） |
| 8B5 | 开播前录制复核 | ✅ Vivian 独立播放进程与 OBS 联测，主菜单 + 录像 + 语音 + OCR 同时运行 32 秒（CPU 平均 14%、GPU 平均 69%）；游戏对白与配乐无法分轨（[报告](PHASE_8B5_REPORT.md)） |
| 8B6 | 最终开播验收 | ✅ 专用 OBS 手动配置完成，Vivian 新解说在真实主菜单播完；订阅额度保护未放行，正式开场白待生成（[报告](FINAL_LAUNCH_REPORT.md)） |
| 9 | 正式首次游玩：受监督观察 → 逐项接入实机控制 | ⏸ 等待指令 |

完整规划见 [PROJECT_PLAN.md](PROJECT_PLAN.md)。

### 已验证的关键数据

- **手柄延迟**：本地指令到独立进程读到虚拟 Xbox 状态，平均 **5.39 ms**，P95 **6.36 ms**（100 个样本）；真实游戏菜单中 15 个目标包平均 3.16 ms。
- **安全停止**：实体 F12、失焦、心跳丢失、动作超时、异常与强制结束进程均能使输入归零或设备移除。
- **模型决策**：Codex 订阅（Terra Low）单次往返平均 2.17 秒，P95 2.37 秒；原创场景 10 轮决策全部有效。
- **模拟导航**：预留种子 120 次任务到达 119 次，46 次人为阻滞全部脱困。
- **长时稳定**：30 分钟模拟压力测试，13,128 帧、78 次导航、78 次 QTE、69 条语音，语音队列无积压。

## 目录结构

```
controller/     虚拟 Xbox / 键鼠控制器：动作校验、安全调度、F12 急停、XInput 验收
vision/         实时视觉：指定窗口捕获、动态 ROI、OCR、字幕时间线、只读面板
qte/            本地 QTE 识别与限时反应
navigation/     自主导航：视觉闭环、镜头重定位、拓扑记忆、受阻恢复、交互
navlab/         原创导航模拟环境与评测
commentary/     长期记忆（SQLite）、实时中文解说队列、对白避让、Vivian 语音播放
tts_lab/        本地 TTS 试听、调参与性能测试
play/           第八阶段主程序：原创模拟场景、正式游玩策略、检查点、控制租约、OBS 录制
adapt/          真实游戏只读适配：存档核验、菜单、暂停检测、人物跟踪、标注面板
test_*.py       各模块自动化测试
Launch-*.cmd    一键启动：8A 模拟面板 / 8B1 标注面板 / 正式游玩控制台 / 专用 OBS
*_INTERFACE.md  各模块接口说明；PHASE_*_REPORT.md 为各阶段验收报告
```

## 快速开始

环境：Windows 10/11 x64，Python 3.12。

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

运行测试与模拟面板：

```powershell
.\.venv\Scripts\python.exe test_controller.py
.\.venv\Scripts\python.exe -m controller.panel --mode sim
```

在面板中点「手动启用」，再点「运行组合演示」。按 **F12** 或点「停止」随时锁定输出。

观看原创场景的自主游玩演示：双击 `Launch-8A.cmd`，默认使用本地模拟决策（不消耗订阅额度），点「启动自主游玩」。正式游玩控制台为 `Launch-Formal.cmd`，使用前请先阅读 [FORMAL_START_GUIDE.md](FORMAL_START_GUIDE.md)。录像用 `Launch-OBS.cmd` 打开项目专用的便携 OBS 配置（只采集游戏窗口和 Vivian 语音，不含桌面、麦克风、摄像头），在 OBS 里手动开始 / 停止录制，自主游玩程序不会控制 OBS。

`xbox` 模式需要先单独安装 [ViGEmBus](https://github.com/nefarius/ViGEmBus/releases)（系统级驱动，安装、卸载与影响说明见 [PHASE_3_REPORT.md](PHASE_3_REPORT.md)），并用 `controller/prepare_vgamepad.py` 部署校验过的 vgamepad 运行库（它不在 `requirements.txt` 中）。

## 动作接口

控制器通过子进程 stdin/stdout 的 JSON Lines 通信，不监听网络。示例：

```json
{"type":"action","id":"look-and-tap","priority":"normal","issued_ms":1800000000000,"expires_ms":1800000001500,
 "steps":[{"op":"move","ms":250,"state":{"left":{"angle":90,"strength":0.75}}},
          {"op":"tap","ms":50,"count":3,"gap_ms":70,"state":{"buttons":["X"]}}]}
```

支持 `hold` / `tap` / `move` / `spin` 四种步骤和 `qte` 高优先级队列，单个动作有步数、时长与过期上限。完整协议见 [CONTROLLER_INTERFACE.md](CONTROLLER_INTERFACE.md)。

## 声明

本项目为个人技术实验，与游戏开发商及发行商无关。游戏需玩家自行合法拥有，本仓库不包含任何游戏文件或资源。
