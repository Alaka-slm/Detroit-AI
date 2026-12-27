# 真实视觉适配接口 · 8B1

用途为单帧语义定位、局部连续跟踪及复核。此层无硬件发送接口，不决定剧情，不执行交互。离线回放只需双击 [Launch-8B1.cmd](Launch-8B1.cmd)。右侧点选目标可单独显示，再点图像复原。F12 关闭面板。不会重新捕获、启动游戏或发送请求。

## 数据通路

1. 第四阶段 Frame.image 为窗口物理像素 BGR。真实暂停探针仅对路径、句柄、进程核验过的 WGC 窗口读取。独立的只读实例允许后台观察，正常捕获器的前台限制未修改。真实输入始终禁止。探针不能当作通用自动暂停、自动恢复或常驻采集器。
2. [keyframes](adapt/keyframes.py) 的 observe 使用官方 App Server，隔离临时线程，只送一张 localImage 和短要求，无历史、无工具。模型负责场景、人物候选、环境、物品、门和路线、调查建议。action 只是文字建议。真实可控性和路线能否通过都不能由框证明。
3. [tracking](adapt/tracking.py) 的 Tracker 接收 BGR 和单调递增帧号。seed 只接收模型目标，update 处理后续像素。半分辨率背景光流和局部双向 LK 通过仿射内点估计运动，初始外观相关性用于拒绝漂移。没有相机内参、深度或角色世界坐标。
4. [review](adapt/review.py) 的 Review.poll 由跟踪线程调用。单工作线程负责低频模型复核。未发送请求只保留最新帧，通常间隔至少 1.5 秒，切镜头立即失效旧世代。等待期间无移动建议。只接纳同代、未过期、与当前灰度像素最大差不超过 2 的结果，动态场景可能反复被拒。默认 TTL 15 秒，异常由上层安全停止处理。close 取消未开始的任务，不重放历史动作。
5. authorized_provider 只接受明确列出的现有原创图和已核实的暂停静帧。校验路径、摘要和像素。默认离线，未列入的图片返回不确定。显式 online 模式缺缓存才调用模型。订阅登录、5% 预留、额度未知停发和独立事务计数复用 8A 的保护逻辑。B1 计数另存，硬上限沿用更保守的 10 次。当前已计 5 次，无自动轮询。
6. [nano](adapt/nano.py) 仅提供低频类别候选，模型权重按 SHA-256 验证，只用 CPU。不得把检测器类别或最高分直接当作玩家。背景变化、相机估计和卡住均为二维线索。

## 坐标与字段

标准结果以整帧左上为原点，右和下为正。模型传输层使用 0 到 1000，normalize 仅执行一次，内部使用 0 到 1。框按左、上、右、下排列。框右下边界可到宽高，实际点索引截到最后一个像素。ROI 相对坐标须先乘 ROI 宽高、加 Frame.origin，再除以整帧宽高。Screen(width,height,dpi,origin) 的 origin 为客户区在屏幕上的物理偏移。logical 输出本显示器 96 DPI 等效值，normalized 做逆变换。跨 DPI 屏幕必须重建参数。本机 1920×1080、120 DPI 的画面中心为物理 (960,540)，零偏移逻辑 (768,432)。不从此接口生成鼠标输入。

以下为规范化字段示意。空框加空中心表示未知，不会将目标放到画面中央。

```json
{
  "scene": "室内",
  "action": "重新观察通道",
  "review": true,
  "targets": [
    {"name":"可能的入口","kind":"route","box":[],"center":[],"confidence":0.4,
     "interactable":"unknown","direction":"右侧","review":true}
  ]
}
```

类别有 player_candidate、person、item、furniture、door、route、inspect、unknown。interactable 只表示 yes、no 或 unknown。允许只有中心点。低于 0.75、待复核、越界、过小或纹理不足时拒绝初始化。检测器的 confidence 与跟踪器的 quality 分别是语义自评和模板相关性，不能互换。跟踪成功返回 box、features、background_features、camera、change、quality。camera 为中心处横纵像素位移和背景尺度估计，无法估计时为 null。

lost、cut、appearance、out_of_view、obscured、possible_obstacle_or_lock 等状态清空框，要求重观察。连续五次发出模拟移动建议却无有效净位移时停止，无法区分墙、冻结和禁行。correction 仅输出模拟画面转向及靠近建议。calibration.experiment 的小幅试移只限原创建模环境，不允许在实机上尝试。

## 可复现实验

在项目根使用现有虚拟环境。下列命令均不需要新增模型回合。数据文件留在本机忽略目录，缺录制结果时停止。Windows OCR 需要正常交互式会话。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m adapt.prepare
.\.venv\Scripts\python.exe -X utf8 -m adapt.evaluate
.\.venv\Scripts\python.exe -X utf8 -m adapt.audit
.\.venv\Scripts\python.exe -X utf8 -m adapt.audit --roi
.\.venv\Scripts\python.exe -X utf8 -m adapt.legacy_walk
.\.venv\Scripts\python.exe -X utf8 -m adapt.panel --export
.\.venv\Scripts\python.exe -X utf8 -m unittest test_adapt test_phase8 test_navigation test_vision test_qte
```

评估器持有真实框、相机参数和位置，仅把图像与公开模拟控制回调传给观察和控制逻辑。评分代码与适配层为分模块隔离，并非操作系统安全沙箱。旧 navlab.world、navigation、play 和 qte 的带标记逻辑仍供原有演练使用，不是实机后端。

## 首次体验隔离

[isolation](adapt/isolation.py) 在 private-local 下按 development、simulation、adaptation、formal 分域，每个 sessions 子目录含独立 UUID、scope 和 SQLite。scoped 拒绝路径穿越、跨域、重解析点、数据库硬链接或其他运行的记录。fresh 创建独立空库。正式首次启动只能通过 new_formal_session 建立新库、新工作目录和新临时线程，不复用测试人格、任务、摘要、模型对话、测试图片或 B1 分析结果。保留通用视觉算法、手柄参数与 Vivian 配置。该接口没有启动实机或创建控制器。正式续玩认证和恢复需另行设计。隔离依赖调用边界，不能阻止同一 Windows 用户主动复制数据。
