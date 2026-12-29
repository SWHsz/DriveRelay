# DriveRelay 1.0.0

独立的单机接收器。ChatGPT 负责审查与决策，Relay 校验、限额、持久化、轮询和回传，Codex 在绑定的 Git 仓库中执行。默认手动模式。离线演练只在临时目录运行，无需账号。当前交付通过本地验收，跨端无人值守尚未验证，详见 [验收记录](reports/acceptance.md)。

## 从 GitHub 安装

[下载完整发行包](https://github.com/SWHsz/DriveRelay/raw/refs/heads/main/releases/DriveRelay-1.0.0.zip) · [校验文件](https://github.com/SWHsz/DriveRelay/blob/main/releases/SHA256SUMS) · [MIT + NO CLAUDE 许可](LICENSE)

使用 Git 克隆后，可以直接运行源码版。完整发行包还包含两个插件、wheel 和离线依赖。

```bash
git clone https://github.com/SWHsz/DriveRelay.git
cd DriveRelay
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
driverelay demo --profile research --offline
```

## 五分钟离线验收

解压整包后进入 DriveRelay 目录。当前附带的离线依赖适合 Linux x86-64、CPython 3.14。软件样例还需 Git。

```bash
sha256sum -c dist/SHA256SUMS
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --no-index --find-links=dist/offline dist/driverelay-1.0.0-py3-none-any.whl
driverelay doctor --offline
driverelay demo --profile research --offline
driverelay demo --profile software --offline
```

其他 Python 3.11+ 环境可联网安装同一个 wheel，去掉 --no-index 和 --find-links 参数。两个 demo 均明确使用合成 Worker 和脚本审查。期望研究轨迹 PARTIAL → 只补 B3 → 均值 +1 pp，正向 3/4 → 暂停、恢复、450 秒验证 → STOPPED。软件样例先出现空列表除零，只改文档仍失败，第二版独立断言 5/5，无第三轮。每次随机 ID 和摘要会不同。

## 安装双端

- 本机只需 wheel 即可运行。Codex 中可另装技能。使用本地目录，不向公共仓库发布。将下列路径换成解压后的绝对路径，或直接在此目录运行。
- ChatGPT 若显示个人插件导入入口，选择 dist/driverelay-supervisor.zip。旧清单宿主可试同名 -compat.zip，勿同时安装两种格式。没有入口时在可信会话粘贴 render setup 和 render manual 的完整输出，可独立工作。导入并不会创建 Work 任务。
- 若使用内置于桌面端的 Codex，设置 DRIVERELAY_CODEX 指向受信任的绝对可执行文件。不要指向工作仓库里的脚本。

```bash
codex plugin marketplace add "$PWD/dist/marketplace"
codex plugin add driverelay-worker@driverelay-local
codex plugin list
```

## 第一次真实联机

先读 [首次对话](docs/first-chat.md) 和 [安全边界](docs/security.md)。以下步骤会访问外部服务，使用前要确认目标和额度。准备专用 Linux CPU 环境、Codex 现有 ChatGPT 登录、Google Cloud 桌面 OAuth 客户端配置，在自己的 Cloud 项目启用 Drive 和 Docs API。把下载的客户端 JSON 放在仓库与工作目录之外。测试账号如受应用测试名单约束，先由管理员加入。两端使用同一私有 Drive 所有者账号，分别授权。本机只申请 drive.file，无需 OpenAI API key。

```bash
python -m pip install 'dist/driverelay-1.0.0-py3-none-any.whl[drive]'
driverelay probe codex
mkdir -p fixture-repo
git init -q fixture-repo
driverelay init --project handshake --workspace ./fixture-repo --profile research --probe --client "$HOME/drive-client.json"
driverelay doctor --project handshake
driverelay render setup --project handshake
driverelay probe drive --project handshake
```

向导核对工作根、上传白名单、预算和私有父目录。root 表示在自己的云端硬盘根目录下创建全新私有子目录。指定其他 ID 必须能被该 OAuth 应用读取。probe 模式只准挑战应答。将 setup 输出交给 ChatGPT，等它从 INDEX 读取挑战并有条件写回 PROBE_ACK，再运行一次 probe drive，最后请 ChatGPT 回读 INDEX 的握手状态。未能实测时保持 manual。probe codex 会消耗当前 Codex 套餐额度，在新建临时仓库修改均值函数并复查严格语法树和五项断言。仅用于合成小测。

通过后另建工作项目。请选**单独、已审核、可写的干净 Git 仓库**。--allow-dirty 明确同意保留并接续该专用仓库后续轮次的改动，不会清理工作树。未加时发现改动将交 BLOCKED。--isolated 代表操作者已在专用机器或虚拟机验证隔离后允许 serve，未加时仅用 once。禁止将共享开发机上的其他项目当作测试目录。

```bash
driverelay init --project lab-demo --workspace ./fixture-repo --profile research --client "$HOME/drive-client.json" --policy examples/policy.json --allow-dirty
driverelay pair --project lab-demo
driverelay render setup --project lab-demo
driverelay plan --project lab-demo --dry-run
driverelay worker once --project lab-demo
driverelay status --project lab-demo --json
driverelay verify --project lab-demo --sequence 1
driverelay history --project lab-demo
driverelay export --project lab-demo > private-record.json
```

export 含人工约束和决定，请留在本机私有目录。verify 会实读远端全部证据。plan、reconcile --dry-run 只检查绑定和当前代次，不启动进程。若宿主无法条件写，先通过 plan 记录当前本机 revision，在同一审查轮获取完整信封，检查后执行下方命令。不同用户的 revisionId 不通用。如原始状态变动，丢弃旧提案重新审查，严禁只替换修订号。

```bash
driverelay submit --project lab-demo --file proposal.txt --revision "$ORIGINAL_REVISION"
driverelay reconcile --project lab-demo --dry-run
driverelay render manual --project lab-demo
driverelay render scheduled --project lab-demo
driverelay render steer --project lab-demo
driverelay render finish --project lab-demo
driverelay render worker --project lab-demo
```

worker 渲染需已有冻结任务。其正文可能含项目信息，限已授权本机使用。定时任务与事件各自独立配置，参见 [通知手册](docs/events.md)。故障、暂停、守护进程、迁移与卸载见 [操作手册](docs/operations.md)。

## 开发与复验

```bash
python -m pip install -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
sh scripts/build.sh
sh scripts/plugin-test.sh
```

锁文件对应实测 Linux CPython 3.14。构建脚本从单一模板源生成两个布局、校验 JSON Schema、运行 pytest、生成或核对合成样例、扫描并解包发行包、用干净虚拟环境装卸和重新接管。发行目录已带本平台 Python 离线依赖，若从纯源码重建需先运行 python -m pip download --only-binary=:all: -d dist/offline jsonschema==4.26.0。插件测试使用独立 CODEX_HOME。修改协议时更新 scripts/schema.py，生成的 JSON 位于 driverelay/schemas。开发树根目录的 schemas 与 templates 指向包内源目录，ZIP 中提供等价副本。示例保留原始合成回执和证据，按 ids.json 查找固定 ID。详见 [协议](docs/protocol.md) 和 [官方资料核对](docs/references.md)。

## 许可

Copyright © 2026 SWHsz。DriveRelay 采用 [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)，标识为 `LicenseRef-MITNC-1.0`。使用、修改或再分发前请阅读第 2 节的排除条款。第三方依赖与外部 Schema 保留各自的许可。

[许可证上游存档](https://github.com/the-shop/mitnc/blob/main/versions/MITNC-1.0/LICENSE)
