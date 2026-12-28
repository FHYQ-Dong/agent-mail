# Docker 多设备联调

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

从仓库根目录运行。需要 Linux x86_64 Docker、Compose、uv 和 Python 3.11。测试使用两个独立的设备容器和一个本地 Cloudflare workerd 中继，全部使用临时身份和合成消息。无需 Cloudflare 账号、Node、Codex 登录或模型额度。

## 构建一次

~~~powershell
uv sync --locked
uv run --locked python docker/build.py
~~~

默认拉取 Docker Hub 的 python:3.11-slim。若本地已有该镜像，使用以下命令跳过拉取。

~~~powershell
uv run --locked python docker/build.py --base python:3.11-slim
~~~

构建程序在宿主机上用 uv export --locked 导出同步相关依赖，uvx 启动 pip 下载 Linux wheel 并校验散列，从 npm 下载固定版本的 Linux workerd 并核对 SHA-512。仅把依赖和 Dockerfile 发送给 Docker，安装步骤关闭网络。脚本生成 agent-mail-lab:local，源码由 Compose 只读挂载。依赖或运行时更新后需要重新构建。镜像中的 workerd 仅供本机测试。

若宿主机下载依赖需要代理，可在单独 PowerShell 子进程中运行以下命令。它只改变该进程的代理变量，Docker 守护进程拉取基础镜像仍使用自身配置。

~~~powershell
pwsh -NoProfile -Command '$env:HTTPS_PROXY="http://127.0.0.1:7890"; $env:HTTP_PROXY=$env:HTTPS_PROXY; uv run --locked python docker/build.py'
~~~

## 双设备验收

~~~powershell
uv run --locked python docker/lab.py
uv run --locked python docker/lab.py --dynamic
~~~

- 默认模式为 Alice 和 Bob 分别分配静态凭据。动态模式只在中继预置 Alice 管理员，Alice 通过 membership 注册 Bob，issue 创建加密邀请。Bob 使用 inspect_invite 验证、解密并领取凭据。双方分别调用 directory.pair。测试控制器承担可信公开卡与指纹交换，实际部署应单独核对指纹。
- 各设备仅连接自己的内部网络，中继同时接入两张网络。没有宿主端口映射。测试用 TLS 代理把 HTTPS 和 WSS 转到中继容器回环地址上的 workerd。Worker 入口、路由和 Durable Object SQLite 使用仓库源码。只在测试容器内信任临时证书。
- 第一阶段双方按标签发现对方。第二阶段完全移除 Bob 容器，Alice 用同一个 request_id 投递两次，检查幂等和离线入队。第三阶段全部容器重建，复用各自的卷，取读、回复并核对两端处理确认。要求观察到双方的 WSS ready 与 mail 事件，且无待发包或隔离包。
- 随后强制中断测试 workerd，两台设备保持运行。中继离线期间 Alice 本地入队，恢复后要求双方重新收到 ready、补收并确认第三条消息。故障时出现 ConnectionClosedError、ConnectError 或短暂 TimeoutError 属于可恢复情况。以每阶段 PASS 和最终退出码 0 为准。
- 动态模式还检查领取前 HTTP 与 WSS 返回 403，普通设备管理操作返回 403，撤销后已连接的 Bob 收到 1008，旧凭据重新请求 HTTP 和 WSS 都返回 401。撤销时可能在客户端看到 HTTPStatusError。

## 两租户并发、离线和去重恢复

~~~powershell
uv run --locked python docker/lab.py --multi
~~~

此模式使用 multi.yaml 叠加配置，分别为 red 和 blue 租户创建两台设备。四台设备各自使用独立的内部网络、数据库和临时密钥，共用一个 workerd。所有会话都叫 Shared，使用同一标签。四个阶段之间容器全部重建，只有本次运行的独立卷保留。

1. 每个客户端检查同名目录中恰好包含自己和本租户的授权邮箱 UUID。向仅存在于另一租户的设备投递必须返回 404。重复 POST 目录包，在四条正常 WSS 中只有目标收到一次提示。两个接收设备在另一租户另有相同设备 ID 的对照凭据，对照 WSS 应只收到 ready，在观测窗口内收不到其他租户的新信提示。对照凭据读取队列为空，使用原投递 ID 删除返回 404，原包仍然可收。
2. 两个接收容器完全离线。每租户使用四个并发线程提交 65 个不同请求，每个 request_id 重试一次。再模拟首包 POST 成功后本地未记账，检查实际同步发包批次为 32、32、1、0。
3. 只启动两台接收设备和中继。各自取回首批 32 条，写入首封后退出，故意省略传输层 DELETE。
4. 四台设备和中继重建，运行 watch 自动补收和发送处理确认。每个接收端的同步统计须观察到重放，两个线程并发领取 WakeLeases，分别执行 accepted、取读和确认。逐封检查租户、正文、消息 ID，并按 32 条分页核对 created 事件。两端的待发队列、延迟处理表、隔离表和中继队列都应为空。

基准结果为 130 个不同消息 ID、130 条创建事件、130 个成功领取且接受的唤醒租约、130 份处理确认。该结果验证测试消费者在上述故障点的幂等性。租约由测试消费者接受，未调用实际模型，也未验证宿主已产生外部副作用但尚未记录接受状态时的重试行为。

两套实验并发冷启动时，曾有一条对照 WSS 在握手阶段超时。测试现逐个设备建立观察连接，六条连接均收到 ready 后才开始隔离检查，发送阶段仍跨租户并发。调整后两套并行实验均通过，不代表高并发握手可靠性已经验证。另一次恢复阶段出现 SQLite OperationalError 后重试成功，未能稳定复现。容器中的多租户探针会在同步交换失败时补充 SQLite 错误名、源文件与行号，不打印凭据和消息。

## 并发握手、断线与 SQLite 诊断

~~~powershell
uv run --locked python docker/lab.py --cold --rounds 6 --fanout 6
uv run --locked python docker/lab.py --cold --variant async --rounds 12 --fanout 6
~~~

使用两个容器，分别运行中继、收发两端的合成探针。没有已运行的业务会话。每轮每种客户端同时建立 1 至 8 个订阅，连接、等待 ready 后关闭。只有首次启动的第一批面对冷 Durable Object，后续批次复用同一中继。--rounds 最大 20。每种模式都运行中继容器内的直连 WS 对照。TLS 代理只记录连接、首个请求、事件 GET 和返回 101 的次数，不记录头或正文。

- wss 使用 websockets.sync 默认连接。ordered 使用同一库的实验子类，先发出升级请求再读响应，仅供定位。async 使用 websockets.asyncio 官方客户端。默认 all 依次运行三组 WSS 和直连对照。成功延迟按连接开始到收到 ready 计算，列出 P50、P95 和最大毫秒值，失败另计。
- 探针随后启动真实 watch，注入 SQLite 短时排他锁，要求捕获 SQLITE_BUSY，释放后完成一封加密邮件和处理确认。主动终止测试 workerd 后要求识别 WSS 断开、重新订阅和第二次加密收发。任意原始握手失败都会在完成恢复检查后返回非零。
- 在 Linux Python 3.11.18、OpenSSL 3.5.10、websockets 16.1.1 的一次 6×6 测试中，默认同步 WSS 成功 35/36，代理接受 36 条 TLS，仅 35 条读到 HTTP 请求，35 条全部升级。ordered、async、直连各 36/36。单独 12×6 异步复测成功 72/72，成功延迟 9、20、21 毫秒。该对照将一次超时定位在代理读到首个请求之前，不能单凭差异断定具体库的根因。
- 注入锁后曾复现 PRAGMA data_version 抛出 SQLITE_BUSY，自动重试后恢复。早先多租户实验的一次 OperationalError 没有记录源位置，无法确认是否是同一原因。后续多租户探针在守护线程错误报告处捕获错误名、文件名和行号。
- watch 切换到异步订阅后，--variant async --rounds 12 --fanout 6 复测成功 72/72，延迟 P50、P95、最大值为 7、16、19 毫秒。模拟锁解除后邮件和确认往返约 2.55 秒，重启并重新订阅后下一封约 1.13 秒。两次均看到 WSS 提示。--dynamic 和 --multi 同步复测通过。数字只对应本机测试条件。

## 定时低负载观察

~~~powershell
uv run --locked python docker/lab.py --soak-seconds 120 --interval 30
~~~

要保存长时间观察结果，将控制台输出重定向到仓库外的独立日志文件。例如以下示例运行 8 小时。

~~~powershell
$log = Join-Path $env:TEMP ("agent-mail-soak-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".log")
uv run --locked python docker/lab.py --soak-seconds 28800 --interval 60 2>&1 | Tee-Object -FilePath $log
~~~

保持同一个 watch 和 WSS 连接，每隔指定秒数发一封合成邮件并取读确认，间隔从上一次完成时开始计算。默认 60 秒，最少 10 秒。总观察时长为 10 至 36000 秒，运行中已发起的确认和清理可能略延长总用时。首封、每 10 封及结束时输出进度、最近往返耗时、是否观察到本轮 WSS 提示、累计连接事件和错误类别。HTTP 回退成功会保留错误计数，邮件未确认则返回非零。该模式不注入锁或主动重启。观察期间保持 Docker Desktop 运行。

异步主线上的短时冒烟测试使用 --soak-seconds 30 --interval 10，3 封均完成，观察到 1 条 ready、3 条 mail，没有记录错误。长时示例仅给出运行方法。

## 两台独立设备运行原版 Codex

先按上文构建 agent-mail-lab:local。此模式另建一个派生镜像 agent-mail-codex-lab:local，原同步实验镜像保持不变。

~~~powershell
uv run --locked python docker/build_codex.py
uv run --locked python docker/lab.py --codex
~~~

构建程序使用官方 npm registry 的 @openai/codex@0.180.0-linux-x64 压缩包，校验固定 SHA-512，提取 Linux CLI、code mode host、bwrap 和 rg 到临时构建上下文。可以通过 --archive 指定同版本的本地 tgz。Python 与 MCP 依赖由 uv.lock 导出并校验散列。安装在关闭网络的 Docker build 内完成。Codex CLI、原生启动器入口和 Python 的隔离模式导入路径均限于这个派生镜像。无需宿主机安装 Linux 二进制或更新 CLI。

运行时两台 Linux 设备各有独立内部网络、临时卷、设备密钥、SQLite、Codex 用户目录、App Server 和 127.0.0.1 模拟模型。中继仅在内部网络提供 HTTPS 和 WSS。不挂载宿主机用户目录、登录配置或项目根目录。脚本仅挂载必要的测试代码和 agent_mail 包。两台设备均通过 agent-mail-codex 原生启动器连接未修改的 Codex App Server。模型响应由 scripts/codex_pair.py 的本地场景决定。

1. 两端完成设备配对，建立 WSS 后各自运行第一轮注册，等待对方标签通过加密目录出现。
2. 仅 Alice 发起提问。Bob 收到后自动进入新一轮，读取、回复并确认。Alice 收到回复后也自动进入新一轮，读取并确认。
3. 各自检查输入项与轮次数、消息关联和双确认。每端在发问前设置 WSS 事件基线，之后至少看到两次 mail，要求无待发、隔离或延迟处理记录。事件计数不能单独证明某次唤醒的原因。

本机复测通过，Alice 3 轮、2 条用户输入，Bob 2 轮、1 条用户输入，各有 2 条处理确认和基线后 2 次 WSS 通知。该测试涵盖真实 Linux App Server 与 MCP 工具调用，不涵盖在线模型的自主判断、VS Code 界面或两台物理设备。

## 隔离和清理

每次运行使用随机 Compose 项目名，控制台首行打印该名称。临时私钥、凭据、数据库和证书以明文保存在各自的测试卷，容器日志驱动关闭。不要把真实密钥、账号、消息或生产数据库用于此测试。测试结束自动执行对应项目的 down --volumes，保留本地镜像供下次运行。若进程被强制终止，先确认具体项目名及其资源，再仅清理该项目。

~~~powershell
docker compose -p $project -f docker/compose.yaml ps -a
docker compose -p $project -f docker/compose.yaml down --volumes --remove-orphans
~~~

多租户模式需要同时指定两个配置文件，才能包含另外两台设备的卷和网络。

~~~powershell
docker compose -p $project -f docker/compose.yaml -f docker/multi.yaml ps -a
docker compose -p $project -f docker/compose.yaml -f docker/multi.yaml down --volumes --remove-orphans
~~~

诊断和低负载模式使用 docker/observe.yaml 作为第二个配置文件。Codex 双端测试使用 docker/codex.yaml。

本测试覆盖多个真实 Linux 容器中的设备同步链路。未模拟两台物理设备、线上 Durable Object 休眠、桌面系统密钥保护或在线模型处理。
