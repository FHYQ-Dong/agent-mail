# DeepSeek Harness 实际宿主验收

从仓库根目录执行。需要 dsh、uv 和 Bun。Windows 上使用 Scoop versions/deepseek-harness-pre 0.3.0-rc.5、Python 3.11 和 Bun 1.5.0 验证。

```powershell
uv run --locked python scripts/dsh_live.py
bun test ./tests/test_dsh.test.mjs
```

## 真实与模拟范围

- 真实 DSH headless 进程、官方插件加载、会话持久化和恢复、Agent.send、三次工具调用，真实 Claude 模式 Agent Mail 适配器和 SQLite。
- 模型端是只监听 127.0.0.1 的固定流式 Chat Completions 测试服务器。Claude 端由脚本扮演 MCP 协议对端，未运行 Claude 的交互 Channel。未使用在线模型或日常会话，未覆盖 Web 或桌面界面样式。
- 测试自动分配临时 DSH_HOME、工作目录、数据库、模型配置和虚拟凭据，禁用会话遥测，使用官方配置层加载本地插件。参考 [DSH 模型配置](https://deepseek-harness.github.io/deepseek-harness/en/guide/providers.html)。

## 可观察结果

1. 首次运行创建会话并完成第 1 轮，进程退出后才激活收件测试。Claude 协议对端通过 send_message 发送并重试同一个 request_id，数据库只有一条未取读请求。
2. 通过 --session-id 恢复并启动第 2 轮。模型响应暂停，直到 SQLite 记录适配器接受分派。第 2 轮完成后真实 DSH 启动第 3 轮。首个通知只有 ID，模型输入中没有正文。
3. 第 3 轮按测试服务器要求调用真实插件的 read_message、reply_message 和 ack_message。仅在取读成功后模型看到原文。Claude 适配器传回 notifications/claude/channel，脚本核对回复关联、取读并确认。
4. 两条记录均已确认，均只分派一次。脚本收到两个轮次完整边界后退出。此实验验证重开后的积压处理，不证明未打开的 DSH 会话能被远程启动。

## 自动唤醒上限

环境变量 AGENT_MAIL_DSH_MAX_WAKES 设置单个插件实例最多发起的自动唤醒尝试，默认 8，0 允许手动取件但不自动调用 Agent.send。限额按尝试扣除，释放或重新绑定同一插件中的会话不会刷新计数。关闭插件再启动会重置限额。超过上限的来信保留，底层仍可能在唤醒租约过期后尝试分派。此限制只能抑制本实例的自动对话回环，无法限制一轮任务内的模型调用次数、跨宿主用量或费用。三项 Bun 用例使用模拟宿主和连接单独验证计数逻辑。
