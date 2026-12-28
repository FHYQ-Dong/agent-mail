# Codex 本地接入与实验记录

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

以下命令默认从仓库根目录运行。参见 [通用入口](../README.md)。早期实验记录按当时的版本保留，当前补丁验收见 [验证记录](VALIDATION.md)。

[本地验证记录与复现步骤](VALIDATION.md)

目标是让同一用户在不同设备上的 Codex 会话能互相发消息、回复，并在设备重新上线后补收。本地支持 stdio 共享 SQLite 或多个客户端共用一个 HTTP MCP 实例。本机接收器可以连接已开放控制套接字的 App Server，原生收发卡片已经在隔离 VS Code 中验证。日常 VS Code 插件的自动接入、跨设备身份与云端中继尚未部署。

| 场景 | 当前入口 | 覆盖范围 |
|---|---|---|
| 注册、发送、收件、回复、确认 | auto_mail.py | 本机共享服务与 SQLite |
| 只读收发历史 | message_history | 不改变消息获取与确认状态 |
| 单次投递、持续监听 | receive_mail.py | 同一控制套接字上的已注册目标，可同时绑定多个邮箱 |
| 原生侧边栏、New Agent 与编辑器 | 相邻 codex-patches 的 preview_mail.py | 临时配置、模拟模型、真实 VS Code 和 App Server |
| 独立进程间原生唤醒 | shared_wake_probe.py | 两个临时 App Server 和本地模拟模型，宿主驱动 MCP 工具调用 |

已验证路径都在本机。同一 OpenAI 账号不会自动让两个设备共享此数据库。

## 本地 MCP

### 自动模式（推荐）

各客户端使用以下同一配置，和下方手动 HTTP、直接 stdio 三选一。不要把运行目录或数据库放在其他用户可写的目录或同步目录中。示例使用本机用户自己的 Codex 数据目录。

```toml
[mcp_servers.session_mail]
command = "uv"
args = ["run", "--project", "C:/projects/agent-mail", "--locked", "agent-mail", "C:/Users/Name/.codex/session-mail.sqlite3"]
startup_timeout_sec = 30
```

每个客户端持有一个 stdio 转发进程。第一次启动转发进程时，为该数据库创建一个共享 HTTP MCP 服务。其余客户端复用服务。首次使用 uv 可能需要下载依赖。Codex 可能延迟启动 MCP，所以生命周期以实际 stdio 连接为准。一个客户端的多个标签页未必对应多个连接。

数据库旁的 `<数据库文件名>.runtime` 存放进程锁、客户端锁和临时端口、令牌。仅监听 127.0.0.1。首次启动的进程决定退出宽限时间，默认 5 秒，可在 args 末尾追加 `"--grace", "10"`。最后一个连接断开或相应进程被终止后，服务发现没有活跃锁即开始计时，期间重新连接将取消退出。正常退出后保留数据库和空锁文件。结果不确定的写入不自动重放，重试请复用 request_id。该入口仅代理本项目的无状态 MCP 工具请求，不代理任意 SSE 或反向 RPC。

普通客户端关闭时服务 PID 可以保持不变。在 Windows 实测中，启动共享服务的 Codex App Server 退出时可能连带终止服务。其他存活的启动器每 350 ms 检查服务锁，空闲时也会重新选出一个实例。双进程测试在关闭首端 2.6 秒后、下一次工具请求前确认了新实例和原数据库内容。这个观测时间不是恢复上限。恢复期间可能短暂不可用，进程内状态无法保留。若要使服务进程独立于所有客户端，请使用下方手动模式。

```powershell
uv run --locked python tests/test_auto_mail.py -v
uv run --locked python scripts/board_probe.py --auto --split
```

自动启动服务不会自动注入 Agent 消息。后文的原生唤醒测试使用单独的实验适配器。VS Code 真实窗口可在相邻仓库 codex-patches 根目录运行 `.\.venv\Scripts\python.exe preview_mail.py`。该预览只验证原生提醒的显示。

### 共享进程模式

手动启动一个实例，例如 `uv run --locked agent-mail-mcp C:/Users/Name/.codex/session-mail.sqlite3 --http-port 8765`。服务端和客户端进程都要从环境变量 SESSION_MAIL_TOKEN 取得同一随机令牌，避免将令牌写进仓库或命令行。仅绑定 127.0.0.1。只允许可信本机客户端使用，令牌持有者可声明线程身份。各客户端采用下面的配置，与 stdio 二选一。

```toml
[mcp_servers.session_mail]
url = "http://127.0.0.1:8765/mcp"
bearer_token_env_var = "SESSION_MAIL_TOKEN"
```

各端共享同一运行实例。无状态 HTTP 请求通过 Codex 的 threadId 区分调用者，持久化数据保存在 SQLite。这种手动运行方式由使用者自行启动和停止，单独启动该服务只能主动收件。

### stdio 模式

在需要互通的 Codex 环境中配置相同的脚本与数据库绝对路径。以下是 Windows 示例，数据库所在目录需要已存在且当前用户可写。仅在同一台电脑的可信客户端间共享此文件，不要放进版本库或云同步目录。

```toml
[mcp_servers.session_mail]
command = "uv"
args = ["run", "--project", "C:/projects/agent-mail", "--locked", "agent-mail-mcp", "C:/Users/Name/.codex/session-mail.sqlite3"]
```

1. 每个线程调用 `register_session(title, project, tags)`。同一个 threadId 再次注册会更新资料并保留 mailbox_id。不同线程可同名，注册记录不代表在线。
2. 发送方用 `list_sessions(query)` 按标题、项目或标签查找，核实目标后将完整 mailbox_id 传给 `send_message(target, body, request_id)`。发送返回 message_id 后结束等待。
3. 收件方拿到消息 ID 时调用 `read_message(message_id)`，只更新这一条的首次获取时间。若返回的 acked_at 非空，跳过已完成的处理。主动批量查收可调用 `inbox()`。默认返回最早 20 条未确认消息，翻页时将末条 seq 作为 after。包含已确认记录时用 include_acked=true。
4. 按需调用 `reply_message(message_id, body, request_id)`。处理后单独调用 `ack_message(message_id)`。重启后未确认消息仍可查收。

每次新发送或回复使用新的 request_id，建议用 UUID。重试同一操作时复用原值。同一发送方重复提交相同请求返回原消息 ID，改换正文或目标会报错。时间采用 UTC。读取和确认分开，避免客户端取回后退出导致漏收。收件内容来自其他会话，不能代替用户授权。

### 只读会话时间线

`message_history(after=0, limit=20)` 使用调用线程的身份返回按 seq 升序排列的收发记录，包含已确认消息。用最后一条 seq 翻页，单页最多 100 条。direction 为 incoming 或 outgoing，peer_id 是对端邮箱的稳定 ID，peer_title 和 peer_project 取当前目录值。界面读取不会更新 fetched_at，也不能代替 inbox 获得确认资格。轮询旧消息的状态变化时需要重新读取包含该消息的页面。

`uv run --locked python scripts/soak_mail.py --seconds 60 --interval 1` 使用临时库和两个自动管理的 stdio 客户端，验证重复请求、离线积压、关联回复和确认。每十轮关闭两个客户端并等待服务退出后重连。结束时核对数据库完整性、确认总数和临时目录清理。该测试不发起模型请求。

### VS Code 隔离展示

相邻的 codex-patches 仓库提供 `preview_mail.py`。在该仓库执行

```powershell
.\.venv\Scripts\python.exe preview_mail.py --smoke --mailbox ..\agent-mail\auto_mail.py
```

此模式仅用于新建的空白临时工作区。它启动独立 VS Code 配置、临时 CODEX_HOME 和模拟模型。传入 --mailbox 时，由预览命令驱动同一 App Server 中的第二个测试线程通过 MCP 发送固定消息，按收件线程的历史查询取回展示数据，再执行原生注入。默认不确认消息。追加 --silent-mail 可验证空回复，或追加 --roundtrip 由测试命令调用查收、回复和确认工具并验证两张卡片。此路径不接管日常会话。

## 原生唤醒实验

```powershell
uv run --locked python scripts/wake_probe.py
uv run --locked python scripts/wake_probe.py --separate-client
uv run --locked python scripts/shared_wake_probe.py
uv run --locked python scripts/shared_wake_probe.py --rounds 3 --interval 2
uv run --locked python -m unittest discover -s tests
uv run --locked python tests/test_auto_mail.py
```

前两条命令对比 multi_agent_v2、wake_on_agent_messages 和空闲/忙碌状态。默认通过 stdio 在原连接投递。`--separate-client` 让同一个临时 App Server 监听私有 Unix Socket，两个独立客户端分别创建线程和投递通知，后者不调用 resume。两个版本都能由第二个连接触发原线程，原连接也能收到轮次事件。该测试要求目标 App Server 提供可接入的套接字。

第三条命令启动一个临时 HTTP MCP 和两个独立 App Server，可追加 `--peer <codex.exe 路径>`。第四条交替测试接收器在发送后和发送前启动。接收线程独立查询 SQLite，不从发送端接收待投递 ID。探针持有双方 stdio 连接，为每条连接串行化 RPC。thread/inject_items 只注入 type=agent_message 和消息 ID。/root/mailbox 是合成来源，实际来源从 read_message 读取。探针显式调用 read_message、reply_message、ack_message，模型由本地模拟服务代替。未修改真实 Codex 配置。

### 接收器语义

已开放本地控制套接字的 App Server 可使用独立的接收入口。先在目标线程通过同一数据库注册邮箱。默认仅检查，数据库必须存在，未指定目标时使用当前进程的 CODEX_THREAD_ID。支持 `--thread` 或 `--mailbox` 指定唯一 UUID，二选一。若控制套接字位于非默认位置，追加 `--sock` 和本地路径。

```powershell
$db = Join-Path $HOME '.codex/session-mail.sqlite3'
uv run --locked python -m agent_mail.adapters.codex.receive_mail $db --mailbox $mailboxId
uv run --locked python -m agent_mail.adapters.codex.receive_mail $db --mailbox $mailboxId --deliver-one
uv run --locked python -m agent_mail.adapters.codex.receive_mail $db --mailbox $mailboxId --watch
uv run --locked python -m agent_mail.adapters.codex.receive_mail $db --mailbox $firstId --mailbox $secondId --watch
```

首条 uv 命令仅返回邮箱、未确认数量与状态。第二条最多注入一条到期提醒。第三条持续监听，按 Ctrl+C 停止。投递模式可能触发真实模型请求和用量消耗，只在明确需要时启用。模型是否自动启动取决于宿主版本、multi_agent_v2 和 wake_on_agent_messages。accepted 只说明注入 RPC 成功。未加载会话保留积压，接收器不会调用 resume。确认前可能再次提醒。默认 VS Code 的私有 stdio 不能用该命令直接访问。

多个目标位于同一 App Server 时，可重复传入 --mailbox 或重复传入 --thread。接收器只绑定显式指定的目标，重复 ID 自动去重。默认检查模式按邮箱逐行输出状态。--watch 在一个进程中复用同一批次的连接和在线列表。离线目标独立退避 5 到 60 秒，已加载的忙碌目标等待下一次空闲检查。--deliver-one 仅允许一个目标。

运行 `uv run --locked python scripts/receiver_probe.py` 会使用临时控制套接字、模拟模型和独立数据库测试检查模式、同名离线邮箱隔离、单次投递、重复投递以及两个同名在线线程的后台唤醒。可追加要测试的 codex.exe 路径。无需连接日常会话。

`NativeDelivery.watch(thread, rpc, stop)` 面向持有目标 App Server 连接的宿主。仅绑定已注册线程，发现待处理消息才调用 thread/read，观察到 idle 后再领取消息。状态检查与注入之间仍可能出现新任务。宿主负责串行化连接、响应取消、处理 RPC 异常和重连。只配置 MCP 不会自动接管 VS Code 的 stdio。

SQLite 的 wakeups 表独立于收件状态。多个接收器竞争同一消息时，只有一个拿到 60 秒租约。网络调用在事务外执行。超时或断线后可以在租约过期时重试，旧租约无法覆盖新租约。宿主接受注入后写入 accepted_at，默认仅未取读、未关联回复且未确认的消息在 30 分钟后可再次提醒。ack_message 会停止后续领取，已经在途的提醒仍可能送达。处理方应按消息 ID 去重。当前预览使用独立临时配置，跨设备和实际客户端的常驻监听尚未启用。

在 0.180.0 和 0.180.0-alpha.5.1 上，两个开关同时开启时，空闲根线程启动第二轮，忙碌测试中同一轮出现第二次模型请求。标记作为 agent_message 到达模型，未新增 userMessage。标准 thread/read 不一定显示提醒。仅打开一个开关的空闲对照在 2 秒内未观察到新请求。参考 [原生投递](../vendor/codex/codex-rs/core/src/codex_thread.rs)、[唤醒条件](../vendor/codex/codex-rs/core/src/session/turn_input.rs) 和 [历史转换](../vendor/codex/codex-rs/app-server-protocol/src/protocol/thread_history.rs)。

双进程探针的接收器从持久化消息表发现积压。HTTP MCP 连接本身不提供反向调用宿主 App Server 的能力。真实接入需要按线程登记宿主连接，并在恢复和重连后补查未确认消息。不能用另一个进程盲目恢复正在工作的线程。普通 VS Code 窗口的私有 stdio 连接、官方桌面端与真实模型的自主回复未验证。

## 本地实验与 fork

上游 [openai/codex](https://github.com/openai/codex) 的[个人 fork](https://github.com/FHYQ-Dong/codex) 位于子模块 `vendor/codex`，初始版本为 `c38deaad741577294d6fc4769532ec6c3d07dc79`。克隆父仓库后可用 `git -c core.longpaths=true submodule update --init --depth 1` 检出。实验默认运行 PATH 中的 codex，可将另一个 codex 可执行文件的绝对路径作为位置参数传给探针。

```powershell
uv run --locked python scripts/board_probe.py
uv run --locked python scripts/board_probe.py --bridge
uv run --locked python scripts/board_probe.py --bridge --split
uv run --locked python tests/test_local_store.py -v
```

探针使用临时 CODEX_HOME、两个独立的临时根线程、本地模拟 Responses 服务和显式工具调用。默认共享一个 App Server。`--split` 使用两个独立进程和两个临时 CODEX_HOME。`--peer <第二个 codex.exe 的绝对路径>` 自动启用分进程模式。Windows 上已验证系统 CLI 0.180.0 双进程，以及该 CLI 和扩展内置 0.180.0-alpha.5.1 混合双进程。

| 测试 | 观察 |
|---|---|
| 内置 multi_agent_v2 + agent_message_board_mcp | A 可读回自己的帖子，B 能找到自己的频道。B 搜索不到 A 的频道，指定全名读取返回 channel not found in this board。 |
| 普通 stdio MCP + 共享临时 SQLite | A 发送、B 查收、B 按消息 ID 回复、A 查收成功。校验发送方、正文、回复关联和发送方收件箱隔离。 |

`lab_mailbox.py` 信任启动进程提供的 threadId 元数据，未提供公网鉴权。上述测试由脚本驱动，未运行真实模型、IDE 界面或桌面客户端，也没有构建 fork。探针的数据库随实验结束删除，直接配置的 MCP 使用指定的持久数据库。

首选在 CLI、插件和桌面端共用 MCP 收发接口，效果相同时使用原有插件。CLI 连接共享 App Server 可作为验证路径。上游宿主 [agent-message-board-host](../vendor/codex/codex-rs/agent-message-board-host/src/lib.rs) 按代理树校验成员，通知设置 trigger_turn=false。[官方测试](../vendor/codex/codex-rs/app-server/tests/suite/v2/agent_message_board.rs) 覆盖同树子代理。后续 fork 补丁优先研究独立收件事件和空闲唤醒，保留原生代理树的身份检查。客户端能否渲染独立气泡需另测。

## 数据流

```mermaid
flowchart LR
  A[设备 A 的 Codex] -->|本地 MCP send| W[Cloudflare Worker]
  W -->|鉴权后写入| D[Durable Object 持久收件箱]
  B[设备 B 的接收进程] -->|主动建立 WSS| D
  D -->|有新消息| B
  B -->|刷新未读| V[会话消息视图]
  T[目标线程] <-->|inbox / ack / reply| B
  B -.->|可选兼容提醒| Q[codex queue]
  Q -.->|会显示用户气泡| T
```

同一 ChatGPT 账号和工作区可用于官方远程连接。暂未找到第三方 Worker 凭此枚举所有设备线程并向其发送输入的公开接口。初版建议给个人创建一个通信空间，每台设备单独配对，可独立撤销。不读取或转发 Codex 登录凭据。这种配对不能证明两端登录了相同的 OpenAI 账号。

### 会话身份和显示

- 个人空间内为每个收件箱分配稳定的 mailbox_id，唯一绑定环境 ID 和 Codex thread_id。环境标识区分设备、系统用户和 CODEX_HOME。恢复旧线程沿用绑定，fork 新建绑定，改名不影响历史消息。显示名称、项目和标签允许重复。
- list_sessions 按标签检索并返回设备、项目、标题、短标识和完整 mailbox_id。多条匹配时展示候选，禁止自动选第一条。send 使用已解析的 mailbox_id，reply 按原消息 ID 反查来源。调用方身份由本地适配器绑定，需验证各客户端的线程身份来源，不能仅凭模型填写的名字路由。
- 消息正文通过专用 MCP read_message 或 inbox 获取，保留来源、消息 ID、回复关系和时间。展示端通过 message_history 读取收发记录。隔离 VS Code 原生对话流已验证独立卡片可先于模型回复显示，并在同一预览中关闭再打开会话后恢复。日常会话、其他客户端和云端接入仍需独立验证。
- 默认不以用户身份插入消息。可选兼容模式用 codex queue 发送查收提醒，仍会出现用户气泡。具备宿主连接时优先研究原生提醒，其余环境可主动查收或在已运行轮次的 Hook 中提示有未读。

### 离线投递

一个个人空间对应一个 Durable Object，SQLite 保存会话目录与消息。send 按发送方和幂等键去重，先持久化再推送未读通知。接收器重连后同步已绑定收件箱，线程启动或恢复时另行补查该线程。按消息 ID 去重，避免两个触发器重复投递。新会话不继承同名旧会话的积压。

分别记录 stored_at、fetched_at、acked_at。只有目标会话确认后停止补投，设备取回、侧栏展示或 queue 成功都不能替代确认。reply 关联原消息 ID，回复也可离线保存。重试采用至少一次投递，不保证模型操作恰好执行一次。

### 接收端部署

CLI、VS Code 和桌面端按相同本地环境复用一个接收实例，远程执行环境独立处理。接收器主动建立 WSS，无需开放入站端口。可选 stdio MCP 可能延迟启动，不能依赖首次工具调用触发补投。计划用 SessionStart 的 startup 和 resume 事件注册并确保接收器启动，各客户端需分别验证。仅手动查收无需常驻。

官方 Relay 保持跟踪，待有明确可用的控制端接口支持寻址并投递到已有 IDE 会话后再评估。常规入队不要求接入托管线程的 App Server。

## 本机验证

在目标 Codex 会话的命令环境中运行 `uv run --locked python -m agent_mail.adapters.codex.probe`。需要 uv、可执行的 codex 和运行中的默认控制套接字。wsproto 由项目锁文件管理。探针通过 codex app-server proxy 做 WebSocket 握手，初始化后分页请求 thread/loaded/list，不读取聊天正文。未提供 CODEX_THREAD_ID 时 current_loaded 为 null。

Windows、codex-cli 0.180.0 下两次结果均为 `{"loaded": 0, "current_loaded": false}`。这只说明查询时默认 daemon 没有加载当前线程。不能推出其他 App Server 的线程状态，也不能用历史列表代替活跃线程验证。

## 2026-12-24 补充实测

Windows 上的 VS Code 扩展 openai.chatgpt 26.51218.51550 内置 codex-cli 0.180.0-alpha.5.1。扩展启动 app-server --analytics-default-enabled，通过 stdin 写入 JSONL。公开配置没有共享服务地址，chatgpt.cliExecutable 只指定可执行文件。系统 CLI 0.180.0 的 --remote 支持指定地址，不能据此推断扩展也支持。

在临时 CODEX_HOME 下分别用两个版本验证，未连接实际 VS Code 窗口，未调用模型。

1. 共享服务测试。以 unix:// 启动服务，两个独立 proxy 客户端用 WebSocket 初始化。A 通过 thread/start 创建临时线程，B 用 thread/loaded/list 和 thread/read 均能找到同一 ID。两个版本均通过。
2. 独立服务测试。用扩展内置程序启动 stdio 服务，创建持久线程。未写历史时系统 CLI 执行 `codex queue --thread <UUID> --message <文本>` 返回 no rollout found。用 thread/inject_items 写入合成历史并确认落盘后重试成功。原服务调用 thread/queue/list 查到相同消息 ID 和正文。两次测试分别等待 1 秒和 6 秒，未观察到原服务发出 turn/started。此路径要求共享本地会话存储，无需共享进程。
3. 同一 VS Code 窗口内已验证 queue 双向问答。另有跨窗口成功和失败样本，未核验 App Server PID 或隔离权限等变量。消息与用户输入显示相同。回复按消息 ID 异步关联，避免当前轮阻塞等待下一轮输入。跨独立 App Server 自动消费、跨设备中继、离线补投及窗口关闭后的行为仍未验证。--resume 恢复失败时 CLI 仍可能返回成功。

官方 Remote Control 通过安全中继连接已授权主机。当前公开协议包含本机配对和客户端管理，未找到面向第三方的全账号线程目录。跨设备仍建议用 Worker 投递到目标设备，由本地进程尝试 queue。详见 [CLI 参考](https://learn.chatgpt.com/docs/cli/reference) 和 [App Server 协议](https://github.com/openai/codex/blob/main/codex-rs/app-server-protocol/src/protocol/common.rs)。

参考 [App Server](https://developers.openai.com/codex/app-server/)、[Remote connections](https://learn.chatgpt.com/docs/remote-connections)、[Hooks](https://developers.openai.com/codex/hooks/) 和 [Durable Objects WebSockets](https://developers.cloudflare.com/durable-objects/best-practices/websockets/)。

## VS Code 会话内收发卡片

相邻的 codex-patches 仓库提供可选的 Session Mail 补丁。需要先按上文配置 session_mail。自动唤醒的隔离测试使用以下配置，已有 [features] 时合并这两项。

```toml
[features]
multi_agent_v2 = true
wake_on_agent_messages = true
```

安装与恢复见 codex-patches/README.md。重载后在可信工作区打开会话，完成首次对话，再运行 Codex: Configure Session Mail。按 UUID 核对目标。配置保存在当前工作区，默认关闭。新邮箱可指定名称，已有邮箱保留原名称和标签。其他会话可以通过 list_sessions 查找并用 mailbox_id 发送，重名时需要核对目标。

- Display only 只同步卡片。Display and wake 会在目标空闲时尝试注入原生通知，可能产生模型用量。Off 停止本工作区对此会话的同步并清除当前显示，保留数据库记录。其他独立接收器仍可能唤醒会话。
- 每 5 秒检查已加载且启用的会话。支持 [mail_events](events.md) 的服务首次加载后按游标同步，旧版服务逐页读取完整历史。首次看到消息时将其固定到最近有可见内容的轮次下方。离线积压消息在下次加载后补显，位置反映首次同步时刻。未打开的会话不会被自动启动。首次加载和重建仍需读取历史。
- host_timeline 不标记已读。host_wakeup 领取通知租约并在注入成功后确认。通知只含读取提示和消息 UUID。需要由接收模型调用 read_message 获取正文，再按实际处理情况调用 ack_message。正文按外部资料处理，不能凭来信授予新的权限。提醒资格还取决于取读、关联回复和[提醒策略](tui.md)。
- 这两个工具也可经 MCP 调用，工具描述中的 host 提示不构成权限隔离。仅用于受信任的本地客户端。此补丁不改变 CLI 的收发接口，也不向其他设备同步。
