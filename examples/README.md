# Agent Mail 0.3.6 配置样例

首次接入直接运行 `agent-mail setup --auto`，再[重载客户端](../docs/getting-started.md#reload)。已成功接入时无需复制样例或重复添加同名服务。

下面三个样例仅供手动配置，使用同一台 Windows 电脑上的 Scoop 安装目录。先运行 `scoop prefix agent-mail` 和 `agent-mail status`，把文件中的 `C:/Users/USER/scoop/apps/agent-mail/current` 整段替换为真实安装路径。路径中可以有空格。Linux 或 macOS 用绝对路径并去掉 .exe。示例不包含账号或密钥。

| 宿主 | 文件与用途 |
|---|---|
| Codex | [codex.toml](codex.toml) 是手动 MCP 片段。优先用 `agent-mail setup codex` 预览，再加 `--apply`。已有同名块时不要重复追加。自动唤醒用[CLI 或 VS Code 配置](../docs/getting-started.md#codex) |
| Claude Code | [claude.mcp.json](claude.mcp.json) 通过 `claude --strict-mcp-config --mcp-config ./examples/claude.mcp.json` 临时加载。默认 0 次主动通知。如需主动通知，改成正数并按 [Channel 步骤](../docs/getting-started.md#cc) 启动 |
| DeepSeek Harness | [dsh.patch.yml](dsh.patch.yml) 通过 `dsh web --patch ./examples/dsh.patch.yml --host 127.0.0.1 --port 0 --no-open` 试用。默认自动绑定打开的普通会话，不恢复未加载会话。桌面端合并到[对应 Profile](../docs/advanced-setup.md#dsh) |

终端示例从仓库根目录执行。若改用独立数据目录，Codex 的 args 改成 `["--data-dir", "D:/AgentMailData", "mcp"]`，CC 替换 data 目录，DSH 的 database 写为 `D:/AgentMailData/agent-mail.sqlite3`。同时用 `agent-mail --data-dir D:/AgentMailData tui` 管理这份库。

用[首次收发练习](../docs/getting-started.md#test)确认互通。提醒规则和额度在邮箱页按 S 配置，保存在本机库中。跨设备使用[配对流程](../docs/getting-started.md#sync)，不要复制设备身份。
