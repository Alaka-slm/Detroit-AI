# 导航接口 · 第六阶段

本接口仅用于原创模拟场景「灯塔档案馆」。输入为 640×480 的 BGR 模拟帧和高层计划，输出为内存手柄状态、探索摘要与事件。没有连接真实窗口、系统级输入或模型服务。参见 [控制器接口](CONTROLLER_INTERFACE.md)、[视觉接口](VISION_INTERFACE.md)、[QTE 接口](QTE_INTERFACE.md) 和 [验收报告](PHASE_6_REPORT.md)。

## 启动与复测

在项目根目录用 PowerShell 执行。各行可独立运行。

~~~powershell
.\.venv\Scripts\python.exe -m navlab.panel
.\.venv\Scripts\python.exe -m navlab.smoke
.\.venv\Scripts\python.exe -m unittest test_navigation test_qte test_vision test_controller
.\.venv\Scripts\python.exe -m navlab.evaluate --count 50
.\.venv\Scripts\python.exe -m navlab.evaluate --count 120 --final
~~~

面板默认锁定。点击「开始随机练习」运行单次任务。左侧显示模拟画面、目标和短路径，右侧显示光流、镜头、控制归属、授权、恢复次数、场景记忆和最近事件。F12、停止按钮、失焦或关闭窗口会中止任务。再次开始需手动点击。隐藏面板测试用模拟前台句柄，不需要切换窗口。

批处理使用内存环境和虚拟时钟，前台条件由测试环境提供。评测会覆盖本地 phase6-results 目录下对应的 development 或 holdout 文件。JSON 是汇总，JSONL 每行一项，失败项保留最后 10 帧的诊断记录。需要保留旧数据时先复制。

## 数据流与调用顺序

1. 使用 controller.engine.Engine 和 controller.backends.Simulated 构造控制器，提供前台与急停检查。用 navigation.pilot.Pilot(engine) 绑定。只在安全条件成立后调用 engine.arm()。第五阶段调度器限制后端为内存模拟。
2. 控制循环检查心跳并用 pilot.update(frame) 处理最新的 vision.capture.Frame。帧号严格递增，start 与 engine.clock() 同源，处理前后帧龄均须在 [0, 150) 毫秒。不要在控制循环等待模型或语音。
3. 在第一帧有效观察后读取 pilot.snapshot()，通过 JSON 序列化传给高层决策者。返回的 JSON 解析为字典后由控制线程调用 pilot.submit(plan)。格式错误、过期、越权、锁定或忙时抛出 ValueError。不要重发旧计划。
4. 持续更新帧。由模拟器应用 engine.state。完成或中断后重新观察，按需请求新计划。退出时在 finally 中调用 engine.stop("closed")。可运行的完整示例见 [Trial.step](navlab/evaluate.py)。

### 观察摘要

| 字段 | 意义 |
|---|---|
| scene / epoch | 画面上的场景标识和本次计划代次。接受计划及中断时更新代次 |
| status / ui | 执行状态及画面状态，如 executing、replan、human，或 choice、qte、blocked |
| camera / heading | 镜头响应推断与可见方向标识 0 至 3，未知时不推断世界朝向 |
| visible / prompt | 可见标记与通过模板复核的交互对象 |
| goal / area / visits / edges | 当前或最近目标、所在区域、进入次数及观察到的有向连接 |
| seen / unseen | 已见与未见的四个镜头方向 |
| known / pending / checked | 候选最近像素位置、观察时间和可信度，未查对象及已确认的交互 |
| doors / blocked | 门的像素位置和最近五处疑似受阻位置，附当时的方向与启发式可信度 |
| area_score / edge_score | 规则赋值的参考分数，未经概率校准 |

场景记忆在进程内按场景编号分开。目标再现时刷新，消失时降低可信度。像素原点在左上，横向向右、纵向向下。位置随镜头改变。禁止把像素点、方向色标或访问关系解释为已知的三维游戏坐标。高层应使用序列化的摘要副本，不直接修改内部字典。

### 短期计划

下面是协议示例。时间戳仅示意，使用时从最新摘要填入 scene、epoch，按同一控制器的 wall_ms() 生成时间。示例中的授权只涉及指定物品。

~~~json
{
  "scene": 70,
  "epoch": 0,
  "issued_ms": 1700000000050,
  "expires_ms": 1700000012050,
  "max_ms": 11000,
  "interrupt": ["safety", "scene", "choice", "dialogue", "cutscene", "qte", "expiry"],
  "steps": [
    {"op": "LOOK_AROUND"},
    {"op": "APPROACH_TARGET", "target": "folio"},
    {"op": "INVESTIGATE", "target": "folio", "authorize": true}
  ]
}
~~~

顶层七个字段均必填。场景范围 0 至 255，代次必须匹配。签发时间严格递增且不在未来。有效期最多 15000 毫秒，最大执行时长 50 至 15000 毫秒，以先到者为准，同时检查墙钟与单调时钟。中断项集合必须完整。每次 1 至 8 步。高层需保留发起观察时的代次与时限，禁止用新时间戳包装迟到的决定。

| op | 参数与行为 |
|---|---|
| OBSERVE | 用当前帧更新记忆并归零 |
| LOOK_AROUND | 先尝试拉远，再分段转动。最多四次转向，固定镜头提前结束 |
| APPROACH_TARGET | target 取 folio、lens、guide。逐帧跟踪，接近时减速。接近本身不授权按键 |
| EXPLORE_DIRECTION | angle 为 0 至 360 度，右 0、上 90、左 180、下 270。strength 为 0.1 至 1，pixels 为 2 至 160，以角色画面位移反馈结束 |
| INVESTIGATE | 仅 folio 或 lens，必须明确提供 authorize 为布尔真，匹配 A 提示 |
| INTERACT | 仅 guide，必须明确提供 authorize 为布尔真，匹配 Y 提示 |
| BACKTRACK | 朝最近一次进入区域的门返回，换区后停止。镜头方向与记录不符时请求重规划 |
| WAIT | ms 为 1 至 3000，等待期间输出归零 |
| REPLAN | 清除剩余步骤并请求新计划 |
| STOP | 首步为 STOP 的有效计划可抢占执行并锁定。紧急情况直接使用 F12 |

### 边界与恢复

- 高层决定目标、线索价值、方向、是否继续探索以及是否交互。本地只负责执行限定步骤。当前模拟客户端在任务开始时指定目标和授权，最多响应两次重规划。授权字段只表达上层决定，不能用作不受信任输入的身份认证。
- 每帧从地面掩膜、障碍轮廓和候选标记生成 5 像素网格，通过波前距离与视线检查选择短路径。常规摇杆向量每次变化上限 0.36，移动指令 70 毫秒，按键 40 毫秒。剩余期限不足 90 毫秒拒绝新输出。安全停止立即归零。
- 交互需要同时看见角色、指定目标、对应颜色及文字模板。投影校正后的距离至多 18 像素，其他候选须远至少 5 像素。最多两次接近修正，按一次后等匹配回执，超过 550 毫秒判失败。已经确认的目标不重复调查。
- 持续三次有效位移不足、两次反向或无可用路径触发恢复。依次停止观察、反向、调镜头、侧移、请求重规划、锁定等待人工。连续恢复超过 3 秒时停止。单场景观察动作有 10 次预算，最近五次进入只涉及两个或更少区域时请求重规划。等待重规划期间保持中立，正常观察下超过 3 秒仍无新计划则转人工。
- 安全锁优先于机械 QTE，其次为限时决定、移动、非必要动作。场景改变、剧情选择、对话、过场、禁行和遮挡会取消计划。镜头切换清空旧向量，屏幕方向指令作废，目标型步骤重新定位。只有模拟机械练习标记和匹配的 X 才进入第五阶段快速通道。QTE 结束后需新计划。
- 继承 F12、前台检查、400 毫秒租约、100 毫秒调度上限、动作过期和异常锁定。批处理按每帧 50 毫秒的模拟时钟推进，面板另检查真实调度间隔。内存模拟循环与生产环境独立看门狗的保障范围不同。

## 解说事件

pilot.memory.events 是最多 256 条的本地队列。每项包含 kind、单调秒数 at 和可选的 target、reason、level、heading 或 result。按事件复制后异步消费，禁止在控制线程合成或播放声音。

| 事件 | 可供解说使用的观察 |
|---|---|
| new_clue / new_person / target_reached | 新物品候选、新人物、达到接近条件 |
| possible_omission / hesitation | 离开区域时尚有候选、暂时无法定位目标 |
| lost / stuck / escaped | 疑似循环或扫描耗尽、受阻、重新产生位移 |
| abnormal / camera_cut / direction_mismatch | 遮挡、镜头改变、运动与输入相反 |
| interaction / exploration_complete | 收到交互结果、当前计划完成 |

候选的重要性与剧情含义仍待高层判断。事件不代表完成整章或已确认剧情事实。本阶段没有接入 TTS。
