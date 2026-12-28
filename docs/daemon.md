# 共享服务自动同步

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

本功能默认关闭。先按 [设备同步](sync.md) 初始化本地设备、配对并为该设备配置中继。使用与 MCP 相同的 Windows 用户，在项目根目录的交互式 PowerShell 中运行以下命令。替换示例数据库、租户和中继地址。

```powershell
$db = 'D:\AgentMail\mail.sqlite'
uv run --locked agent-mail-daemon $db enable --tenant personal --url https://relay.example.org
uv run --locked agent-mail-daemon $db status
```

第一行命令设置数据库路径，第二行启用同步并提示隐藏输入设备令牌。设备密钥默认使用 `<数据库>.device`，自定义路径可在 enable 时追加 `--key`。第三行只报告配置文件是否存在，不能验证设备身份、网络或收件状态。

要停用自动同步时，单独执行以下命令。

```powershell
uv run --locked agent-mail-daemon $db disable
```

设置存放在 `<数据库>.sync.device`。整个文件使用当前用户的 Windows DPAPI 保护，并绑定数据库绝对路径。换路径或换用户后需重新配置。不要将令牌写入提示词、MCP 参数、项目文件或共享环境变量。具有当前用户权限的本地程序仍可使用 DPAPI，SQLite 也仍为明文。仅在可信本地环境使用。停用只删除自动同步配置，保留设备密钥、配对和本地消息，不撤销中继授权。

## 运行方式

- 使用项目的 `agent-mail` stdio 入口时，每个数据库的共享服务持有者检查配置，通常在一秒内发现启用、替换或删除。更换前等待旧连接关闭。每个数据库最多有一个自动订阅，与客户端数量和类型无关。只有本地共享服务运行时才会自动同步。
- 启动后先通过 HTTP 验证设备并交换积压消息，再连接同源 `/v1/events`。订阅后再补收一次，覆盖握手期间的空档。收到 `mail` 或 `ready` 只触发补收。提示不携带消息内容，实际消息和回执仍由现有加密同步协议处理。
- 空闲时每 0.5 秒检查 SQLite 的 `PRAGMA data_version`，其他连接提交会触发同步，包括注册或更名。该检查涵盖整个数据库，无关写入也可能引起额外请求。长连接在线时约每 60 秒核对一次，断开时约每 5 秒补收一次。失败重试从 2 秒递增至 60 秒，网络耗时会延长间隔。只接受 HTTPS 中继，测试可用回环 HTTP。
- 最后一个 MCP 客户端离开并超过共享服务宽限期后，持有者请求关闭连接，最多等待同步线程 6 秒。正在进行的网络操作可能已提交。下次启动会复用数据库中的投递标识并补收。入库、宿主唤醒、业务确认和回复仍是不同阶段。
- 需要一直在线时，可停用自动同步，改用 [手动同步命令](sync.md) 的 `sync URL --watch` 在独立终端运行。二者使用同一套循环，手动进程不受共享服务锁或 disable 控制。避免同时对同一数据库运行两者。手动终端会打印非零同步计数和错误类型。共享服务默认不输出日志。配置损坏或设备密钥不匹配时，检查密钥并重新 enable。

## 本地验证

```powershell
uv run --locked python -m unittest discover -s tests -p test_daemon.py -v
```

测试使用临时数据库、模拟令牌、回环 HTTP 与 WebSocket，覆盖补收、推送、注册触发、重试、断开重连及 Windows 共享服务动态启停。未访问公网中继。

## WSS 握手与回退

订阅在 asyncio 任务上使用官方 websockets.asyncio.client，HTTP 交换在独立工作线程执行。握手或重新订阅未完成时，本地数据库变化仍触发 HTTP 同步。测试刻意挂起握手并把周期补收调到 60 秒，注册新邮箱后在 3 秒内观察到 HTTP 拉取。重连和 HTTP 错误独立退避。

Docker 同代理冷启动实验中，同步 WSS 35/36，异步 WSS 36/36。代理记录一次 TLS 已完成但未收到升级请求的超时，具体库内原因未确认。切换后另一次异步对照 72/72 成功，不能据此保证所有网络和平台都没有握手失败。见 [Docker 实验](docker.md)。
