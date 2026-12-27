# 第五阶段 QTE 接口

所有入口只使用本地内存手柄。调度器在构造时拒绝 Xbox 和键鼠后端。没有游戏窗口入口，未连接订阅客户端或 TTS。

## 运行

在项目根目录打开 PowerShell，按需选择命令。面板默认锁定，点「手动开始模拟」后保持面板在前台。按 F12、点「停止」、切走窗口或关闭程序均可停止。重新开始需要手动操作。面板只显示自制练习图。命令行基准使用内存画布，显式运行命令即开始一次测试，不创建输入设备。

```powershell
.\.venv\Scripts\python.exe -m qte.panel
.\.venv\Scripts\python.exe -m unittest test_qte test_controller test_vision
.\.venv\Scripts\python.exe -m qte.panel_smoke
.\.venv\Scripts\python.exe -m qte.bench --events 1000 --negative 350 --seed 6329 --challenge
.\.venv\Scripts\python.exe -m qte.challenge
.\.venv\Scripts\python.exe -m qte.sequence
```

基准输出位于 phase5-results，重用同一个随机种子和正样本数会覆写同名结果。建议保留验收种子，复测时另选整数。显示刷新与测量分离，面板读回延迟从生成内部画面开始计时，不代表显示器出光时间。报告七元组按键掩码、LT、RT、左 X、左 Y、右 X、右 Y 排列。

## 视觉与控制

- qte.detect.Detector.read(frame, roi) 接收第四阶段 Frame 和相对当前输入图的归一化矩形 (x,y,w,h)。每帧可更换 ROI。返回按水平位置排序的 Hit 列表，box 为原始全图物理像素，score 为模板相似度，threshold 为当前阈值，accepted 还检查候选间距与冲突。分数没有校准成概率。
- qte.bench.Rig 在独立线程处理采样、视觉、控制和内存读回，各阶段覆盖旧帧。run 只面向已知为机械练习的合成画布。普通 OCR、模型和解说均不参与这条路径。面板和基准共享 Rig。上下文由模拟器给出，不能把机械练习标记外推到未知场景。
- qte.control.Reflex.react 只接受 150 ms 内的检测。交给控制线程的 scene 和 event 应使用每次进入场景、每个阶段唯一的标识，同一提示每帧沿用。Tracker.observe 可为自制流提供候选标识，移动不换号，空白持续 80 ms 后允许同键再次出现。真实场景边界仍需外部验证。过期、失焦、低分、场景切换或提示消失触发拒绝或释放。模拟基准用生成器的事件编号区分阶段，识别器不接收答案。
- Scheduler 由一个线程独占。安全检查优先，其后依次为 qte、decision、movement、optional。高优先级任务先归零再抢占，旧动作不排队。新阶段可明确结束上一阶段。沿用控制器的 F12、心跳 400 ms、调度停顿 100 ms、指令过期与手动重启规则。每次主动停止后应创建新会话，重新生成上下文标识。无窗口的内存基准使用模拟焦点，独立面板检查真实前台 HWND。
- 模拟器的内存读取线程轮询状态变化，经 xbox_values 转成七元组。校验器使用另一份键位预期核对掩码、触发次数、释放和轴轨迹。该读回不调用 XInputGetState。真实设备协议见 [控制器接口](CONTROLLER_INTERFACE.md)。

| 自制标签 | 输出 |
| --- | --- |
| A、B、X、Y、LB、RB、LS、RS、UP、DOWN、LEFT、RIGHT | 单次按住 30 ms，随后释放 |
| LT、RT | 同时长满幅扳机，随后归零 |
| HOLD:键 | 提示消失后释放，最长 800 ms。开始前必须有足够的授权时间 |
| 3X:键 | 三次按下，每次 20 ms，间隔 18 ms |
| A+B、X+Y、LB+RB、LT+RT | 单个组合图标对应一次同时按下 |
| L:E、R:N 等 | L 或 R 指摇杆，E/N/W/S 指四个主方向，满幅 40 ms |
| L:ARC、R:CW、L:CCW 等 | 从向右开始，分别执行 90° 逆时针圆弧、顺时针或逆时针整圈，120 ms 后回中 |

多个分离图标只有明确 simultaneous=True 才允许组合。独立设置 required_count 可阻止已知双键动作只执行一键。相反方向、重复或混合复杂步骤会被拒绝。当前模板只代表自制符号，未识别自然图像中的任意轨迹。

## 选择与意图

qte.channel.Channel 将识别结果传到限时决策接口。由安全线程周期调用 tick(scene)，由同一线程调用 ingest 和 answer。传入 time.perf_counter() 同一时钟域的采样时间和绝对截止时刻。不能把 Unix 时间与单调时钟混用。每个阶段由可信上层产生 Context。默认 mechanical=False，未取得明确意图的未知提示产生 pending_decision。没有可用选项时等待进一步观察，不能由本地程序填入选项含义。

```python
from qte.channel import Channel, Context

# engine 为已手动启用、受独立安全检查保护的 Simulated 引擎
channel = Channel(engine)
context = Context("session7-scene2", "choice9", deadline, purpose="了解情况")
channel.ingest(context, hits, frame.start, options={"询问": ("X",), "等待": ("B",)})
payload = channel.decisions.next_json(engine.clock())
# 等外部返回，期间继续更新帧、心跳、场景和截止时间
# 在控制线程上校验回复中的原始标识
accepted = channel.answer(reply["scene"], reply["event"], reply["choice"])
```

next_json 优先取出最早截止的事件，每项只交付一次，返回紧凑 JSON 或 None。payload 由外部客户端消费，当前没有自动请求模型。选项按视觉位置的顺序给出。只支持单一短按回复。选择顺序或场景改变、选项消失、帧龄超限、分数偏低、超时、重放及 QTE 占用均可拒绝。调用 tick 可登记 missed_choice，未收到回答时不默认选择。选择意图可经 Decisions.resolve 产生或由受信任的上层预先构造 Intent(scene,event,purpose,labels,issued,expires)，有效期至多 5 秒，目的和标签必须逐项匹配。识别器不能自行把剧情、攻击、救援、服从、放弃等动作标为机械。禁止用模型返回值直接改写机械授权。

Timer.read(scene,event,now,track,text) 接受已裁剪的自制绿色条和可选的第四阶段 OCR 倒计时文本。进度条需要同一事件内两次可用的递减测量，只有假设近似匀速时才能推导秒数。文字和图形冲突时降低分数。首帧、失去进度条或无法可靠估计时不要自行编造截止时间。已有事件的截止时间只允许缩短。

可调用 Channel.timed(scene,event,hits,frame_time,options,goal,track,text) 从同一帧更新时限和待决策队列。无有效估计或分数低于 0.6 时停止。高频采样时，进度条预测最多沿用 200 ms。超过截止时间仍没有有效决定会记录 missed_choice、是否已取走请求以及取走后的等待毫秒数。取走请求仅表示本地已交付，不能证明模型已收到。运行 qte.sequence 会单独测试 100 次没有空白帧的连续单键切换。

## 解说事件与限制

Reflex.events 和 Decisions.log 为有界内存记录，供第七阶段异步读取。sudden、success、failure、near_timeout、streak、missed_choice 分别代表突发、模拟读回成功、失败、接近时限、连续动作及超时未决定。issued 只表示已下达动作。模拟成功由读回校验器产生，真实游戏成败需后续画面确认。事件缓冲满时覆盖旧记录，调用方不得在控制线程内等待网络或语音。
