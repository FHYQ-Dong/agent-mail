# Codex 唤醒与单机通信验收

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

## 哪些消息经过 Worker

两个会话使用同一个本地数据目录时，Rust MCP 直接读写目录内的 SQLite。接收者是本地邮箱时不需要 Worker。即使同一设备已登记到中继，后台同步器仍可能连接 Worker 维护设备目录和其他远程收件，不能据此判定本机消息正文经过了中继。不同数据目录拥有独立身份和收件箱，完成设备配对后才可经中继收发。

同一条未固定身份的 stdio 连接使用每次工具调用的 _meta.threadId 区分 Codex 会话。该值只用于可信本机客户端识别。命令行指定 --harness 和 --session 的连接固定到一个身份，不能按每条请求切换会话。

在仓库根目录运行以下探针。它只使用 Python 标准库和现有 Rust 程序。测试创建一个全新的临时数据目录、一个 stdio MCP 进程和两个随机 Codex UUID，以同名注册两个邮箱，随后检查请求去重、关联回复、双向确认、线程归属和空的远端发件队列。

~~~powershell
uv run --offline --locked python scripts/same_mcp_probe.py --exe native/target/release/agent-mail.exe
~~~

也可以将 Linux 发行包挂载到完全断网的 Docker 容器内运行相同的探针。需要本机已有 python:3.11-slim 镜像。

~~~powershell
$archive = (Resolve-Path dist/linux/agent-mail-0.3.4-dev.7-linux-x86_64.tar.gz).Path
$probe = (Resolve-Path scripts/same_mcp_probe.py).Path
docker run --rm --pull=never --network none --cap-drop ALL --read-only --tmpfs /tmp:exec,mode=1777 --user 65534:65534 -e HOME=/tmp -w /tmp -v "${archive}:/archive.tar.gz:ro" -v "${probe}:/probe.py:ro" python:3.11-slim sh -ec 'tar xzf /archive.tar.gz agent-mail; python /probe.py --exe /tmp/agent-mail'
~~~

Windows 与无网络 Linux 容器均通过 0.2.1 单 MCP 测试。0.3.0 的 GitHub Actions 标签构建也已用 Linux x86_64 发行包通过上述断网测试。两个 UUID 模拟宿主传入的会话标识，不涉及两套真实模型。

## 实际 Codex 进程与消息路径

在 Windows 上通过隔离的 Codex 测试配置，用系统进程快照核对了以下父子关系。此处的代理是本机已有的可选程序。省略代理时，启动器直接启动选定的原生 Codex。

~~~text
测试驱动程序（实际使用中由 VS Code 扩展发起）
└── agent-mail-codex.exe app-server
    └── codex-proxy.exe
        └── codex.exe
            └── agent-mail.exe mcp
~~~

- 启动器读取 CODEX_HOME 下的 agent-mail-launcher.json，按 BIN 启动下游程序。宿主和 App Server 通过 stdio 交换协议消息。
- 实际 Codex 按 config.toml 注册并启动 session_mail。跨设备消息由 MCP 内的同步器收取后写入本机数据库。
- 启动器从同一个本地数据库检查待处理消息、目标会话状态、授权和预算，将消息 ID 作为 agent_message 提示经 thread/inject_items 交给当前会话所属的 App Server。模型按需调用 MCP 取读、回复和确认。
- codex-proxy.exe 属于本机启动链。HTTP CONNECT 代理用于 HTTPS 与 WSS 传输，两者的职责彼此独立。

## Linux 发送端与 Windows App Server

公网探针支持同时指定 -LinuxArchive 和 -Codex。只在自己的专用验收租户使用，执行前阅读 [验收租户和清理说明](VALIDATION.md)。替换示例域名与本机可执行路径，运行时会消耗实际 Worker 用量。

~~~powershell
$site = 'mail.example.com'
$codex = (Get-Command codex.exe).Source
./scripts/public-probe.ps1 -Domain $site -LinuxArchive dist/linux/agent-mail-0.3.4-dev.7-linux-x86_64.tar.gz -Codex $codex
~~~

Linux 发送端通过自身的 MCP 查询新会话、发送问题和读取关联回信，Windows 不挂载该设备的数据库或私钥。接收端启动实际 Codex App Server，使用隔离的 CODEX_HOME 和回环模拟模型。测试分别检查目标邮箱落库、未授权阶段保持空闲、授权后第二轮自动处理、发送端收到确认和关联回复、thread/read 中仅一条用户输入。通过与否不取决于模型最终可见文本。

在本地临时 Wrangler 上，用容器回环转发连接同一测试中继，0.2.1 Linux 发送端与 Windows 实际 App Server 的联合探针通过。观察到一条用户输入、两轮任务、read_message、reply_message 和 ack_message。此次本地单次观测的到达耗时为 407 ms，授权后收到回复及确认为 610 ms。它不代表公网时延，也没有验证在线模型的自主决策。
