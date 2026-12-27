# 长期记忆接口

长期记忆由 Python 的 SQLite 管理。以项目目录下的数据库保存观察，每次游玩用独立的 run 标识。会话关闭、重启或模型额度耗尽后，用同一数据库、同一 run 恢复。这里的中断位置是场景、任务和已知关系的记录。游戏进度仍以游戏自身的正常存档为准。

## 条目约定

| category | 用途 |
|---|---|
| story | 已观察剧情事件与时间顺序 |
| relationship | 人物身份、称谓及关系 |
| clue | 已知线索、证据和未知问题 |
| choice | 作出的选择、实际后果和待确认的后果。选择与后果可使用不同键 |
| goal | 当前目标与短计划。恢复后应重新签发计划 |
| space | 可见地标、经过的区域、未查目标及导航记录 |
| stance | 自己的立场和价值判断 |
| impression | 对人物的意见与修订 |
| commentary | 已完整播放的解说。保留中断前音频的台词需要后续扩展 |
| chapter | 章节总结和未解问题 |

每条记录包括 run、key、category、kind、text、source、scene、confidence、event 和 updated。updated 为 Unix 秒。source 表示观察、用户、模拟器或模型。confidence 在 0 到 1 之间，表示记录时的可信程度。event 关联产生该条目的观测或实验编号。同一键的修改保存上一版，使用 history(key) 查看。

| kind | 用法 |
|---|---|
| fact | 有直接观察或用户证据的事实，模拟证据标记 simulator |
| inference | 明确标为推测、价值判断或人物印象 |
| unverified | 未知、听到的说法、尚未确认的结果 |
| corrected | 原判断已被纠正，需关联纠正证据及旧键 |

模型联合回复只接受 inference 和 unverified。直接证据可以写入事实或登记纠正。旧事实不会被推测覆盖。剧情中的角色发言可以记录为「其声称……」，说法的真假另建条目。关系、印象和道德判断使用分开的键。

## 持久化与恢复

- Memory(path, run) 打开单个 SQLite 连接。save(entries, scene, source, event, checkpoint) 在同一事务提交条目和检查点。相同场景合并检查点键，切换场景时写入新的上下文。批次中任一条校验失败时整体回滚。使用 WAL 和 FULL 同步。
- Session 把保存作业送入容量 32 的工作队列。save 返回 (done, result)，done 是提交完成事件，result 为含一个布尔值的列表。重要选择请求立即提交，并在非控制线程确认回执。队列满时明确报错，调用方应暂停新的高层选择并处理故障。QTE 快速路径不可等待 SQLite。
- Session 启动时加载目标、场景和按分类压缩的近况。保存后刷新内存摘要，每 60 秒及正常退出时写出摘要和在线备份。崩溃后可优先从主库读取已提交事务，未提交的内存事件可能丢失。新会话先对照现场，已过期的动作不随记忆恢复。
- Session.observe 可从可信的阶段接口读取最新状态。OCR 字幕和导航推断分别标为待证实的剧情候选和空间记录。已确认发出的选择用 Session.remember_choice(scene, event, selected) 立刻入队，记录为已发出、后果待确认。因果结论等新证据后另存。
- 使用稳定的 run 标识区分游玩。不同会话用同一 run 继续读写。恢复摘要限制每类的最近记录数量，关系类最多 12 条，其他最多 4 条，数据库保留全部当前条目和历史版本。发给模型的摘要会进一步限制字符和条目数。
- 如怀疑数据库损坏，保全原数据库及同路径的 WAL/SHM。关闭程序后用 recover 将经过 SQLite 完整性检查的备份恢复到新文件，检查后再让下一会话使用新路径。

~~~powershell
.\.venv\Scripts\python.exe -m commentary.memory recover phase7-results/simulation.backup.sqlite3 phase7-results/restored-copy.sqlite3
.\.venv\Scripts\python.exe -m commentary.memory inspect phase7-results/restored-copy.sqlite3 "实际的 run 标识"
~~~

模拟数据库位于 phase7-results 目录，和游戏存档分离。详见 [解说接口](COMMENTARY_INTERFACE.md) 和 [第七阶段报告](PHASE_7_REPORT.md)。
