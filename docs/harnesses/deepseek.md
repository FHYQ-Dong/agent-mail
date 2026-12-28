# DeepSeek 接入调研

> 历史调研，以下结论对应当时的宿主和测试环境。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](../getting-started.md)和[配置样例](../../examples/README.md)。

> 本文保留初期调研，后续实现与运行验证见 [适配器接入](../adapters.md)。

优先适配官方 [DeepSeek Harness（DSH）](https://www.deepseek.com/zh/harness/) 的 Web profile。它有会话、收件箱和插件机制，值得先做免修改宿主的原型。以下为公开资料核对，未安装 DSH 或调用在线模型。DSH 仍在预览期，原型应记录上游版本、profile 和插件版本。

## 先区分运行环境

| 入口 | 能力和边界 |
|---|---|
| [官方开源 DSH](https://github.com/deepseek-ai/deepseek-harness) | 命令行可运行 dsh web 启动本地 Web UI。优先在这个进程内加载 Cordis 插件。 |
| [官方 DSH 桌面端](https://deepseek.com/download/) | 有 Windows、macOS 版。需另验桌面安装包的插件权限、profile 和后台生命周期。不能据 Web 版结果宣称桌面可用。 |
| 普通 DeepSeek 网页聊天与手机端 | 本次未查到公开的第三方插件定向唤醒既有对话接口。暂不接入。 |
| [DeepSeek Chat Completions](https://api-docs.deepseek.com/guides/multi_round_chat/) | API 无状态。自建运行器需要保管历史、执行[工具调用](https://api-docs.deepseek.com/guides/tool_calls/)并触发下一轮。API Key 不提供对网页登录会话的控制权。 |
| [OpenCode 使用 DeepSeek](https://api-docs.deepseek.com/quick_start/agent_integrations/opencode/) 等第三方组合 | 根据实际宿主接入。切换模型供应商时保留邮箱绑定。 |

## 官方能力与局限

- [会话控制指南](https://deepseek-harness.github.io/deepseek-harness/en/guide/session-control)中的 `session_send_message` 限同一 Harness 进程的普通目标会话，可跨工作区，只收文本。发送方取自调用会话。Web profile 默认关闭，启用后会扩大会话间可达范围。headless、sdk、sdk-minimal 和 acp 不提供该工具。它适合作为同进程对照实验，无需为跨宿主适配全局开启。
- 该工具对运行中目标会在下一次输入机会插入引导，空闲目标会开启一轮，未加载目标可恢复，已归档或子 Agent 目标不接受。返回的 `message_id` 仅表示入箱。取消后若结果未知，直接重试可能重复投递。运行时未强制限制自动回复次数。
- [插件配置目录](https://deepseek-harness.github.io/deepseek-harness/reference/config-catalog.html)包含 stdio 和 Streamable HTTP MCP。可先提供发现、发信、收信、确认工具。未证实 MCP 调用自动携带受信会话标识，也未证实单靠 MCP 即能唤醒目标。
- [插件实例](https://deepseek-harness.github.io/deepseek-harness/en/reference/cookbook/extension-cookbook)和[核心接口](https://deepseek-harness.github.io/deepseek-harness/en/reference/subsystems/core)提供工具注册、`ctx.agents.get(id)` 和 `Agent.send(message, target, wakeup)`。调度可选 `next-turn` 或 `next-step`，是否允许唤醒单独传入。输入类型为 `UserMessage`，不能据此承诺独立 Agent 卡片。[会话服务](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/session.md)的 `ctx.sessionController.resolveAgent` 可研究用于经授权的冷会话恢复，`resumeQueue` 消费已有队列。

## 建议的最小适配器

1. 在 DSH 宿主进程加载插件，通过本地受认证通道连接设备服务。由插件读取当前会话上下文，用稳定的 DSH 数据目录标识和原生 SessionId 绑定邮箱。进程 ID 只作在线定位。宿主重启时复用邮箱。不能信任模型随意填入的发件人 ID。
2. 插件注册收发工具，转交本地服务。收件端在本机验证来源、解密、去重，再按用户对目标会话的明确授权处理。仅显示模式只更新插件面板。自动模式优先在下一轮传入不含正文的通知，策略组合为 `next-turn` 和允许唤醒。未加载会话默认保留积压。归档和子 Agent 目标拒绝自动投递。
3. 分开记录中心存储、设备收件、宿主入箱、模型取读和处理回执。DSH 的 `send` 返回 void，需核对宿主持久化事件再映射入箱状态。自动回复应限制次数、有效期和额度。业务回复显式关联原消息 ID。
4. [模型认证](https://deepseek-harness.github.io/deepseek-harness/en/guide/providers)留在宿主，设备凭证与端到端加密私钥由本地服务管理。共享 Worker 不接触模型密钥、明文或私钥。若调用在线模型，模型服务商仍可见被送入上下文的内容。

## 最小验收

使用隔离的 DSH Web profile 和两条测试会话，先用内置工具验证同进程行为，再关闭内置工具，由外部测试客户端经本地服务发送。检查发送者身份、目标选择、空闲只启动一次、忙时不打断、后台离线后补收、重试去重和回复关联。独立检查重开后的卡片、用户消息计数与模型输入来源。若只显示普通用户气泡，标记独立展示未支持，保留插件收件面板。最后以不同租户、未配对设备、重复或篡改的信封验证无法触发模型任务。
