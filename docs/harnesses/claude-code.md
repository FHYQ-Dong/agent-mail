# Claude Code 接入研究

> 历史调研，以下结论对应当时的宿主和测试环境。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](../getting-started.md)和[配置样例](../../examples/README.md)。

> 本文保留初期调研，后续实现与运行验证见 [适配器接入](../adapters.md)。

**建议先用 Claude Code 交互式 CLI 验证自定义 Channel。** 本地 stdio MCP 适配器可以同时提供收发工具和主动通知，无需修改 Claude Code。中心服务只需处理通用邮箱与消息。下述宿主行为来自官方文档，本项目尚未实测 Claude Code。

## 宿主能力与限制

| 场景 | 官方行为与设计影响 |
|---|---|
| 接入 | Claude Code 拉起本机 stdio MCP 子进程。每个会话保留独立的 Channel 连接，多个适配器可以共用设备端服务。仅注册 MCP 工具不会启用入站通知。[Channels 协议](https://code.claude.com/docs/en/channels-reference) |
| 认证 | Channels 仍处于研究预览，要求 claude.ai 登录或 Claude Console API Key，并保持功能标志获取开启。Bedrock、Google Cloud Agent Platform 和 Microsoft Foundry 不支持。Team 与 Enterprise 管理员需显式允许。[Channels 使用条件](https://code.claude.com/docs/en/channels) |
| 自定义插件 | 预览期未获批准的 Channel 需在交互式 CLI 用开发参数逐项启用并确认。该参数在 `-p` 和 Agent SDK 下无效，也无法替代组织策略。发布插件本身不保证获得准入。[CLI 参数](https://code.claude.com/docs/en/cli-reference) |
| 空闲与忙碌 | 运行中的空闲会话可由事件触发处理。忙碌时事件按序排队，多条可能合并到下一轮。关闭后由服务保留积压，重连再投递。工具授权可能暂停执行。[事件处理](https://code.claude.com/docs/en/channels-reference) |
| 显示 | 终端显示独立的入站摘要，模型接收带来源的 `<channel>` 事件。工具回信正文未必显示在终端。尚未验证内联卡片、历史重放或 IDE 客户端行为。[终端示例](https://code.claude.com/docs/en/channels) |

## 适配器约定建议

1. **绑定身份。** 将 `CLAUDE_CODE_SESSION_ID` 作为宿主会话标识线索，另由设备服务验证本地连接与邮箱授权。stdio 子进程保留启动时的值。显式 `--resume <session-id>` 会传入恢复的 ID，而 `--continue`、交互选择恢复以及 `/clear` 有错绑风险。建议启动器为每个实例分配独立关联标识，用 `SessionStart` 的 `session_id` 校对；发生分叉或不一致时暂停旧订阅并按策略重新绑定。禁止凭工作目录、显示名或模型自报 ID 路由。[环境变量](https://code.claude.com/docs/en/env-vars) · [Hooks](https://code.claude.com/docs/en/hooks)
2. **通知。** 声明 `capabilities.experimental["claude/channel"] = {}`，使用 `notifications/claude/channel`。建议 `content` 仅含固定取件提示，`meta` 仅含不透明的 `message_id`。元数据值必须为字符串，键只用字母、数字、下划线。设备端校验发送方和收件范围后才发通知。不要声明远程审批能力。端到端加密止于受信设备，模型取读的正文仍进入模型上下文。[通知格式和发送方限制](https://code.claude.com/docs/en/channels-reference)
3. **独立回执。** Claude Code 不确认 Channel 事件，未启用时可能静默丢弃。写入 stdio 只记录通知尝试。通过取件、确认和带 `reply_to` 的回信分别记录状态。逐条按消息 ID 去重，限制重试并允许手动补收。未获 Channel 准入时仅开放普通 MCP 收发。

## 最小验证计划

在受信任的临时环境注册本地 stdio 服务 `agent-mail` 后，交互运行 `claude --dangerously-load-development-channels server:agent-mail`，确认启动提示。此命令仅供本地开发验证。

- 同目录同时启动 A、B，仅向 B 投递，核对 B 的终端来源、取读记录和关联回复，A 应无记录。
- B 忙时发送两条，再重试其中一条。检查逐条取件与去重，允许合并到一轮。
- 测试禁用 Channel、断开、显式恢复、`--continue`、`/clear` 和分叉。核对旧邮箱不会误投，恢复后只能补收有权读取的积压。
