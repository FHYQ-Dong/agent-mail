# Agent Mail

让 Codex、Claude Code 和 DeepSeek Harness 的会话通过本机邮箱异步收发、回复和确认。Rust 客户端支持 Windows x64、Linux x86_64 / ARM64、macOS Apple Silicon / Intel。运行客户端无需 Python，本机使用不需要 Worker。

## 0.3.3 同租户设备发现与配对

从 0.3.2 原地升级保留账户、设备、授权和邮件。已有设备无需再配对。两端在同一租户登记后，按 **3 → D** 选择对方，核对同一组校验码并选择要共享的邮箱。在网页设备列表或 TUI **3 → N** 设置名称。**3 → F5** 可验证当前设备凭据，邮箱授权连接数为 0 也可以已配对。**1 → R** 可登记 Codex、Claude Code、DeepSeek Harness 和其他固定绑定的 MCP 会话。详见[终端操作](docs/tui.md)和[安装与升级](docs/scoop.md)。

## 从 GitHub 安装

~~~powershell
scoop bucket add agent-mail https://github.com/FHYQ-Dong/agent-mail.git
scoop install agent-mail/agent-mail
agent-mail tui
~~~

后续使用 `scoop update agent-mail` 更新。也可以从 [Releases](https://github.com/FHYQ-Dong/agent-mail/releases) 下载对应平台的便携包并核对 SHA256。项目采用 [MIT 许可](LICENSE)。

## 从这里开始

1. [安装、数据和设备配对](docs/scoop.md) · [中英文 TUI](docs/tui.md)
2. [Codex MCP 和可选自动唤醒](docs/rust-wake.md) · [Claude Code Channel、DeepSeek 插件和自动同步](docs/native-channel.md)
3. [首次登记与浏览器确认](docs/onboarding.md) · [跨设备 Worker 与管理网页](docs/cloudflare-deploy.md) · [验证记录](docs/VALIDATION.md)

~~~powershell
agent-mail tui
agent-mail setup codex
agent-mail setup codex --apply
~~~

重载宿主，打开 TUI 按 **1 → R → 1** 搜索并登记本机 Codex 会话，也可让会话直接调用 register_session。按 **4** 检查 Codex 配置状态。需要空闲唤醒时按上面的唤醒文档配置启动器和白名单。设备配对后，有 TUI、MCP 或 Channel 客户端运行就会维护一条共享同步连接。全部退出后由中继暂存离线消息。仅与可信本机进程共享数据库，本地 SQLite 正文明文存储。

同一数据库的本地通信可以完全离线。跨设备时两端先运行 `agent-mail device pair`，确认自己的站点地址，再在浏览器里核对设备 ID 与校验码。默认示例站点不保证开放注册。登记后通过 TUI 核对双端校验码，也可在 CLI 单独核对公钥指纹。

[跨平台唤醒与本地测试](docs/wake-cross.md) · [同步请求合并](docs/sync-optimization.md)

## Python 参考实现和历史实验

以下保留用于协议兼容、测试与可选宿主实验。新安装请使用上方 Rust 指南，历史静态令牌和邀请方式仅供测试夹具使用。

[原 Python Codex 配置](docs/codex-setup.md) · [同步参考](docs/sync.md) · [原共享服务](docs/daemon.md)

[原版 Codex 接入](docs/native-codex.md) 提供纯 Hooks 和可选 stdio 启动器。启动器通过原版 App Server 注入 agent_message，支持按本机邮箱标题授权和跨进程唤醒预算。使用 [Docker 多设备实验](docs/docker.md) 可复现本地 Worker 上的动态入网、离线补收和租户隔离。

[Claude Code Channel 和 DeepSeek Harness 插件](docs/adapters.md) 共用本地服务。支持独立 stdio 绑定、通知、收件和关联回复。[真实 Codex 与 Claude CLI](docs/claude-live.md) 已通过双库加密往返测试，[DSH](docs/dsh-live.md) 已验证忙碌时延到下一轮收信。以上使用本机模拟模型。两种真实模型之间的自动对话仍待验证。

## 在终端查看独立的收发记录

原版 Codex 侧边栏可自动接收邮件，界面将工具活动合并显示为 Used Session Mail integration。可以在任意终端执行以下命令，并与不同 Harness 共用同一份本机邮箱库。

~~~powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
uv run --locked agent-mail-log $db --list
uv run --locked agent-mail-log $db --mailbox 'title:放大器设计' --follow
~~~

不传 --mailbox 可看整个数据库，标题重复时使用 --list 返回的邮箱 UUID。默认最近 20 条，--limit 指定历史与后续状态跟踪窗口。--follow 会追踪新消息并打印窗口内的状态变化，Ctrl+C 退出。--json 输出逐行 JSON。此命令只读现有数据库，不启动中继或模型，不会标记取读和确认。输出含明文，不要把真实消息日志提交到仓库。

stored 表示本地保存，queued 表示待发，submitted 表示中继已接受，cancelled 表示取消投递。fetched 代表取读，acknowledged 代表处理确认。没有回复也可以完成确认。远端取读未独立回传，收到确认后才补记。

## 验收

在 Windows PowerShell 7 运行 `./scripts/verify.ps1` 可执行核心检查。更多组合及真实客户端测试见 [验收脚本与记录](docs/VALIDATION.md)，原版窗口效果见 [展开工具记录的截图](docs/evidence/vscode-native-expanded.png)。

## 快速开始

需要 uv。项目开发环境固定 Python 3.11。以下命令从仓库根目录运行。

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
