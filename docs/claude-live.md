# Claude Code 和 Codex 双端验收

> 验收记录，测试版本和结果按当时环境保留。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

## 两个 Claude Code 经 Docker 中转

2026-12-27 在 Docker Desktop Linux x64 使用两个独立的 Claude Code 2.1.358 客户端、Python Agent Mail 适配器和第三个 workerd 中转容器。两张内部网络只有中转同时接入。每端单独生成设备身份，使用独立数据卷和回环 Messages API 模拟服务。测试不挂载个人配置，不需要真实 API 密钥。仅挂载可信的 Linux x64 可执行文件。

从仓库根目录执行。已有 agent-mail-lab:local 和 agent-mail-codex-lab:local 镜像时跳过前两行。将 $cc 指向官方 npm 包 @anthropic-ai/claude-code-linux-x64@2.1.358 中解出的 package/claude，Windows 版 claude.exe 不能用于 Linux 容器。

~~~powershell
uv run --locked python docker/build.py
uv run --locked python docker/build_codex.py
uv run --locked python docker/lab.py --claude $cc
uv run --locked python docker/lab.py --claude $cc --idle
~~~

- 普通模式下，Alice 用 list_sessions 发现 Bob 并发送随机字符串。Bob 的测试进程等本地来信后启动 claude -p，依次执行 inbox、read_message、reply_message、ack_message。Alice 的模拟服务等本地回信出现，再让客户端查询 inbox 并确认。两端各 5 次模型请求，各观察到 2 个 mail 事件。两份历史中的问题、回信关联与双向确认均通过，待发、隔离和延迟队列已检查。
- --idle 让 Bob 提前完成一轮预热，保持 -p 的 stream-json 输入流打开，启用开发 Channel。收到本地来信后等 8 秒，没有新模型请求才输入 Check inbox。两次均观察到 pipe_written=True、channel_tag=False、extra_prompt=True。请求数不含预热。PASS verify 表示邮件往返与确认成功，自动唤醒需另看这三个字段。

模拟服务按脚本返回 SSE 工具调用。此测试不覆盖在线模型判断、Rust 原生通道或交互式终端。离线环境没有真实 Anthropic 认证，无法据此判定已登录环境的 [Channel 行为](https://code.claude.com/docs/en/channels)。

Windows 运行环境为 Claude Code 2.1.358、Codex CLI 0.180.0。探针使用临时目录、临时邮箱、本机模拟模型和一次性会话 UUID。两端执行的工具调用由测试用例决定，未使用在线模型或个人登录。不要把探针中的自动工具许可复制到日常会话中。

## 可重复运行的非交互式回归

在项目根目录执行以下命令。

~~~powershell
uv run --locked python scripts/claude_live.py
uv run --locked python -m unittest discover -s tests -p test_claude_live.py -v
~~~

真实 Codex App Server 通过 MCP 发出随机问题。真实 Claude CLI 在 -p 模式下接收模拟 API 的 tool_use 帧，先调 read_message，再调 reply_message 和 ack_message。模拟模型必须看见原文随机标记才会触发回复。Codex 读取回信，核对原消息 ID 和回信邮箱，确认后检查两条消息均有回执。测试 API 设置 8 次请求上限，Claude 非交互模式设置 45 秒超时。

实测退出码 0，模型请求 4 次，read_result=True，channel=False，两端确认成功。两项 Channel 标签识别测试通过。此路径通过预置的消息 ID 触发，不证明交互式通知或模型自主处理。普通工具返回内容不会被当作 Channel 标签。

## 离线验证 Channel 适配器

运行 `uv run --locked python -m unittest discover -s tests -p test_channel.py -v`。此路径可以检查 MCP 通知，不依赖 Claude 账号，也无法验证 Claude 客户端是否接纳通知。

## 交互式 Channel 启动诊断

Claude Code 2.1.358 的一次用户实测在欢迎页报告 `api.anthropic.com: Status 403`，随后退出码 1，模型请求数为 0。回环地址只指定模型端点，禁用[非必要流量](https://code.claude.com/docs/en/env-vars)也不保证启动时完全离线。仅据这个状态码无法判定地区、账号或网络策略。脚本不会尝试登录或重试外网。

[官方 Channel 文档](https://code.claude.com/docs/en/channels)要求 Anthropic 认证、功能开关获取及适用的组织授权。模拟密钥不能提供真实准入。传 `--interactive` 会在启动客户端前提示可能外联。仅在接受客户端可能访问 Anthropic 并需要复现启动流程时运行以下命令。

~~~powershell
uv run --locked python scripts/claude_live.py --interactive
~~~

脚本创建临时 profile，指定 --strict-mcp-config 和开发 Channel server:mail，仅允许模拟用的三个 MCP 工具。根据[官方 CLI 参考](https://code.claude.com/docs/en/cli-reference)，自定义开发 Channel 的确认只在交互模式生效，-p 会忽略开发加载参数。[Channel 使用要求](https://code.claude.com/docs/en/channels)还包括服务端准入条件。

- 保留终端默认主题。仅使用脚本提供的 local-test-only 模拟密钥。如果要求真实登录、真实密钥或组织授权，退出并记录状态。
- 检查首次启动的目录信任、MCP 和开发 Channel 提示。只有用户核对临时环境并决定信任后才继续。不手工输入提示或伪造 Channel 标签。
- 默认等待离线来信通知。模拟模型仅在用户文本里看到 source 为 mail 且 message_id 与测试信一致的 Channel 标签时才请求取件。看到 LOCAL-OK 后退出，脚本最多等待 90 秒。只有 channel=True、原文取读成功、双方确认和脚本正常退出才能判定通过。
- `requests=0` 表示没有收到本机模型请求。另一次在目录信任提示处退出的实测也得到此结果。应结合终端启动信息判断，不能单凭计数确定原因。若请求数大于零但 `channel=False`，表示模型输入中未见匹配的通知标签。若 `channel=True` 但 `read_result=False`，则通知已进入模型请求，正文尚未在模型输入中出现。

## 加密中继与真实客户端联调

在原命令后添加 --workerd 和本地 workerd 可执行文件的绝对路径。

```powershell
uv run --locked python scripts/claude_live.py --workerd $exe
```

Codex 与 Claude 使用不同 SQLite 文件和设备密钥，测试脚本在本机交换配对卡。两个方向都检查未同步时对方不可见，再经 Cloudflare workerd 的本机 SQLite Durable Object 同步问题、回复与两份加密业务确认。实测四次投递成功。真实 CLI 和 App Server 连接模拟模型，Claude 为非交互式启动，此结果不覆盖开发 Channel 自动唤醒。
