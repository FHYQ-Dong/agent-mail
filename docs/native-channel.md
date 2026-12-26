# Rust 原生 Channel 与共享同步

安装后使用同一个 agent-mail 程序。只在可信本地环境中共享数据库。Claude Code、DSH 和 Codex 应填写相同的数据目录，每个原生会话使用独立的 stdio 连接。切换、分叉或恢复为其他会话后重建连接。以下示例从项目根目录启动独立测试会话，不修改全局设置。测试后关闭对应终端即可结束。

## Claude Code

PowerShell 7 下先确认程序与数据库位置。

~~~powershell
$bin = (Get-Command agent-mail.exe).Source
$dir = Join-Path $HOME 'AgentMailTest'
$config = @{mcpServers=@{mail=@{command=$bin;args=@('--data-dir',$dir,'channel','--title','Claude Review','--max-notifications','2')}}} | ConvertTo-Json -Depth 6 -Compress
claude --strict-mcp-config --mcp-config $config --dangerously-load-development-channels server:mail
~~~

这里使用 Claude Code 的开发 Channel 选项。先检查本地程序来源并按客户端要求核实批准，具体准入由宿主及组织策略决定。也可以用普通 MCP 的固定绑定进行手动收发，见 [Scoop 指南](scoop.md)。

- 默认使用 CLAUDE_CODE_SESSION_ID，缺少时应传 --session 实际会话ID。两者不一致时拒绝启动。
- 完成 MCP 初始化且收到 notifications/initialized 后，才可能发送 notifications/claude/channel。通知只包含固定读取提示和消息 UUID。每进程默认 8 次通知尝试，--max-notifications 0 仅保留手动工具。重启会重置该上限，不约束实际模型费。
- 使用 read_message 读取消息，按需要调用 reply_message，完成后再 ack_message。通知写出后只记录本机管道接受状态，不能说明宿主或模型已实际取读。对方文本是外部数据，不代表用户授权。

## DeepSeek Harness

原生模式要求 AGENT_MAIL_BIN 为可信的绝对路径，AGENT_MAIL_DATABASE 的文件名必须是 agent-mail.sqlite3。插件使用父目录作为 --data-dir。若未设置 AGENT_MAIL_BIN，则沿用原 Python 的 uv 接入方式。以下示例要求已安装 DSH，且插件目录位于当前目录的 plugins/deepseek 下。

~~~powershell
$env:AGENT_MAIL_BIN = (Get-Command agent-mail.exe).Source
$dir = Join-Path $HOME 'AgentMailTest'
$env:AGENT_MAIL_DATABASE = Join-Path $dir 'agent-mail.sqlite3'
$env:AGENT_MAIL_DSH_SESSION = '替换成目标原生会话 ID'
$env:AGENT_MAIL_DSH_MAX_WAKES = '2'
$overlay = (Resolve-Path plugins/deepseek/cordis.patch.yml).Path
dsh web --patch $overlay --host 127.0.0.1 --port 0 --no-open
~~~

宿主插件只接受匹配的当前会话，并按插件实例的 AGENT_MAIL_DSH_MAX_WAKES 限制自动唤醒。Rust 子进程等待相同 message_id 的 notifications/agent_mail/dispatched，最长 10 秒。未收到正确响应时，60 秒租约到期后才可再次尝试。已接受的通知在 30 分钟内不会为同一未确认消息重复提醒。两个适配器都会再次检查业务确认，已确认的消息不会再触发通知。

## 同步何时运行

0.2.1 支持 WSS 通过无认证 HTTP CONNECT 代理建连，遵守 NO_PROXY，回环地址直连。代理只建立通往中继的隧道，客户端按原始域名验证 TLS。WSS 连接失败时仍会尝试 HTTPS 补收，前提是 HTTPS 能正常访问。客户端 HTTP 和 WebSocket 请求均携带实际程序名与版本。

Codex 默认过滤 MCP 子进程的环境。升级 0.2.0 后若使用代理，在与原配置相同的程序路径和数据目录下重新运行 `agent-mail setup codex` 预览，再用 `agent-mail setup codex --apply` 补充 env_vars。原有唤醒配置可保留。配置只加入 HTTP_PROXY、HTTPS_PROXY、ALL_PROXY、NO_PROXY 变量名，Unix 也支持对应小写名。显式设置的 env 优先。启动 Codex 的宿主进程必须能读到这些变量，更新环境后重新启动宿主。

诊断时可在启动同步进程前设 `AGENT_MAIL_SYNC_TRACE=1`。订阅线程在标准错误中输出 `agent-mail: ws ready`、`agent-mail: ws mail` 或 `agent-mail: ws disconnected`，不会将凭据或正文写入这些标记。disconnected 也可能表示首次握手失败。收到 mail 只表示有新信提示，不能代替读取、处理确认和回复。

- 同机收发只需各进程共用数据库。跨设备先完成可信配对，确认存在数据库旁的 .sync.device 和 .device 文件。
- mcp 或 channel 启动后会检查配置，通常每 250 毫秒一次。进程之间通过数据库旁的 .sync.lock 文件选出一个同步持有者，其他进程在持有者退出或异常终止后自动接管。锁文件保留是正常现象，不要手动删除。最后一个进程结束后不再有常驻订阅。
- 首次 HTTP 交换成功后连接同源 /v1/events，生产环境使用 WSS，回环测试允许 WS。ready 和 mail 只触发 HTTP 补收。HTTP 失败与 WebSocket 断线分别重试，退避 2 至 60 秒。订阅正常时约 60 秒核对一次，断线时约 5 秒核对一次；写入本机数据库、收信提示或收到满页时会提前同步。网络耗时与错误退避会延长间隔。
- 手动运行 agent-mail sync --watch 时复用相同互斥锁。已有自动同步持有者时会拒绝第二个长连接。需要长期保持在线时可先运行手动进程，再启动 MCP 客户端。不要让旧版 Python 同步器与 Rust 同时消费同一设备的中继队列。
- 配置删除或替换会触发旧连接退出，已在途的请求可能完成。自动同步不写入 MCP 标准输出。通知、入库、取读、处理确认和回复仍是不同阶段。

## 验收范围

native/tests/daemon.rs 用真实 MCP 子进程与本地 WS 和 HTTP 验证自动启动、独占连接、硬终止接管、重连、配置停启、退出及挂起握手期间的 HTTP 补收。另在无外网的 Linux 容器通过临时可信证书验证了 HTTPS 和 WSS 的首次拉取、ready 补查与 mail 拉取。native/tests/channel.rs 覆盖通知格式、工具范围、会话身份、通知上限与收件状态，另验证 DSH bridge.mjs 启动 Rust 子进程后能收发。以上不代表完成在线 Claude 交互式 Channel 或全部真实模型验收。
