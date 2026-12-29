# 操作与恢复

**简体中文** · [English](operations.en.md) · [返回首页](../README.md)

## 常驻和停机

在完成隔离检查且初始化使用 --isolated 后，用前台命令运行。未启用时使用 worker once。服务仅在有新意图或恢复工作时才调用 Codex。空闲检查版本，完整对账约每五分钟，默认每 60 秒检查变化并加入抖动。运行阶段每 25 秒尝试检查控制，阶段变化和约五分钟发送心跳。远端调用时间、重试和调度会影响实测延时。status 中 read_ms 是控制实读延迟分位数。last_read、progress、last_sync 各自独立。进度指标基于检查点变化，超过 90 分钟显示排查提示，绝不自动重跑。

```bash
driverelay worker serve --project lab-demo
driverelay pause --project lab-demo
driverelay status --project lab-demo --json
driverelay resume --project lab-demo
driverelay stop --project lab-demo
```

本机 pause 和 stop 先写独立标志，受管进程组在安全点停止，必要时执行有限时长的中断、终止、强杀。收到 PAUSING 或 STOPPING 时继续检查进程。服务未运行时需用 worker once 将本机状态同步到 INDEX。本机 resume 仅解除本地暂停锁，仍须由用户明确授权根据最新 INDEX.resume_token 条件写入 RESUME，核实 checkpoint 与累计用量后才续做。只有远程暂停时无需本机解锁。STOP 不能原地解除。新周期要重新核对余额与授权。

Linux 用户服务模板假定虚拟环境在 ~/.local/share/driverelay/venv，codex 在 PATH。调整 ExecStart、Environment 或 DRIVERELAY_CODEX 后才安装，禁止在 unit 中写凭证。实际启用前先在隔离项目测前台运行。

```bash
mkdir -p ~/.config/systemd/user
install -m 600 examples/driverelay@.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now driverelay@lab-demo.service
journalctl --user -u driverelay@lab-demo.service
systemctl --user disable --now driverelay@lab-demo.service
```

本地 receiver.log 轮换 3 个 1 MiB 备份，记录 UTC、项目、序号、批次和原因码。进程 stdout、stderr 仅供机主在私有 process 目录排错，可能含敏感内容，绝不上传。macOS 可用 python3 和 venv，Windows 用 py -3.11 -m venv .venv 与 .venv\Scripts\Activate.ps1。两者可尝试离线演练和配对，未经平台实测。真实 Worker 依赖 Linux /proc、进程组和 taskset，其他平台请在专用 Linux VM 内运行。同一项目不得多机同时服务。

## 恢复顺序

1. 先暂停。检查 status、history、活动服务、受管 PID 启动指纹及本地工作目录。检查网络与 Google 授权。不要靠心跳推断失败。
2. 运行 driverelay reconcile --project lab-demo --dry-run。比较 CONTROL、INDEX、固定入口和本机 epoch、sequence。只用 verify --sequence 核实已交付批次。检查最近读取、进度、同步、通知和审查是否各自停滞。
3. 在没有活动工作机后，reconcile 去掉 --dry-run 可同步已观察事实、封存待上传证据和恢复 outbox，不启动新 Worker。worker once 会再检查最新控制并推进允许的任务。已知上传成功会复用原 ID。无有效检查点或退出回执的未知外部副作用必须人工查明，不能沿用旧指令直接重做。
4. 检查点须含 batch_id、sha256 和 completed 整数列表。恢复绑定原批次和预算，新的 Codex 会话读取已完成单元并按任务复核。真实断点质量取决于工作负载，外部系统不保证 exactly-once。暂停改变范围或缺有效检查点会归档为 BLOCKED，需审查后升版。
5. CONFLICT、CREATE_UNKNOWN、IDENTITY_UNKNOWN、SPAWN_UNKNOWN、EXIT_UNKNOWN 需要核对远端对象、操作日志及已执行副作用。冲突锁不会被远端 RESUME 清除。保留原目录，确认证据后人工交接至新周期，不要清空数据库或覆写历史。AUTH 或 403/404 时核实账号、API、私有所有权和本应用创建权限，必要时用新的隔离项目重新授权，不升级全盘权限。若 INDEX 未同步，报告本机最后成功时间及未知项。
6. 主机迁移先停旧服务，冻结授权，导出本地记录、核实终态与剩余预算，备份完整状态和必要工作目录。新机器标识不同会拒绝接管。首版不自动重绑，使用用户批准的新项目、收紧余额和经核实的前驱摘要，保留旧目录只读。

## 禁用与卸载

先在 Work 停用事件和定时任务，再暂停、核实进程、停服务。通知目标通过本机配置启用，停服后如需禁用，备份状态并将 config.json 的 policy.notify 改回 null，撤销相应独立凭证。需要永久停机时执行 stop。卸载不会删除私有证据、OAuth 令牌或 Drive 目录。在 Google 账号撤销应用访问、按保留策略单独清理令牌与本地目录，确认无后续验收需求再手动处理云端资料。

```bash
codex plugin remove driverelay-worker@driverelay-local
codex plugin marketplace remove driverelay-local
python -m pip uninstall driverelay
```

ChatGPT 在插件管理界面卸载 Supervisor。若本机也安装了 Supervisor，先用同样的 plugin remove 命令卸载它再移除 marketplace。重装同版本 wheel 可读取原状态，先做 dry-run 和 verify。
