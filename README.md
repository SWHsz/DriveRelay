# DriveRelay

**简体中文** · [English](README.en.md) · [文档索引](docs/index.md)

让 ChatGPT 在云端审查结果，让 Codex 在你的 Linux 工作机上执行任务。两端通过私有 Google Drive 交接，工作机主动轮询，无需开放公网入站端口。

**当前源码为 1.0.1rc3（R02 候选版）。** 一次限时 P0 联机验收已完成。云端定时唤醒 3 次，工作机执行 2 次，自动完成首轮、定点修复和终审归档。启动后无人传话。默认安装使用手动模式，定时任务和常驻服务需单独配置。

[离线试跑](#离线试跑) · [真实握手](#真实握手) · [运行一个项目](#运行一个项目) · [P0 验收与复现](docs/p0.md) · [安全边界](docs/security.md) · [MIT + NO CLAUDE](LICENSE)

## 一轮任务怎样完成

| 角色 | 负责的工作 | 可核对的记录 |
| --- | --- | --- |
| ChatGPT Supervisor | 读取原件，独立复算，决定派工、修复、暂停或结束 | 带原始修订号的 `CONTROL` 条件写入 |
| DriveRelay | 核对项目、代次、预算和来源，冻结任务，回传证据 | `INDEX.md`、`CURRENT.md`、回执和清单 |
| Codex Worker | 在绑定的 Git 工作目录内执行，按白名单交付 | 计划、报告、数据表或测试结果 |

例如，一张表里有一项缺失，报告却声称所有单元都改善。Supervisor 可以按原表定位缺失项，只派一次补采。Relay 核对旧值、合并增量，再由 Supervisor 终审。即使实验假设被否定，结果仍可正常归档。

## 离线试跑

准备 Linux、Python 3.11+、Git 和可用的 `venv`。首次安装需要下载依赖。安装后的两个示例都使用临时目录、模拟 Worker 和脚本审查，无需登录 Google 或 Codex。

```bash
git clone https://github.com/SWHsz/DriveRelay.git
cd DriveRelay
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
driverelay doctor --offline
driverelay demo --profile research --offline
driverelay demo --profile software --offline
```

两个示例最后都应显示 **`"gate": "STOPPED"` 和 `"phase": "REVIEWED"`**。

- `research` 演示缺失值补采、暂停、恢复和限额验证。最终 4 个配对中 3 个改善，平均差为 +1 个百分点。
- `software` 演示均值函数的空列表错误。只改文档无法通过验证，修复实现后 5 项断言全部通过。

`doctor --offline` 显示 `cloud: untested` 属于预期结果。它只检查当前安装。

## 真实握手

先准备一个私有 Google Drive 账号。Google Cloud 项目需启用 Drive API 和 Docs API，并创建桌面应用 OAuth 客户端。应用处于测试状态时，把登录账号加入测试用户。将客户端 JSON 保存到工作仓库以外的 `~/.config/driverelay/drive-client.json`。ChatGPT 端需另行连接同一所有者的 Google Drive，并能按原修订号写入 Google Docs。

```bash
python -m pip install '.[drive]'
chmod 700 "$HOME/.config/driverelay"
chmod 600 "$HOME/.config/driverelay/drive-client.json"
driverelay probe setup --project handshake --dry-run
driverelay probe setup --project handshake
driverelay render setup --project handshake
```

1. 预演应显示 `client_present: true` 和 `write: false`。正式 setup 请求 `drive.file`，经确认后创建私有握手目录。使用 SSH 时按 [回环端口转发说明](docs/r02.md#真实握手) 替换正式 setup 命令。浏览器显示完成后，等工作机终端返回配对信息。
2. 把配对信息和 `render setup` 输出交给可信的私有 ChatGPT 对话，按 [首次对话示例](docs/first-chat.md) 完成挑战应答。
3. 云端确认写入后，在工作机运行 `driverelay probe drive --project handshake`。再让云端回读 `INDEX.md`，检查 `PROBE_ACK`、本次 `attempt_id`、`ack_epoch` 和非空的 `worker_ack`。

握手项目永久禁止 `RUN`。握手通过只说明两端能够收发和确认，定时唤醒还要单独验收。

## 运行一个项目

真实执行需要已登录的 Codex CLI，会消耗登录账号的额度。若 `codex` 不在 PATH 内，把 `DRIVERELAY_CODEX` 设为可信可执行文件的绝对路径。先在专用的干净 Git 仓库上试用，检查 [示例策略](examples/policy.json) 和 [权限边界](docs/security.md)。

```bash
work="$(mktemp -d)"
git init -q "$work"
driverelay init --project lab-demo --profile research --workspace "$work" \
  --client "$HOME/.config/driverelay/drive-client.json" --policy examples/policy.json
driverelay render setup --project lab-demo
```

将输出交给指定的 Supervisor，同时写明数据来源、工作范围、成功标准和停止条件。云端确认已提交第一条 `RUN` 后，再执行以下命令。

```bash
driverelay plan --project lab-demo --dry-run
driverelay worker once --project lab-demo
driverelay status --project lab-demo --json
driverelay verify --project lab-demo --sequence 1
driverelay render manual --project lab-demo
```

`once` 处理当前决定后退出。首轮交付后，`verify` 从 Drive 读取并核对该批证据。把 `render manual` 的输出交给审查者，收到新决定后再运行一次 `worker once`。终审完成以工作机归档为准。遇到冲突先重新核对来源和修订号，切勿重发旧命令。

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 测试从首次派工到自动结题的完整流程 | [P0 限时验收](docs/p0.md)，使用新建合成项目 |
| 设置定时对账 | `driverelay render scheduled --project lab-demo` 生成说明，需在云端另行配置 |
| 在隔离主机前台持续接收 | [操作与恢复](docs/operations.md)，初始化时须声明 `--isolated` |
| 暂停或停止 | `driverelay pause --project lab-demo` 或 `driverelay stop --project lab-demo`，随后核对状态 |
| 排查控制冲突、核对证据 | [通信协议](docs/protocol.md) · [R02 手册](docs/r02.md) |
| 评估 GitHub 或 Gmail 提醒 | [事件配置](docs/events.md)，默认关闭，P0 未覆盖 |

**隐私提示**　工作机状态默认保存在 `~/.local/state/driverelay/`。请将令牌、配对信息、原始验收记录和导出文件留在受保护的本机目录。运行前检查上传白名单，报告中的自由文本仍可能泄露敏感信息。当前设计面向单所有者、单机、单活跃发布者。

## 开发和打包

```bash
python -m pip install -e '.[test]'
python -m pytest -q -rs
```

[构建手册](docs/r02.md) 介绍锁定依赖、生成 wheel、安装可选插件、离线装卸和恢复验证。构建产物位于 `dist/r02-rc3/`。仓库中 [1.0.0 的校验文件](https://github.com/SWHsz/DriveRelay/blob/main/releases/SHA256SUMS) 和 [R01 验收记录](reports/acceptance.md) 仅供查阅历史版本。

全部指南、提示模板及[平台参考资料](docs/references.md)见[双语文档与模板索引](docs/index.md)。

## 许可

Copyright © 2026 SWHsz。采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)，标识为 `LicenseRef-MITNC-1.0`。使用、修改或再分发前请阅读第 2 节的排除条款。第三方依赖与外部 Schema 保留各自的许可。另附[许可证中文参考译文](docs/license.zh-CN.md)。
