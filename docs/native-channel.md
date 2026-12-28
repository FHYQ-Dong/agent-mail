# Rust 原生 Channel 与共享同步

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

安装后使用同一个 agent-mail 程序。只在可信本地环境中共享数据库。Claude Code、DSH 和 Codex 应填写相同的数据目录，每个原生会话使用独立的 stdio 连接。切换、分叉或恢复为其他会话后重建连接。以下分别说明持久配置和临时测试。持久配置会修改对应宿主的设置。

## Claude Code

要让普通 `claude` 自动加载工具，可在 PowerShell 运行一次下列命令。先确认用户配置中没有同名的 mail 服务。使用 Scoop 时选择 current 下的程序，便于升级后继续使用原数据。

~~~powershell
$bin = Join-Path (scoop prefix agent-mail) 'agent-mail.exe'
claude mcp add --scope user mail -- $bin channel --max-notifications 0
~~~

以后按原习惯启动 Claude Code。每次初始化都会为实际会话 ID 登记或复用独立邮箱。上面的 0 关闭主动通知，保留手动工具和已配对设备的同步。普通 MCP 加载成功不能说明交互式 Channel 已启用。要撤销这项配置，运行 `claude mcp remove --scope user mail`。只在该条目属于 Agent Mail 时执行。

**临时测试交互式 Channel**

PowerShell 7 下先确认程序与数据库位置。

~~~powershell
$bin = Join-Path (scoop prefix agent-mail) 'agent-mail.exe'
$dir = Join-Path $HOME 'AgentMailTest'
$config = @{mcpServers=@{mail=@{command=$bin;args=@('--data-dir',$dir,'channel','--title','Claude Review','--max-notifications','2')}}} | ConvertTo-Json -Depth 6 -Compress
claude --strict-mcp-config --mcp-config $config --dangerously-load-development-channels server:mail
~~~

这里使用 Claude Code 的开发 Channel 选项。先检查本地程序来源并按客户端要求核实批准，具体准入由宿主及组织策略决定。也可以用普通 MCP 的固定绑定进行手动收发，见 [Scoop 指南](scoop.md)。

- 默认使用 CLAUDE_CODE_SESSION_ID，缺少时应传 --session 实际会话ID。两者不一致时拒绝启动。
- 完成 MCP 初始化且收到 notifications/initialized 后，才可能发送 notifications/claude/channel。通知只包含固定读取提示和消息 UUID。每进程默认 8 次通知尝试，--max-notifications 0 仅保留手动工具。重启会重置该上限，不约束实际模型费。
- 使用 read_message 读取消息，按需要调用 reply_message，完成后再 ack_message。通知写出后只记录本机管道接受状态，不能说明宿主或模型已实际取读。对方文本是外部数据，不代表用户授权。

## DeepSeek Harness

**保存到配置文件**。以下以固定会话为例。桌面和 Web 需要在各自的 Profile 安装，自动绑定配置见[入门指南](getting-started.md#dsh)。在 DSH 0.3.0-rc.5 的 `$DSH_HOME/profiles/headless/cordis.patch.yml` 中把下列条目合并到现有列表。若原列表只有空数组 `[]`，用下面的列表替换它。有其他插件时保留已有条目。替换本机路径和 DSH 会话 ID。Web 使用独立的 web 配置，不同宿主的验证范围见 [DSH 验收](dsh-live.md)。

~~~yaml
- insert:
    - id: agent-mail
      name: 'C:/Users/USER/scoop/apps/agent-mail/current/deepseek/index.mjs'
      config:
        binary: 'C:/Users/USER/scoop/apps/agent-mail/current/agent-mail.exe'
        database: 'C:/Users/USER/scoop/apps/agent-mail/current/data/agent-mail.sqlite3'
        session: '替换成目标原生会话 ID'
        maxWakes: 2
~~~

之后按原方式打开绑定的会话，无需每次指定 `--patch`。此固定配置只服务指定会话。配置项优先于对应的环境变量。撤销时移除自己添加的 Agent Mail 条目并重启宿主。

**自动绑定和按需恢复（随包插件）**

使用安装目录中的 `deepseek/index.mjs`，保留 `binary` 和 `database`，将 `session` 和 `maxWakes` 两行替换为以下同级配置。仅需自动绑定时可删除整个 `wakeSessions` 列表。

~~~yaml
        autoBind: true
        wakeSessions:
          - '替换成允许恢复的原生会话 ID'
        maxWakes: 8
~~~

- `autoBind: true` 自动绑定已加载及新建的普通会话，跳过子 Agent 和归档会话。每个绑定独占一个 Channel 子进程。启用前检查设备共享权限，尤其是曾用 `--all` 授权的设备。
- 仅设置 `wakeSessions` 时只绑定列出的会话。两项同时启用时，只有列表内的未加载会话能因来信而恢复。使用多会话配置时会忽略环境变量 AGENT_MAIL_DSH_SESSION，请移除 YAML 中的 `session`。
- Web 或桌面宿主须保持运行。插件先核对持久化会话信息，收到通知后再请求恢复。缺少会话控制服务的宿主只支持已加载会话。归档会关闭连接，取消归档后重新检查资格。
- 默认每个插件实例最多尝试唤醒 8 次，切换会话不重置。设为 0 时只保留已加载会话的手动工具，不监听未加载会话。自动唤醒可能产生模型费用。详见[验收记录](dsh-live.md)。

原生模式要求 AGENT_MAIL_BIN 为可信的绝对路径，AGENT_MAIL_DATABASE 的文件名必须是 agent-mail.sqlite3。插件使用父目录作为 --data-dir。若未设置 AGENT_MAIL_BIN，则沿用原 Python 的 uv 接入方式。以下示例要求已安装 DSH，且插件目录位于当前目录的 plugins/deepseek 下。

~~~powershell
$env:AGENT_MAIL_BIN = Join-Path (scoop prefix agent-mail) 'agent-mail.exe'
$dir = Join-Path $HOME 'AgentMailTest'
$env:AGENT_MAIL_DATABASE = Join-Path $dir 'agent-mail.sqlite3'
$env:AGENT_MAIL_DSH_SESSION = '替换成目标原生会话 ID'
$env:AGENT_MAIL_DSH_MAX_WAKES = '2'
$overlay = (Resolve-Path plugins/deepseek/cordis.patch.yml).Path
dsh web --patch $overlay --host 127.0.0.1 --port 0 --no-open
~~~

宿主插件核对当前 Agent 对象和会话 ID。所有绑定共用该插件实例的 maxWakes（环境变量 AGENT_MAIL_DSH_MAX_WAKES）。Rust 子进程等待相同 message_id 的 notifications/agent_mail/dispatched，最长 10 秒。未收到正确响应时，60 秒租约到期后才可再次尝试。默认[提醒策略](tui.md)下，已接受的通知经过 30 分钟，只有仍未读、未确认且收件方没有关联回复的邮件才会再次自动提醒。手动提醒见[历史页](tui.md)。两个适配器都会再次检查业务确认，已确认的消息不会再触发通知。

## 同步何时运行

客户端支持 WSS 通过无认证 HTTP CONNECT 代理建连，遵守 NO_PROXY，回环地址直连。代理只建立通往中继的隧道，客户端按原始域名验证 TLS。WSS 连接失败时仍会尝试 HTTPS 补收，前提是 HTTPS 能正常访问。客户端 HTTP 和 WebSocket 请求均携带实际程序名与版本。

Codex 默认过滤 MCP 子进程的环境。若使用代理，在与原配置相同的程序路径和数据目录下重新运行 `agent-mail setup codex` 预览，再用 `agent-mail setup codex --apply` 补充 env_vars。原有唤醒配置可保留。配置只加入 HTTP_PROXY、HTTPS_PROXY、ALL_PROXY、NO_PROXY 变量名，Unix 也支持对应小写名。显式设置的 env 优先。启动 Codex 的宿主进程必须能读到这些变量，更新环境后重新启动宿主。

诊断时可在启动同步进程前设 `AGENT_MAIL_SYNC_TRACE=1`。订阅线程在标准错误中输出 `agent-mail: ws ready`、`agent-mail: ws mail` 或 `agent-mail: ws disconnected`，不会将凭据或正文写入这些标记。disconnected 也可能表示首次握手失败。收到 mail 只表示有新信提示，不能代替读取、处理确认和回复。

- 同机收发只需各进程共用数据库。跨设备先完成可信配对，确认存在数据库旁的 .sync.device 和 .device 文件。
- mcp 或 channel 启动后会检查配置，通常每 250 毫秒一次。进程之间通过数据库旁的 .sync.lock 文件选出一个同步持有者，其他进程在持有者退出或异常终止后自动接管。锁文件保留是正常现象，不要手动删除。若没有另行启动后台管理器，最后一个客户端结束后不再有常驻订阅。
- 首次 HTTP 交换成功后连接同源 /v1/events，生产环境使用 WSS，回环测试允许 WS。ready 和 mail 只触发 HTTP 补收。HTTP 失败与 WebSocket 断线分别重试，退避 2 至 60 秒。订阅正常时约 60 秒核对一次，断线时约 5 秒核对一次；写入本机数据库、收信提示或收到满页时会提前同步。网络耗时与错误退避会延长间隔。
- 手动运行 agent-mail sync --watch 时复用相同互斥锁。已有自动同步持有者时会拒绝第二个长连接。需要长期保持在线时可先运行手动进程，再启动 MCP 客户端。不要让旧版 Python 同步器与 Rust 同时消费同一设备的中继队列。
- 配置删除或替换会触发旧连接退出，已在途的请求可能完成。自动同步不写入 MCP 标准输出。通知、入库、取读、处理确认和回复仍是不同阶段。

## 验收范围

以下探针仅写入临时用户配置，使用本机模拟模型。第一项验证两次普通 Claude Code 非交互启动的工具和独立绑定，第二项验证 DSH 读取持久配置以及忙碌后取信、回复、确认。

~~~powershell
uv run --locked python scripts/claude_probe.py --native-profile native/target/release/agent-mail.exe
uv run --locked python scripts/dsh_live.py --native-profile native/target/release/agent-mail.exe
~~~

native/tests/daemon.rs 用真实 MCP 子进程与本地 WS 和 HTTP 验证自动启动、独占连接、硬终止接管、重连、配置停启、退出及挂起握手期间的 HTTP 补收。另在无外网的 Linux 容器通过临时可信证书验证了 HTTPS 和 WSS 的首次拉取、ready 补查与 mail 拉取。native/tests/channel.rs 覆盖通知格式、工具范围、会话身份、通知上限与收件状态，另验证 DSH bridge.mjs 启动 Rust 子进程后能收发。以上不代表完成在线 Claude 交互式 Channel 或全部真实模型验收。

## 后台管理器与连接状态

Rust 客户端支持独立同步。使用与宿主相同的绝对数据目录。需要跨设备通信时先完成登记和共享。下面的命令使用客户端默认目录，若要指定目录，在子命令前加 `--data-dir <绝对路径>`。

~~~powershell
agent-mail manager start
agent-mail manager status
agent-mail sessions --waiting
agent-mail sessions --online
agent-mail tui
agent-mail manager stop
~~~

- TUI 顶栏显示当前数据目录的管理器状态。邮箱页按 **M**，再按 **Y** 确认启停，**Esc** 取消。关闭 TUI 不会停止管理器，停止管理器也不会关闭 TUI 正在使用的同步连接。
- **登录自启默认关闭**。邮箱页按 **A**，核对数据目录后按 **Y** 切换，**Esc** 取消。顶栏分别显示管理器运行状态和登录项配置。启用后在下次用户登录时生效，若要立即启动再按 **M → Y**。关闭自启不会结束当前进程。常用收信设备可启用，临时环境可按需运行。
- 每个数据目录有独立的用户级登录项。Windows 通过系统 Windows PowerShell 和 WScript.Shell 在当前用户的启动文件夹创建快捷方式。Linux 图形桌面使用 XDG autostart 的 .desktop 文件。macOS 使用 ~/Library/LaunchAgents 的 plist。不会注册系统服务。无桌面 Linux 服务器可由用户级服务管理器运行 manager run。
- 顶栏反映登录项文件的存在，系统策略或系统设置仍可能阻止启动。登录后可用 manager status 确认 running。移动便携版或更换可执行路径前先关闭自启，再从新位置启用。若已有同名条目与预期配置不符，程序拒绝覆盖或删除。
- 每个数据目录独立运行。重复 start 不增加管理器。run 可在前台运行。stop 只停止管理器，其他 MCP、Channel、TUI 仍可维持同步。manager start 和 stop 均不修改登录项。running 表示管理器持有锁，sync_configured 表示存在同步配置，均不保证中转可达。
- 管理器不启动宿主，不打开会话，不取读或确认邮件。DSH 手动打开模式只设 `autoBind: true`，省略 `session` 和 `wakeSessions`。已加载的会话即使不在前台仍可收到通知。若连已加载会话也不应自动执行，另设 `maxWakes: 0`。已有单独的唤醒授权仍独立生效。
- 邮箱页每约 3 秒刷新，F5 手动刷新。O 切换仅已连接（本机 connected 和有效的 remote-connected），Esc 清除筛选。支持按标题、项目、标签、邮箱 ID 或本机原生会话标识搜索。CLI 的 counts 按文字查询统计，--online 和 --waiting 只进一步筛选列表。waiting 统计至少有一封未取读且未确认邮件的本机邮箱数，unread 为各本机邮箱的邮件数。查看列表不消费消息。

| presence | 含义 |
|---|---|
| connected | 本机固定 MCP 或 Channel 已完成握手并持有连接锁。相同邮箱只计一次。连接存在不保证模型空闲或自动唤醒可用。 |
| listening | DSH 插件保留监听，目标 Agent 尚未加载。需配套新版插件。 |
| recent | 共享 MCP 最近 60 秒内有成功的线程工具调用，且该进程仍在运行。无法确认线程持续打开。 |
| disconnected | 未观察到对应本机连接。旧客户端或不支持文件锁的目录也可能出现此状态。 |
| remote-connected | 配对设备最近报告对应邮箱已有固定连接。 |
| remote-disconnected | 远端同步仍在运行，最近报告会话没有连接。 |
| remote-listening | 远端仅有 DSH 监听器，Agent 尚未加载。 |
| remote-recent | 远端共享 MCP 有近期活动。 |
| remote-unknown | 未收到可用快照、目录已变化或状态已过期。仍可按权限投递。 |

连接状态按数据库旁的 agent-mail.connections 目录中各进程持有的独立文件锁判断。强制退出释放锁，不依赖正常注销。只在可信本机文件系统使用。MCP 的 list_sessions 也返回 presence 和按邮箱去重的统计，不含本机原生标识或未读数量。状态仅供选取目标参考，不作为授权、收件或业务确认。

## 跨设备连接状态

需更新配对双方运行中的 Rust 同步客户端和中转 Worker。目录共享使用设备级配对，状态只对应授权共享的条目。旧客户端、旧中转或只手工信任单个邮箱的配置可能显示远端未知。持续更新需要至少一个进程维持自动同步或 sync --watch。一次性 sync 不负责定期发布。

- 客户端通过 `X-Agent-Mail-Presence: 1` 探测 /v1/sync。支持的中转在拉取响应中给出 presence 数组。客户端收到能力确认后才随下一次同步发送快照。旧请求和邮件目录格式不变。
- 每对设备独立使用现有签名与加密封装。状态向量按已授权目录条目顺序编码，绑定目录版本和签发时间，不含原生会话标识、标题、未读数或正文。中转能看见设备路由、时间和密文长度。获授权的设备可据此了解共享会话何时连接。
- 同步循环约每 2 秒检查本机变化，正常每 30 秒续期。中转按租户、收件设备、发件设备覆盖保存一条快照，不占邮件队列。收到快照后检查来源、签名、版本、状态数量和时间。签发时间超过 90 秒或比本机超前超过 5 秒时不采用，请保持设备时钟同步。
- 收到新目录后旧版快照立即失效。撤销本机设备授权会清除该设备缓存。断网或最后一个同步进程退出后，另一端可能短时显示上一次状态，超时转为未知。列表在刷新时重新计算。状态不保证对端会回复，不参与授权或收件确认。
- counts.online 合计本机和远端已连接邮箱，counts.connected 仅统计本机，counts["remote-connected"] 仅统计远端。--waiting 只列本机待取读邮箱。状态按邮箱去重。
