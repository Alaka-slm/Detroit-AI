# Detroit-AI

让 AI 只通过**屏幕画面**和**正常输入设备**（虚拟 Xbox 手柄 / 键鼠）观察、推理并逐步自主游玩《底特律：变人》的实验项目。

> 本项目仍处于早期开发阶段。全自动通关、可用性、延迟与兼容性均**不作保证**，必要时停在人工监督模式。

## 原则与边界

- 只以屏幕画面和正常输入作为游戏接口：**不读写游戏内存、不修改游戏文件**，不编辑、删除或替换存档。
- 不搜索攻略、剧情或结局，剧情选择只依据本次游玩的现场观察。
- 不购买或调用额外付费 API，决策优先使用已有的 Codex 订阅。
- 安全优先：紧急停止（F12）独立于模型推理，随时可触发并释放全部输入；输入只在目标窗口处于前台且身份校验通过时生效，失焦、心跳丢失或动作过期即锁定。

## 进度

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 1 | 环境检查 | ✅ 已完成（[ENVIRONMENT_REPORT.md](ENVIRONMENT_REPORT.md)） |
| 2 | 运行环境、专用窗口捕获与输入安全测试 | ✅ 已完成（[PHASE_2_REPORT.md](PHASE_2_REPORT.md)） |
| 3 | 虚拟 Xbox 控制层与安全底座 | ✅ 专用窗口验收完成（[PHASE_3_REPORT.md](PHASE_3_REPORT.md)） |
| 4 | 感知与离线测试（截帧、裁剪、坐标映射、OCR 评估） | ⏳ 待开发 |
| 5 | 决策闭环：观察 → 状态 → 决策 → 有界动作 → 再观察 | ⏳ 待开发 |
| 6 | 游戏内输入兼容性、帧率与 QTE 成功率试验 | ⏳ 待开发 |
| 7 | 渐进自主运行，含实时中文语音实况解说（本地免费 TTS） | ⏳ 待开发 |

完整规划见 [PROJECT_PLAN.md](PROJECT_PLAN.md)。

### 已验证的关键数据（第三阶段）

- 本地指令到独立进程读到虚拟 Xbox 手柄状态：平均 **5.39 ms**，P95 **6.36 ms**（100 个样本）。
- 全部按键、双摇杆、扳机、组合键均通过独立 XInput 读取器验收。
- 实体 F12 停止、失焦、心跳丢失、动作超时、异常与强制结束进程均能使输入归零或设备移除。

## 目录结构

```
controller/              本地控制器
  actions.py             动作（JSON）解析与校验
  engine.py              安全与时序规则：过期、心跳、QTE 优先级、锁定
  backends.py            输出后端：sim / keys / xbox
  runtime.py             独占输出的工作进程与窗口目标校验
  panel.py               测试面板与 JSON Lines 接口入口
  xinput_reader.py       独立 XInput 读取器（验收用）
  xbox_acceptance.py     虚拟 Xbox 设备验收
  prepare_vgamepad.py    vgamepad 校验与部署
phase2_probe.py          第二阶段捕获与输入探针
test_controller.py       控制器自动化测试与基准
CONTROLLER_INTERFACE.md  控制器使用说明与 JSON 动作协议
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
