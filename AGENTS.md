# Agent Mail 开发约定

- 从仓库根目录运行 uv sync --locked 和 uv run --locked python -m unittest discover -s tests。静态检查用 uv run --locked ruff check src scripts tests auto_mail.py lab_mailbox.py。不要在 vendor/codex 内执行本项目测试。
- src/agent_mail 是安装包。auto_mail 负责 stdio 转发与共享服务生命周期，lab_mailbox 提供 MCP 工具，identity 管理本机绑定，local_store 负责 SQLite，delivery 管理唤醒租约，events 提供事务内事件日志与订阅，tool_access 控制 stdio 工具范围。Codex 专用 RPC 放在 adapters/codex。根目录两个 Python 文件是绝对路径兼容入口。探针放 scripts，测试放 tests。
- 旧 Codex UUID 不得改写。新增工具要显式指定适用的角色。固定会话绑定不能在同一进程中跨会话复用。不要把客户端元数据当作网络认证。不得把收件、宿主接受、取读、业务确认和回复合并为一个状态。未知写入结果只用相同 request_id 重试。
- 目前仅可信本地使用，SQLite 是明文。不要使用真实用户消息做自动化测试。设备端在 src/agent_mail/sync，中继在 worker。仅完成本地联调，禁止提交密钥、令牌或本地数据库。复现见 docs/sync.md。计划见 plan，当前行为和复现步骤见 README 与 docs。
- 跨进程回归运行 uv run --locked python scripts/board_probe.py --auto --split，需要 PATH 中的 codex。使用隔离会话与模拟模型，服务 PID 在首次启动方退出后可能变化。
