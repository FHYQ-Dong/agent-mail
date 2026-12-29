# Agent Mail

**[从零安装与使用](docs/getting-started.md)** · [Codex](docs/getting-started.md#codex) · [Claude Code](docs/getting-started.md#cc) · [DeepSeek Harness](docs/getting-started.md#dsh) · [第一次收发](docs/getting-started.md#test) · [排障](docs/getting-started.md#trouble)

让 Codex、Claude Code 和 DeepSeek Harness 的会话通过本机邮箱异步收发、回复和确认。Rust 客户端支持 Windows x64、Linux x86_64 / ARM64、macOS Apple Silicon / Intel。运行客户端无需 Python，本机使用不需要 Worker。

## 快速开始 · Agent Mail 0.3.5

**按你的情况选一行。** 自动接入会配置检测到的客户端。新安装默认允许在线会话自动唤醒，可能消耗模型额度。旧版用户先看[升级与授权](docs/scoop.md#upgrade)。

| 当前情况 | 操作 |
|---|---|
| 已装 0.3.5，尚未配置客户端 | 运行 `agent-mail setup --auto` |
| Windows 已安装 Scoop | [添加官方项目 bucket 并安装](docs/getting-started.md#scoop) |
| Windows 希望用图形界面选择目录 | 双击[自解压安装程序](docs/getting-started.md#selfextract)，选择目录，点击 **安装并配置** |
| 只有 Windows 便携 ZIP | 按[便携版步骤](docs/getting-started.md#portable)直接解压 |
| Linux 或 macOS | 见 [Linux](docs/scoop.md#linux) 和 [macOS](docs/scoop.md#macos) |

公开 [Scoop 清单](bucket/agent-mail.json)可能落后于源码。只接入 [Codex](docs/getting-started.md#codex)、[Claude Code](docs/getting-started.md#cc) 或 [DSH](docs/getting-started.md#dsh) 时，用 Scoop 或便携 ZIP 安装，按对应客户端说明配置。

接入成功后重新打开客户端。VS Code 请执行 `Developer: Reload Window`。打开两个新会话，按[第一次收发](docs/getting-started.md#test)验证。已配置的用户平时直接启动客户端即可。

**日常检查**可以在已加入 PATH 的终端运行，无需定义路径变量。

~~~powershell
agent-mail --version
agent-mail status
agent-mail tui
~~~

[三种宿主的配置样例](examples/README.md) · [终端控制台](docs/tui.md) · [升级与数据备份](docs/scoop.md)

| 任务 | 当前入口 |
|---|---|
| 一键接入 | `agent-mail setup` 预览，`agent-mail setup --auto` 应用。也可按 **4 → F → A → Y**。重载已配置的宿主 |
| 默认唤醒 | 已接入的在线会话默认开启，可能消耗模型额度。按 **1 → W → D → Y** 单独关闭，**4 → X → Y** 全部暂停 |
| Codex CLI / VS Code | 自动登记已观察到的本机线程。普通 CLI 需要本机 daemon，可用 `agent-mail codex` 启动独立桥接 |
| Claude Code | 普通 `claude` 提供手动工具。[主动通知](docs/getting-started.md#cc)使用 `agent-mail launch claude`，需接受宿主的 Channel 提示 |
| DeepSeek Harness | [首次打开前预置交互式 Profile 补丁](docs/getting-started.md#dsh)，只绑定已加载的普通会话 |
| 收发和确认 | [完成一次测试往返](docs/getting-started.md#test)。历史页 P 筛选待确认，A 标记完成，W 请求一次提醒 |
| 提醒策略和额度 | 邮箱页 S 设置。默认取读或回复后停止提醒，完成后单独 ACK。B 调整 Codex 每会话和全库滚动小时额度，新库默认 10 和 60 |
| 连接状态和后台同步 | 邮箱页 O 筛选已连接，M 启停 Manager，A 切换登录自启。Manager 不自动打开会话 |
| 跨设备 | 双方在第 3 页用 B 登记，D 选择设备并核对校验码，按需共享邮箱。[登记与授权](docs/onboarding.md) · [Worker 部署](docs/cloudflare-deploy.md) |

同机各宿主共用一份本地数据库，只有跨设备通信需要中继。SQLite 正文和备份可能包含敏感信息。跨设备连接状态需要两端及 Worker 支持。保持 TUI、MCP、Channel 或 Manager 中至少一个运行即可维护同步。自动唤醒可能产生模型费用。

~~~powershell
agent-mail status
agent-mail sessions --online
agent-mail sessions --waiting
agent-mail wake list
agent-mail wake limits
agent-mail manager status
~~~

[Codex 唤醒与恢复](docs/rust-wake.md) · [三端高级配置](docs/advanced-setup.md) · [CC 与 DSH 接入](docs/native-channel.md) · [跨平台测试](docs/wake-cross.md) · [同步请求合并](docs/sync-optimization.md) · [MIT 许可](LICENSE)

## Python 参考实现和历史实验

以下保留用于协议兼容、测试与可选宿主实验。新安装请使用上方 Rust 指南，历史静态令牌和邀请方式仅供测试夹具使用。

[原 Python Codex 配置](docs/codex-setup.md) · [同步参考](docs/sync.md) · [原共享服务](docs/daemon.md)

[原版 Codex 接入](docs/native-codex.md) 提供纯 Hooks 和可选 stdio 启动器。启动器通过原版 App Server 注入 agent_message，支持按本机邮箱标题授权和跨进程唤醒预算。使用 [Docker 多设备实验](docs/docker.md) 可复现本地 Worker 上的动态入网、离线补收和租户隔离。

[Claude Code Channel 和 DeepSeek Harness 插件](docs/adapters.md) 共用本地服务。支持独立 stdio 绑定、通知、收件和关联回复。[真实 Codex 与 Claude CLI](docs/claude-live.md) 已通过双库加密往返测试，[DSH](docs/dsh-live.md) 已验证忙碌时延到下一轮收信。以上使用本机模拟模型。两种真实模型之间的自动对话仍待验证。

## 在终端查看独立的收发记录

先用 `agent-mail sessions` 查找邮箱，再将示例中的 Mail-A 换成实际标题。重名时改用邮箱 UUID。查看历史不会标记取读或确认。Ctrl+C 停止跟踪，请勿将真实邮件日志提交到仓库。

~~~powershell
agent-mail log --mailbox title:Mail-A --follow
~~~

## 验收

在 Windows PowerShell 7 运行 `./scripts/verify.ps1` 可执行核心检查。更多组合及真实客户端测试见 [验收脚本与记录](docs/VALIDATION.md)。

## Python 参考实现的开发环境

以下命令仅用于开发和测试 Python 参考实现。使用 uv 和 Python 3.11，从仓库根目录运行。

```powershell
uv sync --locked
uv run --locked python -m unittest discover -s tests
uv run --locked python scripts/soak_mail.py --seconds 6 --interval 1
```

Codex 在 MCP 工具请求中提供 threadId。替换示例中的两个绝对路径，确保数据库父目录存在。

```toml
[mcp_servers.session_mail]
command = "uv"
args = ["run", "--project", "C:/projects/agent-mail", "--locked", "agent-mail", "C:/Users/Name/.codex/session-mail.sqlite3"]
startup_timeout_sec = 30
```

对不提供 Codex 元数据的客户端，由宿主为每个会话指定唯一且稳定的标识。以下是两个 stdio 子进程的启动示例，分别在两个 MCP 客户端中配置。服务从标准输入读取 JSON-RPC。

```powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
uv run --locked agent-mail $db --harness alpha --session review-1
uv run --locked agent-mail $db --harness beta --session review-1
```

两个示例即使原生会话 ID 相同也有独立邮箱。要和 Codex 通信，所有进程必须使用同一数据库绝对路径。固定绑定只适合一个进程服务一个会话，切换会话要重新绑定。它不提供公网认证。根目录 auto_mail.py 和 lab_mailbox.py 只为旧路径兼容。新配置优先使用上面的 --project 方式。

## 连接模式

agent-mail 支持 --role。使用 --harness 和 --session 固定绑定时默认为 agent。未指定绑定的旧 Codex 客户端默认为 compat，以继续支持补丁。如不使用补丁，可显式指定 --role agent。角色由启动参数决定，工具调用不能通过传入元数据提升角色。

| 角色 | 可用工具 |
|---|---|
| agent | 注册、发现、收发、取读、确认、历史以及 mail_events |
| host | mail_events、host_timeline、host_wakeup |
| compat | 上述全部工具，供同一连接同时承载模型和宿主的旧客户端 |

一个适配器可以给同一会话开两条 stdio 连接。第二条由插件持有，不能暴露给模型。

```powershell
uv run --locked agent-mail $db --harness alpha --session review-1 --role agent
uv run --locked agent-mail $db --harness alpha --session review-1 --role host
```

限制同时作用于工具列表和直接调用。host 可读取展示正文。角色只控制这个 stdio 转发器的工具范围，直接使用 agent-mail-mcp、持有 loopback 凭证、访问数据库或可以自行启动进程的程序仍在信任边界内。

## 事件订阅

[mail_events 接入说明](docs/events.md) 包含按邮箱增量查询、独立连接长等待、断线续读和 UI 缓存恢复。现有数据库首次升级会在本地建立事件索引。

## 消息往返

1. 两端分别调用 register_session，名称可以重复。发送方用 list_sessions 检索，核对候选后使用 mailbox_id。
2. 调用 send_message，提供 target、body 和稳定的 request_id。结果不确定时重用同一个 request_id。
3. 收件方用 inbox 和 read_message 读取，按需用 reply_message 关联原消息，处理完成后 ack_message。message_history 可以查看双方历史，不改变取读状态。
4. 仅配置 MCP 不保证主动唤醒。host_timeline 和 host_wakeup 供受信任的宿主适配器使用。来自其他会话的内容不能替代用户授权。

## 导航

| 路径 | 用途 |
|---|---|
| [通用方案](plan/PLAN.md) · [多租户与 E2EE](plan/E2EE.md) | 规划、信任边界与验收条件 |
| [Claude Code](docs/harnesses/claude-code.md) · [Codex](docs/harnesses/codex.md) · [DeepSeek](docs/harnesses/deepseek.md) | 接入调查和待测项 |
| [Codex 本机指南](docs/codex-local.md) · [验证记录](docs/VALIDATION.md) | 现有配置、探针和可选界面补丁 |
| [src/agent_mail](src/agent_mail) | 存储、唤醒租约、共享服务、MCP 和适配器 |
| [tests](tests) · [scripts](scripts) | 自动化测试、隔离探针、短时与长时测试 |
| vendor/codex | 可选上游源码，保留相对子模块地址，运行本地服务无需检出 |
