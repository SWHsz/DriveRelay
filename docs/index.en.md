# Documentation and prompt templates

[简体中文](index.md) · **English** · [Home](../README.en.md)

Choose a language in either column. Each guide also links to its counterpart at the top.

## Guides

| 简体中文 | English |
| --- | --- |
| [快速安装与入门](../README.md) | [Installation and quick start](../README.en.md) |
| [R02 构建、SSH 授权及接收](r02.md) | [R02 builds, SSH authorization, and receiving](r02.en.md) |
| [首次对话与人工提交](first-chat.md) | [First conversation and manual submission](first-chat.en.md) |
| [P0 无人值守验收与复现](p0.md) | [P0 unattended acceptance and reproduction](p0.en.md) |
| [GitHub 与 Gmail 唤醒](events.md) | [GitHub and Gmail wake-ups](events.en.md) |
| [运行、恢复与卸载](operations.md) | [Operations, recovery, and removal](operations.en.md) |
| [权限与威胁模型](security.md) | [Permissions and threat model](security.en.md) |
| [通信协议与证据追踪](protocol.md) | [Wire protocol and evidence tracing](protocol.en.md) |
| [平台参考与兼容性](references.md) | [Platform references and compatibility](references.en.md) |
| [R01 历史验收记录](../reports/acceptance.md) | [Historical R01 acceptance report](../reports/acceptance.en.md) |
| [许可证参考译文](license.zh-CN.md) | [Original license](../LICENSE) |

## Prompt templates

These files show the instructions each role receives. The CLI, plugin builder, and P0 preparation script continue to use the original Chinese templates by default. The English copies are reference translations. For live tasks, use the generated, project-bound output. Never send an unbound template or a local verification command to the cloud.

| 简体中文 | English |
| --- | --- |
| [核对配对](../driverelay/templates/pair.md) | [Check pairing](../driverelay/templates/pair.en.md) |
| [挑战应答](../driverelay/templates/handshake.md) | [Answer a handshake challenge](../driverelay/templates/handshake.en.md) |
| [项目契约与恢复](../driverelay/templates/setup.md) | [Set up or resume a project](../driverelay/templates/setup.en.md) |
| [控制信封与条件写入](../driverelay/templates/protocol.md) | [Build the envelope and write conditionally](../driverelay/templates/protocol.en.md) |
| [证据审查与决定](../driverelay/templates/review.md) | [Review evidence and decide](../driverelay/templates/review.en.md) |
| [手动对账](../driverelay/templates/manual.md) | [Reconcile manually](../driverelay/templates/manual.en.md) |
| [定时对账](../driverelay/templates/scheduled.md) | [Schedule reconciliation](../driverelay/templates/scheduled.en.md) |
| [GitHub 事件](../driverelay/templates/github.md) | [Check a GitHub event](../driverelay/templates/github.en.md) |
| [Gmail 事件](../driverelay/templates/gmail.md) | [Check a Gmail event](../driverelay/templates/gmail.en.md) |
| [研究审查](../driverelay/templates/research.md) | [Review research results](../driverelay/templates/research.en.md) |
| [软件审查](../driverelay/templates/software.md) | [Review software changes](../driverelay/templates/software.en.md) |
| [盲测约束](../driverelay/templates/blind.md) | [Apply blind test constraints](../driverelay/templates/blind.en.md) |
| [纠偏、暂停与恢复](../driverelay/templates/steer.md) | [Steer, pause, and resume](../driverelay/templates/steer.en.md) |
| [终审与报告](../driverelay/templates/finish.md) | [Close the project and report](../driverelay/templates/finish.en.md) |
| [本地操作](../driverelay/templates/local.md) | [Operate the receiver](../driverelay/templates/local.en.md) |
| [单轮执行与交付](../driverelay/templates/worker.md) | [Execute and deliver one round](../driverelay/templates/worker.en.md) |
| [P0 云端审查](../scripts/p0-supervisor.tpl) | [P0 cloud review](../scripts/p0-supervisor.en.tpl) |

## Read the examples

The [research replay](../examples/research/trace.json) follows a missing value through targeted repair and final review. The [software replay](../examples/software/trace.json) shows which assertions failed before the fix. Start with [the protocol walkthrough](protocol.en.md#trace-the-evidence). Files under `examples/` include machine-readable protocol records, original evidence, and parser test vectors. Their original bytes are preserved so that stored hashes remain verifiable.
