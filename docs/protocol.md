# 线协议与审查

**简体中文** · [English](protocol.en.md) · [返回首页](../README.md)

本协议只让 CONTROL 表达意图，INDEX 记录实测事实。首次绑定由本机创建私有目录、原生 CONTROL 和固定 INDEX.md、commands/CURRENT.md，SQLite 保存真实 ID。原始 Markdown 的 JSON 使用唯一的 fenced json 块。各级对象按固定 ID 读回，名称和目录用于交叉核验。每次创建先写本地操作键，Drive appProperties.op 用于找回丢失应答的对象。多个候选或无法确认创建结果会冻结。跨 Drive、Docs 和 SQLite 无分布式事务。

## 信封

单标签，纯文本，第一行 DRIVERELAY/1，第二行单行 JSON，第三行 ---BODY---，余下全部是正文。只切第一次边界。Docs 接口提取 textRun 并去除结构性末尾一个 LF。拒绝多标签、嵌套标签、表格和非文本元素。CRLF 转 LF，正文尾部收敛为一个 LF，保留其他空格及正文内的分隔行。上限 262144 字节。控制头无重复键、换行、浮点值或未定义扩展。Docs 区间按 UTF-16 单元计数。写入只接受读时 revisionId 对应的 requiredRevisionId。冲突必须重读重判。测试向量见 [valid.txt](../examples/valid.txt)、[invalid.txt](../examples/invalid.txt) 和 [test_flow.py](../tests/test_flow.py) 的 Unicode、重复键测试。

|对象|规则|
|---|---|
|control.json|初始 IDLE，epoch=0。普通变化要求 previous_epoch 等于已应用 epoch。紧急 PAUSE、STOP 优先关闸，允许跳号。新发 RUN、RESUME 默认 24 小时有效，最多容忍未来 300 秒。|
|decision.json|除首轮与人工控制，提交审查证据、独立复算、反例、候选解释、行动、停止条件及余量。未知值写 unknown。source_key 使用终态 SHA-256，实际唯一键为完整规范化 source。|
|current.json|只在冻结任务与输出目录验证通过后切换，启动前重查 CONTROL 和本机闸门。sequence 从 1 递增。被打断的未发布提案不占序号；有 supersedes 时新任务文件加 __e 代次后缀以保护旧件。|
|ack.json、status.json|版本目录记录接收能力、任务指纹、时间、阶段、计数或 unknown。UTC 字符串和 Unix 秒时间戳均为 UTC。STATUS 可原位更新，ACK 只写一次。|
|worker.json|严格结果格式。PLAN.md 和 REPORT.md 配一张表。按 unit 去重，缺失计数和 SKIP 或 NA 对齐。缺文件、命令失败、无效回执均不能当 DONE。|
|manifest.json、terminal.json、source.json|每个批次存放原件及审计，清单只覆盖证据。版本根只允许一份 DONE、PARTIAL 或 BLOCKED，引用 manifest 的实际原件摘要。最后对终态原件作哈希形成 source。|

WAIT 不写入。INITIALIZE 为 R001 v001。REPAIR 在同轮升版，PIVOT 与 CONTINUE 换轮次。ESCALATE 对应 PAUSE，FINISH 对应 STOP。纠偏保留旧文本并追加带理由的新约束，steering_revision 递增。收紧预算后不能远程放宽。更改任务时必须先暂停，封存中断工作，显式恢复再根据来源升版。每次暂停都产生绑定当前控制摘要、任务、检查点、累计用量和待取代提案的 resume_token。本机紧急锁独立生效。STOP 锁死周期。

## 证据追踪

[研究样例](../examples/research/results/R001/v001)下首批 summary.csv 的第 3 个 B 为 NA。REPORT 错称全面改善。按清单、PARTIAL、history/1/source.json 核对，再看 history/2/decision.json 引用的同一来源，commands/R001__v002.md 只要求补 B3。正常审查还要核对清单中每项原件。最后 history 内保留用户纠偏、恢复、验证和终局。两个样例均为脚本回放，数据完全合成。对照[软件回放](../examples/software/trace.json) 可看见独立断言对错误报告的纠正。

## 旧入口

```bash
driverelay legacy inspect --file examples/legacy.md
```

只读本地文件，输出唯一 JSON 块、正文链接及终态标记，不联网、不执行、不迁移。没有 DONE 时只能人工审计。新项目从独立握手开始。
