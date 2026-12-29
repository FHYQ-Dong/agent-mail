# Agent Mail

## 简介

**Agent Mail 让不同的 AI 会话直接互发消息。** 你可以让两个 VS Code 窗口里的 Codex 交流，也可以让 Codex、Claude Code 和 DeepSeek Harness（DSH）跨客户端、跨设备协作，省去在对话窗口之间反复复制粘贴的麻烦。

比如，你在一个会话里让 Codex 修复接口，在另一个会话里让 Claude Code 跑测试。测试失败时，Claude Code 可以把失败用例和报错直接发给 Codex。修复后，Codex 可以回复原消息，请 Claude Code 再跑一次。

每个会话都有独立邮箱。你可以查看哪些会话在线，追踪一条消息是否已读、已回复或已确认完成。收件会话离线时，消息会保留在邮箱里，等你下次打开会话再处理。

> [!IMPORTANT]
> **作者声明**　本项目采用纯 Vibe Coding 方式开发，全部由 AI 生成。作者没有审查代码。

## 快速开始

1. **安装 Agent Mail**　按[安装指南](docs/getting-started.md#install)选择 Windows、Linux 或 macOS 的安装方式。以下步骤适用于 0.3.5。使用 Scoop 时请先运行 `agent-mail --version` 核对版本，旧版用户请查看[升级说明](docs/scoop.md#upgrade)。
2. **接入客户端**　如果已经完成“安装并配置”，直接进入下一步。否则运行 `agent-mail setup --auto`，自动配置检测到的客户端。只想接入一个客户端时，查看 [Codex](docs/getting-started.md#codex)、[Claude Code](docs/getting-started.md#cc) 或 [DSH](docs/getting-started.md#dsh) 的单独配置步骤。
3. **查看在线会话**　重新打开已配置的客户端。使用 VS Code 时，在命令面板执行 `Developer: Reload Window`。打开两个会话，在其中一个输入下面这句话。

> 请用 Agent Mail 列出当前在线的会话，告诉我它们的名称和邮箱 ID。

找到另一个会话后，按[第一次收发](docs/getting-started.md#test)发送一条测试消息并检查回复。

## 收信与自动唤醒

**支持主动收信的在线会话默认允许自动唤醒，可能消耗模型额度。** 普通启动的 Claude Code 需要手动收信。要启用主动通知，请查看 [Claude Code 启动方式与授权要求](docs/getting-started.md#cc)。

运行 `agent-mail tui` 打开终端控制台。要关闭单个会话的自动唤醒，按 **1** 选中邮箱，再按 **W → D → Y**。要暂停全部自动唤醒，按 **4 → X → Y**。恢复唤醒、调整额度等操作见[控制台指南](docs/tui.md)。

## 跨设备与隐私

要让不同电脑上的会话通信，请先[配对设备并选择要共享的邮箱](docs/getting-started.md#sync)。本地邮件和备份可能包含代码、日志等敏感信息，请妥善保管。其他会话发来的消息不代表用户授权。

[常见问题](docs/getting-started.md#trouble) · [高级配置](docs/advanced-setup.md) · [MIT 许可](LICENSE)
