# DeepSeek Harness 实际宿主验收

> 验收记录，测试版本和结果按当时环境保留。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

## 手动打开会话与原生管理器

使用下节相同的 Windows 环境，执行以下命令。

~~~powershell
$desktop = "$HOME/scoop/apps/deepseek-harness-pre/current/DeepSeek Harness.exe"
uv run --locked --with playwright python scripts/dsh_remote.py native/target/release/agent-mail.exe $desktop --manual
~~~

先用临时 Profile 登记邮箱并确认仅监听，关闭测试桌面进程树后确认未连接。切换到只设置 autoBind 的配置，用新版本的 manager start 接管同步。Docker 向历史邮箱发信，Windows 收到后仍无分派、取读或确认，sessions --waiting 显示一封待取读邮件。--online 只列出远端 Docker 会话，未列出本机尚未打开的目标。

探针模拟用户打开 Electron 并先点击另一个会话，验证目标仍未连接且没有额外模型请求。点击目标后才变为已连接，完成一次分派、关联回复和两条业务确认。检查消息卡片后再次查询，已无待取读邮件。探针在退出时停止管理器。整个实验中启动桌面端和点击会话的都是测试程序，管理器没有启动宿主的权限或入口。

**双向连接状态与超时**

重建 Linux 和 Windows 二进制后，上述 `--manual` 同时验证 Docker 看到 Windows 从 remote-listening 到 remote-disconnected 再到 remote-connected，Windows 能筛选出 Docker 会话且远端记录不含 thread 或 unread。追加 `--expiry` 等待续期，然后停止 Docker 设备，观察 Windows 在快照失效后显示 remote-unknown。两端使用项目内的本地 workerd 中转。旧 Linux 构建卷需按下文重新构建。

## Docker 发信到 Windows Electron 与宿主退出后的启动实验

使用 DSH 0.3.0-rc.5 中文界面、Rust release、下文的 Docker 镜像与构建卷。从仓库根目录运行，第二条探针会结束它自己启动的隔离桌面进程树。两组均使用临时目录、合成数据和回环模型。Playwright 仅连接实验实例。

~~~powershell
$desktop = "$HOME/scoop/apps/deepseek-harness-pre/current/DeepSeek Harness.exe"
uv run --locked --with playwright python scripts/dsh_remote.py native/target/release/agent-mail.exe $desktop
uv run --locked --with playwright python scripts/dsh_remote.py native/target/release/agent-mail.exe $desktop --relaunch
~~~

Docker 中的 DSH 和 Windows 各自初始化设备，经本地 workerd 管理版中转登记，交换公开卡、核对指纹并在一次性租户内全量共享。Docker 端走 HTTPS/WSS，Windows 端通过仅发布到 127.0.0.1 的临时端口走 HTTP/WS。两端均使用原生设备同步。未接入公网中转，也未安装系统证书。

- 普通组在前台 Unselected 里输入草稿，目标 Target 尚未加载。Docker 端发现目标并发信后，目标被恢复一次，出现未读圆点，仍排第二。前台选中项、编辑器焦点和草稿不变。切换到 Target 后未读消失，界面显示 2 轮 5 步。展开“收到任务消息”可见触发说明和带原信 ID 的取读提示，通知没有正文。排序结论限于本次默认视图。
- 退出组先让插件登记目标邮箱，等对端发现后结束隔离桌面进程树。独立运行 `agent-mail --data-dir <目录> sync --watch`。Docker 发信后，探针按指定会话查询本地入站消息，确认尚无取读、业务确认或分派尝试，才启动原桌面 Profile。原插件接手并恢复目标。中转观察到 Docker 一次、Windows 累计两次成功握手，后者依次对应初次打开和退出后的同步接管。
- 两组都检查原信只分派一次、正文仅在 read_message 后进入模型、随机内容与 reply_to 匹配、原信和回信都完成业务确认。探针在检查完毕后清理实验容器、卷及临时 Profile。

**可选的自动启动原型（未集成到管理器，当前采用手动打开）**

将监听放在登录用户的 Agent Mail 后台进程，复用每数据库单一同步所有者。在本地投递事务提交后通知启动器，并在进程重启时补查积压。探针用 SQLite 轮询演示触发条件，正式实现还应检查可信来源、撤销、归档、有效期及本地明确授权的 Profile 和会话列表。启动器只使用预配置的本地可执行文件和参数，禁止将邮件内容拼入命令行。

按 Profile 合并并发启动，检测现有实例并等待插件就绪。启动器不抢占 Channel 的唤醒租约，不代写分派、取读或业务确认。启动失败应退避、限次并保留邮件。自动启动须单独启用，支持暂停和明确退出后禁止重启。实验使用强制终止模拟进程消失，未验证正常退出意图、系统重启、注销、断网或崩溃循环。未安装常驻服务或配置开机任务。

## 自动绑定与按需恢复

在仓库根目录运行。Docker 沿用下节的镜像与 Rust 构建。Windows 探针需要 DSH、Bun 和已编译的原生客户端，桌面路径按实际安装位置调整。

~~~powershell
bun test ./tests/test_dsh.test.mjs
uv run --locked python docker/lab.py --dsh --native --auto-bind
uv run --locked python docker/lab.py --dsh --native --auto-bind --busy
uv run --locked python docker/lab.py --dsh --native --auto-bind --resume
uv run --locked python scripts/dsh_cold.py native/target/release/agent-mail.exe
uv run --locked python scripts/dsh_cold.py native/target/release/agent-mail.exe --desktop "$HOME/scoop/apps/deepseek-harness-pre/current/DeepSeek Harness.exe"
~~~

Docker 每台设备在同一 SDK 宿主中加载两个会话，不指定固定 ID。空闲、忙碌和重启恢复三组均验证目标收发、旁路会话零额外轮次及每设备一条同步连接。

Windows 探针先在临时目录创建两个持久化会话，再启动 Web 或 Electron，只允许其中一个按需恢复。两个宿主均在投信前观察到一个监听邮箱、零个活动 Agent。投信后只创建目标 Agent，完成取信、关联回复和两条业务确认。使用本机模拟模型和本机对端，通过宿主事件验证生命周期，不检查界面渲染。

## Rust 原生双设备验收（2026-12-27）

Agent Mail 0.3.4-dev.2 的 Linux release 二进制通过下列三组。需要下节的三个本地镜像和 rust:1-bookworm。从仓库根目录运行 PowerShell。构建输出卷由测试只读挂载，修改 Rust 代码后应重新构建。

~~~powershell
docker run --rm -v "${PWD}/native:/src:ro" -v agent-mail-dsh-build:/cache -w /src -e CARGO_HOME=/cache/cargo -e CARGO_TARGET_DIR=/cache/target rust:1-bookworm cargo build --release --locked --bin agent-mail -j 5
uv run --locked python docker/lab.py --dsh --native
uv run --locked python docker/lab.py --dsh --native --busy
uv run --locked python docker/lab.py --dsh --native --resume
~~~

中转容器用 workerd 运行管理版 worker/index.mjs，创建临时租户并签发两张一次性登记码。设备各自使用 Rust CLI 初始化、登记、导出公开卡，经测试控制端交换卡和指纹，调用 pair-device --all。这里的全量共享只用于一次性设备。两端通过 HTTPS 和 WSS 访问中转，使用独立 SQLite 和密钥。DSH 插件调用 Rust Channel，每台额外初始化一个共享数据目录的 Rust MCP 客户端。Python 负责实验编排、本地模型和只读断言，未启动 Python 同步器。

| Bob 状态 | SDK 提示 | 模型请求 | 完整轮次 | 两端 WebSocket 升级次数 |
|---|---:|---:|---:|---|
| 空闲 | 0 | 4 | 1 | 1、1 |
| 忙碌 | 1 | 5 | 2 | 1、1 |
| DSH 退出后恢复 | 0 | 4 | 1 | 1、1 |

Alice 均只提交 1 条提示，完成 2 轮。双方均验证一次自动通知、工具顺序、随机正文、关联回复、两条业务确认、各自两条已提交信封、无待发或异常积压。忙碌时收到通知后才释放第一轮模型响应。恢复组保留 MCP 在线，由测试程序重启 SDK 并调用 session/resume，未验证整机离线或远程启动 DSH。共享同步另用 cargo test --locked --release --manifest-path native/Cargo.toml --test daemon -- --test-threads=1 验证连接接管和握手挂起时 HTTP 补收。

## Windows Web 与 Electron 后台会话验收（2026-12-27）

两次均使用 DSH 0.3.0-rc.5、独立的临时 DSH_HOME、Windows Rust release、回环模拟模型和本机测试对端。界面与 Docker 中转分开验证。桌面端使用独立 Electron 用户数据目录，Playwright 连接测试实例的回环调试端口。没有在日常会话启用调试。

1. 用 sdk profile 和回环模型创建 Mail Target、Other Session，分别完成一轮。保存目标原生会话 ID。按 [Channel 配置](native-channel.md)在对应 web 或 desktop profile 加载插件，只绑定 Mail Target。启动宿主并在会话搜索中打开目标，确认原生邮箱已登记。
2. 切换到 Other Session 后，用另一条隔离 Rust Channel 发送随机邮件。保持前台不动，在对端验证 reply_to 和回复内容，取读并确认回信。两种界面均保持 Other Session 选中，Mail Target 出现未读圆点。业务确认与界面已读独立。
3. 切回 Mail Target，显示从 1 轮 1 步变成 2 轮 5 步。新增折叠卡片“收到任务消息”。展开可见“这条通知触发了本轮回复。”及固定取读提示和 UUID。通知未含正文，模型在 read_message 后才看到随机正文。两种界面原信与回信各只分派一次。

该组界面测试验证的是先打开目标后切到另一会话的行为，未覆盖从未加载的后台目标、所有会话自动绑定或在线模型自主决策。

## Docker 双设备与 SDK 自动收信

2026-12-27 在 Linux x64 使用 Node.js 24.22.3、官方 npm 包 @deepseek-ai/dsh 0.3.0-rc.5 和两个独立的 dsh sdk 进程验证。每端加载仓库的 plugins/deepseek，使用 Python Agent Mail、独立设备密钥与 SQLite 数据卷。两张内部网络只有 workerd 中转同时接入。每端模型服务仅监听本容器的回环地址，按脚本返回 Chat Completions 流式工具调用。运行期无需联网或真实模型凭据。

从仓库根目录运行。若已有 agent-mail-lab:local 和 agent-mail-codex-lab:local 可跳过前两行。构建阶段需要网络。DSH 直接依赖版本已指定，npm 间接依赖可能随时间变化。

~~~powershell
uv run --locked python docker/build.py
uv run --locked python docker/build_codex.py
docker build -f docker/Dockerfile.dsh -t agent-mail-dsh-lab:local .
uv run --locked python docker/lab.py --dsh
uv run --locked python docker/lab.py --dsh --busy
uv run --locked python docker/lab.py --dsh --resume
~~~

测试通过 session/working-directory/get 创建会话。Alice 只提交一次 SEND，使用 list_sessions 发现 Bob，通过 send_message 发出随机问题。Bob 从插件通知取得 ID，调用 read_message，从工具结果提取随机正文，再调用 reply_message、ack_message。Alice 收到回信通知后自动执行 read_message、ack_message。两端分别核对一次分派、一次通知、回复关联、两份业务确认和同步队列清空。每端每个插件实例限一次自动唤醒。

| Bob 场景 | SDK 提示数 | 模型请求数 | 完整轮次 | 实测 |
|---|---:|---:|---:|---|
| 已加载，空闲 | 0 | 4 | 1 | 来信触发取读和回复 |
| 忙碌 | 1 | 5 | 2 | 首轮模型返回前已确认分派，首轮结束后才开始邮件轮 |
| SDK 退出，设备同步在线 | 0 | 4 | 1 | 邮件落库时尚未取读或分派，测试程序重新启动 SDK 并调用 session/resume 后自动处理 |

三组中 Alice 均为 1 条提示、6 次模型请求、2 轮。忙碌组 Bob 的 session.status 仅出现一次 running 和一次 idle，session.event 中有两组 turn/start 与 turn/end。统计轮次应使用后者。SDK 可能在用户输入后追加 user 角色的系统提示，模拟服务按测试标记与通知文字定位输入。

覆盖真实 SDK 和插件调度。未覆盖 Web、桌面 UI、Rust 适配器、整机离线、远程拉起进程或在线模型自主选择工具。

## Windows headless 单机实验

从仓库根目录执行。需要 dsh、uv 和 Bun。Windows 上使用 Scoop versions/deepseek-harness-pre 0.3.0-rc.5、Python 3.11 和 Bun 1.5.0 验证。

```powershell
uv run --locked python scripts/dsh_live.py
bun test ./tests/test_dsh.test.mjs
```

## 真实与模拟范围

- 真实 DSH headless 进程、官方插件加载、会话持久化和恢复、Agent.send、三次工具调用，真实 Claude 模式 Agent Mail 适配器和 SQLite。
- 模型端是只监听 127.0.0.1 的固定流式 Chat Completions 测试服务器。Claude 端由脚本扮演 MCP 协议对端，未运行 Claude 的交互 Channel。未使用在线模型或日常会话，未覆盖 Web 或桌面界面样式。
- 测试自动分配临时 DSH_HOME、工作目录、数据库、模型配置和虚拟凭据，禁用会话遥测，使用官方配置层加载本地插件。参考 [DSH 模型配置](https://deepseek-harness.github.io/deepseek-harness/en/guide/providers.html)。

## 可观察结果

1. 首次运行创建会话并完成第 1 轮，进程退出后才激活收件测试。Claude 协议对端通过 send_message 发送并重试同一个 request_id，数据库只有一条未取读请求。
2. 通过 --session-id 恢复并启动第 2 轮。模型响应暂停，直到 SQLite 记录适配器接受分派。第 2 轮完成后真实 DSH 启动第 3 轮。首个通知只有 ID，模型输入中没有正文。
3. 第 3 轮按测试服务器要求调用真实插件的 read_message、reply_message 和 ack_message。仅在取读成功后模型看到原文。Claude 适配器传回 notifications/claude/channel，脚本核对回复关联、取读并确认。
4. 两条记录均已确认，均只分派一次。脚本收到两个轮次完整边界后退出。此实验验证重开后的积压处理，不证明未打开的 DSH 会话能被远程启动。

## 自动唤醒上限

环境变量 AGENT_MAIL_DSH_MAX_WAKES 设置单个插件实例最多发起的自动唤醒尝试，默认 8，0 允许手动取件但不自动调用 Agent.send。限额按尝试扣除，释放或重新绑定同一插件中的会话不会刷新计数。关闭插件再启动会重置限额。超过上限的来信保留，底层仍可能在唤醒租约过期后尝试分派。此限制只能抑制本实例的自动对话回环，无法限制一轮任务内的模型调用次数、跨宿主用量或费用。Bun 用例使用模拟宿主和连接验证计数、绑定隔离、归档以及异步恢复期间的会话变化。
