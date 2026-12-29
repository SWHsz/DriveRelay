# 唤醒配置

**简体中文** · [English](events.en.md) · [返回首页](../README.md)

> R02 请先看 [事件验收说明](r02.md)。GitHub 配置须验证 Work 事件并附 --work-event-confirmed，发送测试前须使用 probe new --trigger 创建本次独立挑战。

默认不发消息。Work 事件只提示检查，不拥有执行权限。插件或命令不会自动创建 Work 任务。用户要先实际确认账号的可用事件和过滤条件，独立批准唯一目标。每个渠道单独使用一个全新 --probe 项目，以下命令假设名称为 handshake。

## GitHub 首选

1. 选择已批准的 github.com 私有测试仓库与固定 PR，确认有新会话评论事件。行内 review、review submitted、编辑、push 和普通 Issue 不等价。没有精准事件就降级。不要创建或变更 PR 来制造事件。
2. 本机使用专用细粒度 token，限指定仓库元数据、PR 读取及提交普通评论所需写权限。通过安全的进程环境提供 DRIVERELAY_GITHUB_TOKEN，不写入仓库或 Worker。配置环境变量 REPO、PR 和 ACTOR_ID，最后一个是评论者账号稳定数字 ID。Work 读权限单独授权。
3. 停止接收器，运行 dry-run 与 configure，复制 render github 到 Work 的事件任务。首测关闭定时对账。先配置任务，等待真实唤醒后才允许 challenge 应答。

```bash
driverelay notify test --project handshake --channel github --dry-run
driverelay notify configure --project handshake --channel github --repo "$REPO" --pr "$PR" --actor "$ACTOR_ID" --work-event-confirmed
driverelay probe new --project handshake --trigger github
driverelay render github --project handshake
driverelay notify test --project handshake --channel github
driverelay probe drive --project handshake
```

## Gmail 备选

使用另一个新测试项目。接收侧 Work 选择新入站，限定账号、真实发件人和主题。隔离探针的主题或 PR 评论仅含本次 e_ 事件号，Gmail 正文留空。发件方单独启用 Gmail API 和 gmail.send，客户端保存在工作根之外。只允许用户授权的自有邮箱。不要提供邮箱密码。自发自收、草稿、别名、归档或旧线程能否投递要实测。

```bash
driverelay notify test --project handshake --channel gmail --dry-run
driverelay notify configure --project handshake --channel gmail --sender "$SENDER" --recipient "$RECIPIENT" --client "$HOME/mail-client.json"
driverelay probe new --project handshake --trigger gmail
driverelay render gmail --project handshake
driverelay notify test --project handshake --channel gmail
driverelay probe drive --project handshake
```

## 验收分界

按顺序记录提供方返回 ID、实际唤醒的线程与审批、是否能读到只存于 Drive 的 challenge、受保护写回、Relay 回读和 ChatGPT 二次读 ACK。首测只发一次，网络超时先核对服务商记录。正常终态 outbox 用项目、终态摘要和类型去重，发送事件号固定，发送状态独立。unknown 不自动重发，单项目冷却 300 秒，每个状态根目录每小时上限 10 条，累计 3 个未知投递会熔断。测试发送要求单独人工确认。禁止回评和自动转发。

生产项目只启用一个已验证渠道。另建独立低频定时对账，采用 render scheduled 输出。验证漏投时用隔离项目停用发送器，保留定时任务，观察仅凭固定 ID 是否能收到终态并恰好提交一次。记录终态、提供方接受、审查、决策与 ACK 的实际时间，缺失标 unknown。审批或只读时按手动审查加本机 submit 运行。MCP Events 未启用，不开放端口。
