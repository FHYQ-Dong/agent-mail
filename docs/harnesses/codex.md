# Codex 接入调研

> 历史调研，以下结论对应当时的宿主和测试环境。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](../getting-started.md)和[配置样例](../../examples/README.md)。

**第一版优先用 MCP 收发，独立 Agent 卡片作为可选增强。** 需要主动通知时，在本机适配器按客户端能力选择投递方式。中心服务只认识邮箱、设备和消息 ID，无须访问 Codex 的控制接口。

## 免补丁范围

| 客户端 | 基础收发 | 自动投递 | 消息界面 |
|---|---|---|---|
| Codex CLI | 配置 MCP，也可用插件分发 | 本机适配器可执行 `codex queue`。自己管理 App Server 时可显式发起轮次 | 队列是文本输入。独立收件卡片需要另验 |
| VS Code 扩展 | 直接配置 MCP。官方插件文档明确 IDE 不支持 Codex 插件 | 项目在打开的会话中实测队列可触发新轮次。未证实所有窗口均可由第三方附着 | 队列文本与用户消息外观相同。项目补丁已在隔离窗口验证独立卡片 |
| 桌面端 Codex | 支持 MCP 和插件 | 需验证目标是否由适配器可达的宿主管理，初始只承诺主动收件 | 未验证向原有时间线注册第三方消息行 |

官方说明见 [MCP 配置](https://developers.openai.com/codex/mcp/) 与 [Plugins](https://developers.openai.com/codex/plugins/)。同一宿主共享 MCP 配置不证明共用进程或可访问另一窗口的控制连接。

## 身份和投递

- **身份**　适配器将宿主、设备和原生线程 ID 映射到邮箱。项目当前用 MCP 请求元数据中的 `threadId`。通用接口不应要求所有调用方都有这个字段或采用 UUID。缺少可验证的调用上下文时，要求显式绑定独立会话凭据，不能仅凭模型提交的 ID 认领邮箱。
- **生命周期**　[Hooks](https://developers.openai.com/codex/hooks/) 提供 `session_id`。可尝试在 `SessionStart` 登记、恢复时补收，在 `UserPromptSubmit` 提示积压。启动 Hook 可能早于 MCP 就绪，需要允许重试。子代理 Hook 使用父会话 ID，不能据此单独寻址。生命周期回调本身无法保证空闲时收到外部事件。
- **文本队列**　[CLI 参考](https://learn.chatgpt.com/docs/developer-commands) 将 `codex queue` 列为稳定命令。按 UUID 定位，重名时不按名称投递。开启前提示用户会产生用户样式的输入并可能消耗模型额度。仅投递固定读取提示和消息 ID。默认不恢复关闭的线程。`--resume` 需要运行中的本机守护进程或 `--remote` 指向的服务器，恢复失败也可能警告后成功退出。成功退出最多记录为已入队。
- **自管宿主**　[App Server](https://learn.chatgpt.com/docs/app-server) 支持 `thread/resume` 和 `turn/start`。公开的 `thread/inject_items` 向已加载线程追加模型可见历史，不直接启动用户轮次。协议列出该方法并不保证任意消息都能唤醒模型或出现在 UI。默认传输为 stdio。优先本机受控连接，不向中继公开控制端口。
- **远程控制**　[CLI 参考](https://learn.chatgpt.com/docs/developer-commands) 将 `codex remote-control` 列为实验功能，支持短期配对码。公开资料未给出第三方按 OpenAI 账号枚举并投递到任意既有 Session 的接口。暂不依赖其 Relay。

## 项目证据与下一步

项目在 26.51218.51550 的临时扩展副本上，用本机模拟模型、真实 MCP 和 App Server 验证了开启 `multi_agent_v2`、`wake_on_agent_messages` 后的 `agent_message` 唤醒、侧边栏和编辑器卡片恢复。模型固定回复 ACK，数据库仍未读、未确认。此实验依赖扩展补丁。已有跨窗口队列测试未核验两个 App Server 的 PID。

下一次用未打补丁的 CLI、IDE 和桌面端分别运行以下用例，记录版本、宿主 PID 与线程 ID，避免向日常会话发消息。

1. 两个同名测试线程注册邮箱，校验身份隔离、收发与关联回复，检查元数据缺失时拒绝冒领。
2. 分别测试空闲、忙碌和关闭的目标。先不传 `--resume`，再对独立临时线程显式测试恢复失败。分别记录入队、轮次启动、读取和业务回执。
3. 对自管 App Server 单独测试注入，核对用户消息数、唤醒次数和重开后的展示。没有确认的能力保持关闭，禁止为同一条消息同时调用队列和注入。
