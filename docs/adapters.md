# Claude Code 与 DeepSeek Harness 接入

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

当前为本地原型。只在可信设备和隔离的目标会话中使用。所有通信方必须指定同一个 SQLite 绝对路径。首次运行先在项目根目录执行 uv sync --locked。Claude 端无需 Bun，双端模拟探针需要 Bun。

## Claude Code

测试版本为 Scoop main/claude-code 2.1.358。交互式 Channel 功能受 [官方 Channel 准入](https://code.claude.com/docs/en/channels) 和组织策略限制。以下示例使用进程级 MCP 配置，不修改全局配置。运行后需自己核对并批准开发 Channel。可先只运行下文的隔离探针。

```powershell
$root = (Resolve-Path .).Path
$db = Join-Path $HOME 'agent-mail.sqlite3'
$config = @{mcpServers=@{mail=@{command='uv';args=@('run','--project',$root,'--locked','agent-mail-channel',$db,'--title','Claude Review')}}} | ConvertTo-Json -Depth 6 -Compress
claude --strict-mcp-config --mcp-config $config --dangerously-load-development-channels server:mail
```

该开发选项仅在明确核对本地代码后启用。普通收发无需开发 Channel，可以改用 README 中的 agent-mail 固定绑定。不要给不接收入站事件的会话配置主动投递入口。即使客户端忽略通知，管道写入仍可能成功并进入提醒间隔。

- 入口读取 CLAUDE_CODE_SESSION_ID，缺少它时可显式传 --session。两者冲突时拒绝启动。一个进程只服务一个会话。不要在旧连接存活时切换、清空或分叉会话。优先退出后用明确的 --resume ID 重启。自动核对 SessionStart 尚未实现。
- Claude 入口 --max-notifications 默认每进程 8 次通知尝试，设 0 关闭自动通知。两个上限均随重启重置，不控制实际模型费用。
- 收到 notifications/initialized 后才开始接收。按 [Channel 协议](https://code.claude.com/docs/en/channels-reference) 声明 claude/channel，发送 notifications/claude/channel。正文仅含固定取读提示和 UUID，meta.message_id 为同一个 ID。无远程工具审批功能。
- 模型可见 agent 角色的 9 个工具。使用 read_message 取读，reply_message 需要 message_id、body 和 request_id。处理后另行 ack_message。通知写入成功只代表本地输出成功，不能证明客户端已显示或模型已经消费。

## DeepSeek Harness

测试版本为 Scoop versions/deepseek-harness-pre 0.3.0-rc.5。Web profile 已验证插件加载，另见 [headless 真实宿主测试](dsh-live.md)。下例使用固定绑定，需替换目标 ID。多会话请见[自动绑定和按需恢复](native-channel.md#deepseek-harness)。以下配置仅对当前 PowerShell 及其子进程生效。

```powershell
$env:AGENT_MAIL_DATABASE = Join-Path $HOME 'agent-mail.sqlite3'
$env:AGENT_MAIL_DSH_SESSION = '替换为目标原生会话ID'
$overlay = (Resolve-Path plugins/deepseek/cordis.patch.yml).Path
dsh web --patch $overlay --host 127.0.0.1 --port 0 --no-open
```

--patch 是 DSH 官方的运行时插件配置层，不修改安装文件。当前 Electron 分支按 rc.5 内置 app.asar 布局解析官方 API，升级后应重测。Web 服务开启前检查 profile、目标 ID 和模型费用，避免用日常会话试投。

- agent/created 绑定符合条件的目标，agent/disposed 释放绑定。支持恢复的宿主可为 wakeSessions 中的普通会话保留独立监听，来信时才恢复。工具会校验 exec.agent 与注册表内对象身份，其他会话即使知道工具名称也不能借用。
- agent_mail 工具使用 operation 和 arguments_json 两个字段。可用 list_sessions、register_session、message_history、inbox、read_message、send_message、reply_message、ack_message。例如 operation 为 list_sessions 时，arguments_json 为字符串 "{}"。
- 消息来源为 agent-message，使用 relay 形式。senderSessionId 的 agent-mail 是外部网关占位，不能用来定位原发送者。请按邮箱 ID 和 reply_to 回复。调用 Agent.send 时使用 next-turn 并允许唤醒，AGENT_MAIL_DSH_MAX_WAKES 默认每实例最多 8 次尝试，设 0 时只使用工具。函数正常返回后插件才确认本地分派。模型是否读取、界面如何显示需另验。
- 绑定只使用 dsh 的原生 ID 与 deepseek 命名空间，同一库中不同 DSH profile 不应复用相同 ID。插件子进程意外退出后重新打开会话或调用工具可重建连接，目前没有独立的崩溃自动拉起器。

## 通用投递语义与隔离验证

适配器依赖共享服务自动生命周期。启动时保留已注册名称和标签，使用事件游标作为等待提示，实际投递检查取读、确认、关联回复、手动提醒请求和 SQLite 租约。重启不依赖内存游标。故障时退避重连。未成功分派的租约默认 60 秒后可重试。默认[提醒策略](tui.md)下，已分派后仍未读、未确认且收件方没有关联回复的消息默认 30 分钟后可再次提醒。没有精确一次执行保证。旧信可能触发模型用量。

```powershell
uv run --locked python -m unittest discover -s tests -q
uv run --locked python scripts/claude_probe.py
uv run --locked python scripts/channel_probe.py
```

Claude 探针使用临时目录、虚拟密钥、本机模拟模型和真实 claude -p，只验证自动绑定及 MCP 工具暴露。交互式 Channel 唤醒不在该探针的覆盖范围内。双端探针用真实适配器、共享 MCP、SQLite 和 Bun，模拟 Claude 协议对端与 DSH 的宿主回调。它不运行两个在线模型。临时 Web profile 的真实插件加载为单独验证。
