# DriveRelay 1.0.0 验收回执

**简体中文** · [English](acceptance.en.md) · [返回首页](../README.md)

2026-12-29，Linux x86-64，Ubuntu 26.04，Python 3.14.6，pytest 9.2.0，Git 2.53.0，codex-cli 0.180.0。工程独立。发布判断为**本地通过，跨端无人值守待验**。适用实验范围见 [安全边界](../docs/security.md)。

|项目与命令|结果|可复核观察|
|---|---|---|
|python -m pytest -q|实测通过|84 passed，覆盖空轮询 100 次、来源重复 10 次与两次对账、暂停竞态、摘要和权限异常、丢失响应、部分上传、INDEX 故障、崩溃恢复、过期、进程组和看门狗、通知、重启与归档链复核|
|driverelay doctor --offline|实测通过|schemas available，manual，cloud/events untested|
|driverelay demo --profile research --offline|实测通过|脚本审查，3 次发布，仅补 B3，预算 900 → 450，STOPPED / REVIEWED|
|driverelay demo --profile software --offline|实测通过|脚本审查，首版仅文档，独立断言失败，修复后五项通过，2 次发布|
|driverelay probe codex --yes|实测通过|临时 Git 仓库。最终 24 秒，DONE TESTED，5/5，独立检查 true。仅 CLI 小测，无真实 Drive 回传|
|python scripts/plugins.py|实测通过|官方可移植清单 schema、目录、版本、相对路径、四个 ZIP 解包验证|
|sh scripts/plugin-test.sh|实测通过|独立 CODEX_HOME 注册本地 marketplace，安装并移除两个可移植插件，移除 marketplace。兼容包仅静态校验|
|sh scripts/clean-install.sh|实测通过|整包解压离线安装、双演示、卸载、重装、verify 输出逐字相同、dry-run 接管、再次卸载|
|真实 Drive 握手|未测试|当前对话经连接器读取任务书成功。未获得本机专用 OAuth 客户端、私有测试目录授权或远端 CAS 往返证据|
|ChatGPT Work 插件导入、审查、跨线程及免审批写回|未测试|当前会话工具暴露条件写字段，不能推出 Work 唤醒时的能力。未创建自动化|
|GitHub、Gmail 真实唤醒|未测试|发送器、过滤及超时用本地契约测试。无指定授权目标，未发评论或邮件，未唤醒、未写回、未接收|
|漏事件恢复|仅模拟|通知未知后不重跑，重复轮询、独立重建和同源去重。未实测云端定时执行|
|MCP Events、Mac、Windows、系统服务|未测试|未部署服务、未开放端口，真实 Worker 目前仅 Linux|

## 真实接口试验记录

宿主 PATH 没有 codex。额外 npm 下载中断，改用宿主已安装的 0.180.0 二进制，显式设置 DRIVERELAY_CODEX。login status 返回 ChatGPT 登录。外层只读环境无法初始化 CLI，改在获准执行环境使用临时 Git 仓库与受限子进程。首次模型修改正确，但自测因执行程序不可见返回 PARTIAL。修正只读执行程序规则及 TOML 键解析后，小测 28 秒通过。看门狗加入后的正式 CLI 复测 24 秒通过。未修改用户已有 Codex 配置或安装系统服务。生产 Worker 对 GPU 可见主机有额外拒绝条件，本次合成小测不证明该机器适合无人值守。

## 可核验样本

合成研究样例 R001 v001 的 summary.csv 摘要前缀 09fecca2b135，第 3 个 B 为 NA。manifest 为 b6218d27f307…，PARTIAL 为 460134e9ba0b…。history/2/decision.json 引用这一终态，REPAIR 指向 R001 v002，只补 B3。二版差值 +2、+1、−1、+2，均值 +1 pp，正向 3/4。拒绝全面改善，不推断统计显著性。PAUSE 取代旧提案，显式 RESUME 后的 R002 以 450 秒上限只复算第三对，排除减法错误并 FINISH。目录和完整哈希见 [trace.json](../examples/research/trace.json)、[ids.json](../examples/research/ids.json)。

## 未完成的整体验收

1. 按 README 以隔离账号初始化 --probe。验证同一所有者的私有目录、Docs revisionId、原文 CAS、INDEX 回读、审批、切换对话和恢复。失败时保留 manual，人工核对后 submit。
2. 独立真实项目从对话派发首轮，实际 Codex 产出可验证缺件，Supervisor 读原件发现错误，只发修复，再实读并终止。记录每个 source、ACK 与人工操作。当前 CLI 小测与离线状态机证据不能组合冒充这条实测。
3. 在授权的私有 PR 或自有邮箱完成一次真实入站挑战，再关闭事件单独验证定时对账。保留官方任务触发记录，不能用发送成功代替唤醒证明。
4. 网络失联、GPU 互斥、事件平台降级和多种崩溃窗口使用模拟或本地锁测试。未对真实云服务逐个注入崩溃，未验证真实训练断点、生产 GPU 或长期轮询。遇到进程退出或创建副作用不明会冻结人工核查，不能承诺跨系统恰好执行一次。
