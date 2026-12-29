# Agent Mail 通信验证记录

## 0.3.6 · Windows 登录自启

在 Windows x64（ACP 936）用 MSVC 静态 CRT 构建。临时启动目录中的快捷方式经过保存、重新加载、重复启用和删除，覆盖中文、韩文、印地语、emoji、特殊符号及 Windows 短目录名。目标或参数不匹配时保留原文件。测试未操作真实登录项。

自解压安装测试通过。用临时 Scoop 根目录从 0.3.5 升级，覆盖 Manager 开启、关闭和模拟失败回滚。另用旧格式快捷方式验证可选迁移，Shell 回读指向 Scoop 的 current 目录，模拟失败后原快捷方式逐字节恢复。

## 0.3.5 · 版本与安装包

Windows x64 静态 CRT 构建的 `agent-mail --version` 和 Python 安装包元数据均为 `0.3.5`。核对了本地 Scoop 清单中的版本与 ZIP 的 SHA-256，确认归档内的可执行文件与构建输出一致，DSH 插件报告的客户端版本为 `0.3.5`。

用[自解压安装测试](scoop.md#build)验证了本地单文件 EXE 和独立打包目录生成的 EXE。测试在 .NET Framework 中加载安装程序，驱动中英文窗口的实际按钮，覆盖取消、拒绝无关非空目录、中文和空格路径、未发现客户端后重试及重装保留数据。锁住第二个可执行文件时，第一个文件恢复到旧内容。DSH 同名配置冲突时保留原文件，解决冲突后重试成功。

自动配置在临时用户目录中运行真实 Rust 客户端，核对 Codex 和 DSH 写入的路径。Claude Code 通过命令替身检查注册参数。测试还检查已有安装目录、外部数据路径提示和 PATH 去重，未改写当前用户的 PATH。离屏布局检查通过，未手动操作系统文件夹选择框。远程桌面断开时无法生成有效的最终窗口截图。

Rust 常规测试通过 77 项，默认忽略 1 项，本轮未单独运行该项。Python 测试通过 77 项，Worker 和 DSH 的 Bun 测试通过 34 项。Ruff 和 Rust 格式检查通过。

[配置样例](../examples/README.md)中的 Codex TOML 和 Claude Code JSON 解析通过。DSH 补丁替换为本地测试路径后通过 `dsh web --patch <补丁路径> --dump-config` 检查。另在临时用户目录连续两次执行真实 Claude Code 用户级注册与 DSH Web 配置，确认没有重复注册，DSH 能读回插件和自动绑定。未使用真实模型验证 Claude Code 账号的 Channel 授权。

从本轮 Windows ZIP 解压运行中英文 80×24 伪终端。第 4 页 F 预览未改文件，A、Y 应用后写入隔离 DSH Profile。O、E、X 分别切换在线默认开启、仅指定、全部暂停。第 1 页 W、D、Y 和 W、I、Y 的禁止与跟随默认均通过 CLI 读回。

Codex 0.180.0 使用真实 App Server、交互启动器和普通 CLI 配合模拟模型。验证显式禁止期间不触发，恢复默认后收信、回复和确认，忙碌时延后，重开原线程补收离线邮件。普通 CLI 的 Windows 探针允许隔离 daemon 在独立进程中运行，退出后回收临时包的残留进程。CC 和 DSH 的原生 Channel 测试确认禁止时不领取邮件，恢复默认后收到通知。

首次接入在全新 DSH_HOME 中验证。预览没有创建目录，应用后只预置 desktop、web、tui 的用户补丁。使用 Windows ZIP 中的原始插件和 DSH 0.3.0-rc.5，Electron 首次启动生成应用清单并自动登记 DeepSeek 邮箱，Web 日志确认插件加载。Desktop 更新器报告了独立错误，未阻止邮箱登记。两个发行包都没有内置 tui 模板，使用 Web 清单构造名为 tui 的测试 Profile 后验证了补丁合并，未验证实际终端应用。

运行 `uv run --locked python scripts/probe_scoop_upgrade.py <旧版程序路径>`。隔离测试模拟 Scoop 解压并调用实际安装脚本，验证省略 `-AutoSetup` 不配置宿主、选用时仅凭 PATH 中的 dsh 入口即可预置三个补丁。另行通过本地升级入口加 `-AutoSetup` 验证配置指向 current。原有 Manager 开关、快照、运行中的 MCP 和回滚测试通过。

用 0.3.4-dev.6 复测上述五种安装与升级场景。另在临时用户目录实际执行[便携版步骤](getting-started.md#portable)，验证含空格路径的解压、版本、独立数据目录和 DSH 插件预置。PowerShell 中的 Scoop 命令和项目虚拟环境内的 Python 兼容入口需要分开验证。

用 0.3.5 的两个独立 MCP 进程及临时数据库走通[第一次收发](getting-started.md#test)，覆盖唯一标题查找、同一请求重试、取读、关联回复和双方确认。加入第三个同名邮箱后，按示例检查的调用方检测到多个候选并停止。这里验证的是工具行为，具体模型是否遵循提示取决于宿主和模型。

以下历史记录保留对应的版本与测试结果。

## 0.3.4-dev.7 · 安装、升级与重载

Windows x64 静态 CRT 构建通过 74 项 Rust 常规测试。另行运行的本地 Wrangler 双设备配对探针通过。Python 测试通过 77 项，Worker 和 DSH 的 Bun 测试通过 34 项。

- [三端配置样例](../examples/README.md)中的 Codex TOML 和 Claude Code JSON 已解析，DSH YAML 替换为本地测试路径后通过 `dsh web --patch <补丁路径> --dump-config` 检查。
- 使用 `uv run --locked python scripts/probe_scoop_upgrade.py <dev.6程序> --legacy <dev.1程序>` 在隔离目录验证升级与回滚，覆盖 Manager、邮箱、快照和运行中的 MCP。
- 使用 `uv run --locked python scripts/rust_wake_probe.py --exe native/target/release/agent-mail.exe --codex <codex.exe路径>` 验证真实 Codex App Server 与模拟模型。恢复原线程后，已读或已回复的旧信没有重复唤醒，新信正常触发。运行中修改限额和 ACK 也通过检查。

下方记录保留当时使用的版本、命令和校验值。当前安装步骤见[安装与使用指南](getting-started.md)。

## 0.3.4-dev.5 · 取读与重载

Windows x64 静态 CRT 常规 Rust 测试 72 项通过，另有独立 Wrangler 双设备配对通过。两个数据库连接并发领取同一手动提醒，只有一个获得租约。中英文伪终端在隔离库验证待确认筛选、取消、提醒排队、完成、事件写入和原取读时间保留。

运行 `uv run --locked python scripts/rust_wake_probe.py --exe native/target/release/agent-mail.exe`。真实 Codex App Server 搭配本地模拟模型，重启后恢复原线程，已读未确认和已回复的旧信没有新增唤醒尝试，新信正常触发。

## 0.3.4-dev.4 · Codex 滚动唤醒限额

Windows x64 静态 CRT 常规 Rust 测试 70 项通过，额外的本地 Wrangler 配对测试通过。隔离的中英文伪终端均使用 B、Ctrl+U、3 17、Enter、Y 保存并通过 CLI 读回。

`uv run --locked python scripts/rust_wake_probe.py --exe native/target/release/agent-mail.exe` 使用真实 Codex App Server 和回环模拟模型，验证单会话额度耗尽、宿主空闲、等待秒数以及同进程调高额度后继续处理积压邮件。滚动一小时恢复由测试库调整时间戳验证。

## 0.3.4-dev.3 · Windows 本机开发包

2026-12-28 在 Windows x64 使用静态 CRT 发布构建，常规 Rust 测试 65 项通过，另用本地 Wrangler 单独运行双设备配对测试通过。安装版中英文 TUI 在 100 × 28 伪终端及空白数据目录下显示未配对、管理器停止、自启关闭。

用 `uv run --locked python scripts/probe_scoop_upgrade.py <dev.2-exe> --legacy <dev.1-exe>` 验证隔离目录下 dev.1 升级、dev.2 管理器停止和运行中升级、注入故障后回滚。四项均检查了原 MCP 响应、测试邮箱、SQLite 快照和管理器状态。Windows 登录项已核对路径和参数，未执行注销登录测试。

## 0.3.4-dev.2 · 邮箱注销和按需启动

2026-12-27 在 Windows x64 验证 MSVC 构建和本地 ZIP。Rust 常规测试串行通过 56 项。另用本机 Wrangler 单独运行双设备测试。Python 75 项通过，Ruff 和 Rust 格式检查通过。测试均使用隔离数据，宿主探针使用回环模拟模型。

- **注销和恢复**。在 conhost 中核对 Delete 后取消、确认注销、X 查看、U 恢复，恢复后邮箱 UUID 相同。测试覆盖历史保留、禁止自动重新登记、撤销唤醒和单独共享、拒绝旧地址投递，以及对端同步后的目录更新。没有更改日常邮箱。
- **普通 Codex**。用[普通终端探针](rust-wake.md)的 `--plain` 直接启动原版 Codex CLI 0.180.0。三次启动覆盖未授权、空闲、忙碌等待和退出后补收。5 轮中只有 2 条用户输入，其余 3 轮均有宿主接受、取读、关联回复和业务确认记录。使用零卸载延迟，检查每次终端退出后接收锁已释放。另用多个 MCP 进程验证接管，最后一个开启接收的进程退出后只用工具的 MCP 不占接收锁。VS Code 启动器的 stdio 探针通过。
- **Claude Code**。用[用户配置探针](native-channel.md)将 mail 持久注册到临时用户目录，连续两次正常运行 `claude -p`。两次都有 MCP 工具，邮箱绑定分别指向对应的原生会话。未验证交互式 Channel 自动唤醒。
- **DeepSeek Harness**。在 0.3.0-rc.5 的临时 headless 配置文件保存单会话插件绑定，恢复时没有传插件参数。第 2 轮忙碌期间等待，第 3 轮取信、回复和确认。原环境变量方式也通过。未验证 web 配置、任意新会话自动绑定或在线模型。

## 0.3.4-dev.1 · Codex CLI 唤醒和会话登记

2026-12-27 在 Windows x64 使用 MSVC 发布构建、原版 Codex CLI 0.180.0、conhost 和回环模拟模型完成[终端验收](rust-wake.md)。分别使用已配置的 MCP 和临时加载的 MCP。临时配置测试仅对指定测试工具的审批提示模拟按键。

每组启动三次。新建会话后先验证未授权不触发，再授权并完成空闲唤醒。按 UUID 恢复后在用户轮次进行中投递，确认等待当前轮结束。退出后投递，使用 resume --last 恢复并处理积压。每组 5 轮任务含 2 条用户输入，3 次原生 Agent 消息均有宿主接受记录、取读、关联回复和业务确认。三次退出后测试进程组均清空。未用在线模型，也未在两台物理设备上重新验证。

登记测试覆盖 SQLite 独有记录、JSONL 旧名称、同名 UUID、子代理、归档及损坏索引回退。另在 Windows 使用独立临时邮箱和本机只读 Codex 索引核对真实 TUI 的候选列表，未进行登记或授权。VS Code 原有 stdio 启动器的隔离探针通过。

## 0.3.3 · 同租户发现和双端确认

Windows MSVC 正式构建通过常规 Rust 测试和单独运行的双设备测试。另通过 Python 75 项和 Bun 22 项。TUI 回归覆盖 54×14 中英文布局、同名设备、共享范围、确认及重复按键。以下探针使用回环地址、临时 Worker、临时租户与独立的本地密钥，不需要正式站点凭据。$wr 为 Wrangler 的 bin/wrangler.js 绝对路径。

~~~powershell
uv run --locked python -m worker.device_name_probe --wrangler $wr
uv run --locked python -m worker.pairing_probe --wrangler $wr --release
~~~

验证设备凭据隔离、请求幂等、撤销、双端校验码、错误校验码拒绝、已运行的同步器、隔离目录恢复、选择性共享以及消息和回复的关联。第二项探针单独运行 Cargo 默认跳过的 isolated_peer_roundtrip，不涉及真实模型唤醒。

## 0.3.2 · 设备名称与多客户端登记

Windows MSVC 发布构建通过 37 项 Rust 测试，Python 75 项，Bun 22 项。使用临时数据目录在真实终端登记 Claude Code、DeepSeek Harness 和自定义 MCP 会话，再用三个固定绑定的 MCP 进程分别调用 register_session，返回的邮箱 UUID 与登记结果一致。未调用外部模型。Codex 搜索、多字节 ID、窄终端翻页、取消改名及中英文提示由 Rust 测试覆盖。

在临时 Wrangler 中验证了旧设备凭据复用、设备与网页双向更名、重复名称、清空、暂停和恢复、租户隔离及撤销。网页使用模拟接口验证桌面与窄屏布局。运行以下命令时，$wr 指向本机 Wrangler 的 bin/wrangler.js。探针只使用本地测试租户。

~~~powershell
uv run --locked python -m worker.device_name_probe --wrangler $wr
uv run --locked python -m worker.username_probe --wrangler $wr --exe native/target/release/agent-mail.exe
~~~

## 0.3.1 · 本地验证

Windows MSVC 发布模式通过 29 项 Rust 测试，Python 75 项，Bun 20 项。临时 Wrangler 和隔离 Edge 验证用户名注册、重名拒绝、跨页登录、关闭浏览器再打开、主动退出和移动宽度。配对页面仍需核对校验码并确认。中文用户名通过手动配对、浏览器配对、Rust 与 Python 加密收发及设备撤销测试。

验证账户接口和会话时仅使用临时站点与虚构数据。将环境变量 WRANGLER_JS 设为本机的 wrangler/bin/wrangler.js 路径，从项目根目录运行下列命令。

~~~powershell
uv run --locked python -m worker.username_probe --wrangler $env:WRANGLER_JS --exe native/target/release/agent-mail.exe
uv run --locked python -m worker.session_probe --wrangler $env:WRANGLER_JS
~~~

## Rust 0.3.0 · 2026-12-26

Windows MSVC 和 Linux x86_64 各通过 18 项 Rust release 测试。Python 回归 75 项，Bun 页面、队列和 DSH 共 19 项。同一 stdio MCP 中两个同名会话通过独立 thread ID 和邮箱 ID 离线通信。另见[调用链与断网复测](wake-cross.md)和[同步请求数](sync-optimization.md)。

本地临时 Wrangler + Edge 完成自选密码注册、错误密码拒绝、刷新后登录、校验设备 ID 并批准 Rust CLI 登记。验证 8 次失败后的下一次登录返回 429。生产站点保持关闭自注册。

实际公网 Worker 连接同一台物理主机中的 Linux Docker 设备与 Windows 设备，客户端各有独立数据库和密钥。两次测试使用真实 Codex App Server 和回环模拟模型，均得到一条用户消息和两轮任务。Linux 发信，接收端读信、关联回复、确认。两端撤销及测试租户清理通过。单次观测值包括探针开销，不作为性能保证。

| 版本 | WSS 提示 | 普通消息落库 | 回信和确认 | 离线补收 | Codex 消息落库 | 授权到收齐回复和确认 |
|---|---:|---:|---:|---:|---:|---:|
| 0.2.1 | 797 ms | 1407 ms | 4047 ms | 843 ms | 2031 ms | 2454 ms |
| 0.3.0 | 1016 ms | 1219 ms | 2828 ms | 641 ms | 1422 ms | 1516 ms |

## Rust 0.2.1 公网验收 · 2026-12-26

同一台 Windows 主机上建立两套独立身份、密钥和数据库，通过已上线的 Cloudflare Worker 交换消息。Windows 使用 MSVC x64 客户端和本机 HTTP 代理，Linux 使用 Docker 中的 x86_64 发行包。测试时本地递归 DNS 仍缓存空记录，仅给临时容器指定了公共解析器返回的该域名 IPv4 地址，TLS 仍按原域名校验。没有修改系统 DNS、hosts 或 Cloudflare 安全策略。

| 单次观测（毫秒） | 收件端 WSS 提示 | 收件端可查询 | 发件端收到关联回复及确认 | 离线端重启补收 |
|---|---:|---:|---:|---:|
| Linux 容器 → Windows | 1421 | 2031 | 4671 | 860 |
| Windows A → Windows B | 1000 | 1609 | 3859 | 860 |

前三项从发送方调用 MCP 开始计时，最后一项从收件端重启开始。进程调度、网络、200 ms 检查间隔和测试程序开销均计入。这些数据不是时延保证。双方均收到 ready 及 mail 帧。重复 request_id 被去重。B 退出后检查中继中只有一份对应信封，Base64 解码后未发现随机正文标记。B 重启后正文一致，队列清空不会产生业务确认。只读历史不标记取读，read_message 后才允许 ack_message，第二次重启未见重复记录。

Windows 双端另测实际 Codex App Server 和本地回环模拟模型。新会话的目录路由自动建立。发信后 1437 ms 到达，特意等待 1.2 秒验证未授权时没有额外轮次。授权后 2032 ms 内发件端收到回复和确认，全程 4719 ms。thread/read 中只有一条 userMessage 和两轮任务，模型调用 read_message、reply_message、ack_message。没有调用在线模型，未覆盖两台独立物理电脑或跨网络长期运行。

两轮均验证一次性码重用拒绝、撤销后活动订阅断开、旧令牌返回 401、另一端仍能认证。测试未开放自注册。最终复查专用租户为 0 台设备和 0 个待兑换码。租户自身保留以便复测，Worker 仍保留协议规定的去重记录。早期一次运行因网络异常遗留一台临时设备，已用该租户权限撤销，后续增加了查询、撤销重试及清理后复查。

Windows 与 Linux 各通过 17 项 Rust release 测试。最终发行包 SHA256 如下。

| 文件 | SHA256 |
|---|---|
| agent-mail-0.2.1-windows-x64.zip | `7a9ead4b0b3cb493e4d0dfc1d5f6ccbb98407dd339930c987839eb85ea07fb70` |
| agent-mail-0.2.1-linux-x86_64.tar.gz | `12eb935da3079ee518e0af03807af9604a220cf7cd18140892a1944ad4db369c` |

## 如何重复公网验收

仅在自己的站点使用。脚本会发送合成消息并产生实际 Worker 用量。要求 Windows PowerShell 7、已构建的 MSVC 程序、uv 锁定依赖和独立验收租户。0.3.1 采用全新的用户名 ID，首次运行需要额外加 `-CreateProbeTenant`，从本机 DPAPI 站点密钥代建一个持久化测试租户。租户管理凭据按当前 Windows 用户加密存放到 `%LOCALAPPDATA%\AgentMail\operations\<域名>.probe-user.xml`。保留该文件用于后续复测，不用日常租户。默认没有该文件会中止。首次创建后不再读取站点密钥。

~~~powershell
$site = 'mail.example.com' # 替换成自己的域名
./scripts/public-probe.ps1 -Domain $site -Codex (Get-Command codex.exe).Source
./scripts/public-probe.ps1 -Domain $site -LinuxArchive dist/linux/agent-mail-0.2.1-linux-x86_64.tar.gz
~~~

两个命令顺序运行。第一种模式需要兼容 stdio App Server 的原生 Codex 程序或代理的绝对路径。省略 -Codex 则仅做两个 Windows 客户端通信测试。同时传入 -LinuxArchive 与 -Codex 可从 Linux 发送端唤醒 Windows 上的实际 Codex App Server。Linux 模式要求本机 Docker 已有 python:3.11-slim 镜像。容器以非特权用户运行，不挂载主机密钥目录。只有在核对公共 DNS 后需要临时指定地址时，才额外传 -LinuxAddress。任何模式开始前都要求专用租户为空。若异常断电或清理失败，先核对管理面板中的验收租户，手动撤销遗留测试设备和待兑换码，再重跑。

## Rust 0.2.0 发布验收

Windows x64 MSVC 构建使用 VS 18 Professional、工具集 14.52.37025 和 Windows SDK 10.0.26100.0。14 项 release 测试、解压运行、身份复用、启动器转发、Codex 代理与模拟模型唤醒均通过。隔离 Scoop 从同版本 GNU 包切换到 MSVC 包后设备身份不变。校验了 Scoop 清单、ZIP 和其中的 EXE 后，用同一 EXE 重跑本地 Wrangler 的 worker.portal_probe，通过双设备联调。

Cloudflare CLI 1.3.0 通过临时构建目录发布了带自定义域名的 Worker。线上已核对 DNS、HTTP 转 HTTPS、首页、关闭注册、管理员认证、匿名拒绝和 MSVC 客户端无效兑换码拒绝。测试时本地递归 DNS 缓存空结果。独立 Edge 分别通过本机现有代理和指定权威 DNS 返回的 Cloudflare 地址访问，均使用 TLS 1.3，页面显示自注册已关闭，管理员面板可展开。没有创建生产租户，公网有效码入网、双设备收发和 WSS 仍待验证。

Windows x64 GNU 和 Debian 12 x86_64 各通过 14 项 Rust release 测试，Python unittest 75 项，Bun 12 项。隔离 Scoop 从 0.1.1 卸载保留数据后安装 0.2.0，设备身份一致。Linux 解包后验证身份复用、密钥权限及启动器转发。

worker.portal_probe 在本机 Wrangler 验证 Rust 与 Python 加密往返、Rust 双端收件、发布及核对公钥、配对前隔离和授权后重试、标签目录、暂停恢复、撤销及持久化。scripts/rust_wake_probe.py 使用 Codex 代理与本地模拟模型验证独立轮次、白名单和预算。真实模型协作尚未验证。以下为历史记录。

## 一次运行多组验收

从项目根目录用 PowerShell 7 运行。先 uv sync --locked 准备项目环境。验收脚本使用离线模式，不安装全局程序、不启动公网部署。Core 为默认组。使用 -Report 时应选一个尚不存在的文件名。项目中的截图和示例结果只针对实测环境。

~~~powershell
./scripts/verify.ps1
./scripts/verify.ps1 -Suite Core,Relay,Clients -Workerd $exe
./scripts/verify.ps1 -Suite Docker
./scripts/verify.ps1 -Suite All -Workerd $exe -Wrangler $wr -Report ./verification.json
~~~

| 组 | 内容 | 额外条件 |
|---|---|---|
| Core | 锁文件、Ruff、Python、Bun 和 wheel 构建 | 本机 Bun 与已缓存的 uv 构建依赖 |
| Relay | HTTP、WSS、离线投递、动态成员、设备发现及邀请 | Windows DPAPI、workerd 绝对路径 |
| Docker | 两设备静态与动态入网、多租户、双原版 Codex | 运行中的 Linux Docker 和 [两个已构建镜像](docker.md) |
| Clients | Codex 双端、启动器、Claude 非交互 CLI、DSH | 原版命令与 workerd，回环模型 |
| VSCode | 独立 VS Code 真实窗口，原生侧边栏加密收发 | Windows、缓存 VSIX、workerd、已缓存的 Playwright |
| Wrangler | 按 wrangler.toml 启动两次本地开发服务 | fnm、已安装 Node 和 [wrangler.js](../worker/README.md)，默认 Node 24.18.1 |
| All | 顺序运行上述六组 | 需准备全部依赖 |

脚本逐项记录退出码并保留失败项，出现失败最终返回非零。各组之间不共享设备密钥、模型响应或本地中继。端口随机分配，桌面组会打开临时 VS Code 窗口。冷启动压力测试与长时观察独立运行，避免常规验收等待数小时。测试夹具使用合成数据和本机模型，不证明线上模型表现。


2026-12-25，北京时间。主仓库为 agent-mail，VS Code 隔离预览位于相邻的 codex-patches 仓库。系统 CLI 版本 0.180.0，扩展内置版本 0.180.0-alpha.5.1。所有模型响应均来自本地模拟服务。测试使用独立目录和测试线程。

## 已验证

| 场景 | 观察与断言 |
|---|---|
| SQLite 收发 | 同名会话按 UUID 路由。按 request_id 去重。只读查询不写 fetched_at。按 ID 读取第 25 条消息时，其余 24 条保持未获取。 |
| 租约与恢复 | 并发领取只有一个持有者。超时后重试，过期持有者不能覆盖新租约。确认后停止后续领取。忙碌或未加载状态不领取。 |
| 共享 MCP | 两个 stdio 客户端复用进程。验证服务终止后的重建、同名目标、投递记录和处理确认。 |
| 控制套接字 | 系统 CLI 和 VS Code 扩展内置程序分别通过单次唤醒、重复请求抑制、一个接收进程监听两个同名在线线程、离线邮箱隔离。 |
| 真实 VS Code 侧边栏转编辑器 | 收件卡片在延迟 30 秒的 ACK 前出现。测试代码驱动回复与确认，侧边栏和新打开的同一会话编辑器各显示两张卡片。正文顺序为 READY、来信、ACK、发件。最终 1 条用户消息、2 轮、1 次携带来信的模型请求。 |
| 真实 New Agent 静默收件 | 模型正常结束但输出为空。ACK 为 0，关闭重开后仍有一张来信、1 条用户消息和 2 轮。 |

早期界面夹具使用历史编号，真实编辑器的实时回复编号可能不同。当前展示挂在最近一个有可见用户输入或模型回复的轮次后面，按独立来信 UUID 去重。自动输入由宿主发放一次性许可，以免打开另一个 Webview 造成额外输入。DOM 验收检查布局、文本、顺序与方向，不包含人工审美判断。

## 长时间测试

- 03:23 至 07:43，系统 CLI 与扩展内置 Codex 各运行独立 App Server，每五分钟一轮。53 轮、106 次原生唤醒、106 次领取，无额外用户消息。交替测试接收器早于和晚于发送启动。进程退出码 0。
- 03:11 至 07:45，MCP 每 90 秒一轮，累计 182 轮、364 条唯一消息全部确认，182 个回复均关联正确。完整性检查通过。启动时的旧脚本仅等 endpoint.json 消失，清理时 owner 尚未释放，Windows 返回错误 32，进程退出码 1。重新校验数据库和锁后已清理该临时目录。当前脚本还等待 owner 释放，PASS 在临时目录清理后打印。

- 07:35 至 07:57，修复版 MCP 每轮间隔 12 秒，完成 105 轮和 10 次完整退出恢复。210 条消息全部确认，完整性和自动清理通过，退出码 0。

- 07:57 至 07:59，修复版紧密重连测试完成 90 轮和 9 次完整退出恢复。180 条消息全部确认，完整性和自动清理通过，退出码 0。

## 复现

在主项目运行以下命令。默认长期实验可以先缩短到几轮。

```powershell
uv run --locked python -m unittest discover -s tests
uv run --locked python tests/test_auto_mail.py
uv run --locked python scripts/receiver_probe.py
uv run --locked python scripts/shared_wake_probe.py --rounds 3 --interval 2
uv run --locked python scripts/soak_mail.py --seconds 45 --interval 1
```

在 codex-patches 运行以下命令。预览仅适配已验证的扩展资源版本 26.51218.51550。自动测试会自行打开和关闭一个隔离 VS Code 实例，工作区为脚本新建的空目录，测试实例跳过工作区信任提示。保持该窗口无人编辑。

```powershell
$env:CODEX_TEST_MAILBOX = (Resolve-Path ..\agent-mail\auto_mail.py).Path
$env:CODEX_TEST_EXTENSION = (Resolve-Path "$HOME/.vscode/extensions/openai.chatgpt-26.51218.51550-win32-x64").Path
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe preview_mail.py --smoke --mailbox $env:CODEX_TEST_MAILBOX --silent-mail
.\.venv\Scripts\python.exe preview_mail.py --smoke --mailbox $env:CODEX_TEST_MAILBOX --roundtrip --sidebar
```

## 2026-12-25 可选 Session Mail 补丁

自动化套件 34 项通过，包含主项目 13 项存储和唤醒测试、3 项共享服务测试及补丁仓库 18 项测试。其中模拟主机覆盖仅显示、目标忙碌、未加载、不可信工作区、消息 ID 格式错误和关闭同步。补丁安装与逐字节恢复使用扩展文件副本。

真实窗口测试单独计数。在上文 PowerShell 环境中执行以下命令，首条从编辑器开始，第二条从侧边栏开始。

```powershell
.\.venv\Scripts\python.exe preview_mail.py --smoke --managed-test --mailbox $env:CODEX_TEST_MAILBOX
.\.venv\Scripts\python.exe preview_mail.py --smoke --managed-test --mailbox $env:CODEX_TEST_MAILBOX --sidebar
```

编辑器与原生侧边栏两个入口分别通过，退出码均为 0。脚本代选接收会话和 Display and wake，另一临时会话通过 MCP 重试相同请求。正式补丁负责轮询、投递及渲染。回复前已显示一张卡片，正文中的 HTML 标签按文字显示。关闭再打开编辑器，或从侧边栏切换到编辑器，卡片仍在首轮和回复之间。最终只有一条用户消息、两轮任务。临时 SQLite 中只有一条消息、一次已接受的唤醒和接收方的显示位置。模拟模型只返回固定 ACK，数据库中的 fetched_at 和 acked_at 均为空。

## 验证边界

日常已安装扩展未改动。VS Code 的临时记录仅在同一次预览中恢复。没有验证日常插件私有 stdio 可供外部进程连接。两个独立进程的实验使用本机套接字或探针持有的连接，模型未自主决定工具调用。没有将服务部署到 Cloudflare，也没有验证同账号跨设备投递。RPC 超时和租约到期后的语义为至少一次，处理方仍需去重。
## 2026-12-25 通用身份与 uv 迁移回归

本次从仓库根目录使用 Python 3.11、uv.lock 和安装后的 agent_mail 包。以下结果与前面的 VS Code 临时窗口实验分别计数。本次未重新运行补丁仓库测试。

| 检查 | 实测结果 |
|---|---|
| uv lock --check、Ruff、uv build --wheel | 通过 |
| uv run --locked python -m unittest discover -s tests -q | 17 项通过。新用例为两个独立 stdio 客户端绑定同名非 UUID 会话，复用一个进程，忽略伪造绑定，完成关联往返 |
| uv run --locked python scripts/soak_mail.py --seconds 6 --interval 1 | 5 轮、10 条确认，完整性与清理通过 |
| uv run --locked python scripts/board_probe.py --auto --split | 两个 App Server 跨根通信、关联回复、去重、确认、接管与自动退出通过。接管后 PID 改变 |
| uv run --locked python scripts/receiver_probe.py | 只读、同名离线邮箱隔离、单次投递、去重与双会话监听通过 |
| uv run --locked python scripts/shared_wake_probe.py --rounds 1 --interval 1 | 一次关联往返，两次唤醒，无额外 userMessage |
| 仓库外启动 | 旧 auto_mail.py 绝对路径列出 10 个 MCP 工具，两个新入口均可显示帮助 |

探针使用临时环境。通用身份测试中的 alpha 和 beta 是模拟宿主。未进行 Claude Code、DeepSeek、在线模型、跨设备、Cloudflare 或加密真机验收。

## 本地事件订阅与 stdio 角色回归

主项目 23 项通过。新增用例覆盖旧库快照、回滚、分页与重放、异邮箱游标拒绝、同一消息重复取读和确认、其他进程写入、等待超时、真实共享 MCP 长等待与重连，以及 stdio 角色的工具枚举和直接调用限制。Ruff 与 wheel 构建通过。跨根探针在两个 Codex App Server 中完成请求、关联回复、去重和确认。原生唤醒探针完成两次往返，四次唤醒，无额外用户消息。

补丁仓库 18 项通过。模拟宿主验证无变化时不读取完整轮次和时间线，新消息按 seq 拉取，确认事件更新已有卡片。使用 preview_mail.py --smoke --managed-test --mailbox 指向本项目 auto_mail.py 并加 --sidebar，在临时扩展副本中验证来信先于模型 ACK 显示，切换编辑器后仍为一张卡片，最终一条用户输入、两个轮次、一次唤醒。运行时使用本机模拟模型。该窗口验收发生在 stdio 角色限制加入前，加入后另外通过默认兼容连接的自动化测试和跨进程探针。

[订阅说明](events.md) 记录游标恢复、保留成本与限制。事件记录不含正文，仍属于本地明文元数据。当前工具数量按角色区分，历史记录中的 10 个工具为加入 mail_events 之前的结果。

## Channel 适配器验收

- Python 25 项测试通过，包括离线来信、Claude 初始化顺序、消息不泄露正文、关联回复、DSH 分派确认校验。Windows 临时测试数据库要等 owner 文件锁释放后清理，端点文件消失可能早于锁释放。
- Claude Code 2.1.358 通过 scripts/claude_probe.py。临时 CLI 加载 9 个模型工具，宿主控制工具不可见，自动绑定真实 CLI 会话 ID。
- DSH 0.3.0-rc.5 在隔离 DSH_HOME 通过官方 --patch 加载本地插件，输出插件加载标志并监听本机地址。测试后关闭服务。未绑定真实对话或触发模型。
- scripts/channel_probe.py 通过。Claude 协议对端发问，DSH 插件收到通知、取读并回复，Claude 端取读回复。检查原 ID 关联、两次处理确认、数据库中两次分派及无重复领取。两端模型和宿主回调由脚本模拟，不能据此认定真实的跨 Harness 自动唤醒可用。

## 并行验收与加密中继

- 主项目 34 个 Python 测试通过。bun test worker/relay.test.mjs ./tests/test_dsh.test.mjs 共 9 项、307 次断言通过。Ruff、uv 锁检查和 Python wheel 构建通过。
- [真实 Codex 与 Claude](claude-live.md) 在本地模拟模型下完成双向确认。增加 --workerd 后使用独立数据库与密钥，确认四次加密投递成功。交互式入站唤醒仍未通过准入验收。
- [真实 DSH](dsh-live.md) 在第 2 轮运行时分派离线来信，第 3 轮取读、回复和确认，Claude Channel 对端由测试脚本驱动。两个方向都只有一次分派。
- [加密设备测试](sync.md) 的 Bun 和 workerd 两版都通过。覆盖不同租户、离线积压、中继重启、丢失 POST 响应、提交后未 DELETE 的重放、无效密文隔离、关联回复与独立业务确认。两套 Windows DPAPI 密钥和配对卡通过命令行创建、导出、核对、发现与撤销测试。
- 这些验证均在同一台 Windows 机器上完成，未连接真实云端模型，也未在公网部署。没有验证两台物理设备、生产级密钥轮换或大规模持续运行。

## 设备目录、推送与自动同步验收

- Python unittest 45 项通过，Bun 9 项、307 次断言通过，Ruff 和 uv lock --check 通过。Windows 临时数据库实测 init、export-device、pair-device --all、devices 和 revoke-device，DPAPI 密钥可跨进程加载。
- python -m scripts.device_live 在 Bun 和本机 workerd 各通过一次以上。两个独立数据库和临时设备身份在注册会话后互相发现，接收方停止同步期间发信，重新连接后补收并回传关联回复和处理确认。该探针直接运行 watch，自动服务启停另由 test_daemon 覆盖。
- python -m worker.push_probe --workerd $exe 验证 WebSocket 认证、租户与设备隔离、去重、离线补收和重连。worker.e2e 已复测单邮箱配对兼容性。
- scripts/claude_live.py --workerd $exe 使用真实 Codex App Server 和 Claude CLI，模拟模型收到 4 个请求，正文取读成功，4 个加密包送达，两端确认成功。非交互模式 channel=False。用户交互运行在欢迎页遇到 403，模型请求为零，未验证交互 Channel。
- 尚未验证公网 Cloudflare 部署、线上 Durable Object 休眠恢复、两台物理设备或真实模型自主对话。

## 本地 Worker 与免补丁 Codex 往返

从仓库根目录运行，Windows 上需要 uv、原版 Codex、workerd 和一个空闲回环端口。将 $exe 设为 workerd 的绝对路径。省略 --workerd 可以改用 Bun。

~~~powershell
uv sync --locked
uv run --locked python -m scripts.relay_codex --workerd $exe
$binary = Get-ChildItem -Path "$HOME/.vscode/extensions/openai.chatgpt-*/bin/*/codex.exe" | Select-Object -First 1 -ExpandProperty FullName
uv run --locked python -m scripts.relay_codex --workerd $exe --codex $binary
~~~

原版 CLI 与扩展内置二进制均退出 0。接收端只通过临时配置的共享 MCP 服务自动同步。远端设备先发现目标邮箱，再通过本地 workerd 投递加密信封。目标正在空闲，启动器注入 agent_message，模拟模型按通知中的消息 ID 调用真实 MCP 取读。模型只有在工具结果出现随机正文后才会回复并确认。脚本核验两轮、一个用户输入、正文未进入唤醒提示、关联回复、双向确认和最后一个 MCP 客户端离开后的服务退出。

探针仅在临时目录对 read_message、reply_message、ack_message 三个工具预先许可。缺少此设置时首次实测收到唤醒但未完成取读。不能据此推断真实模型会选择相同操作，或日常环境无需用户审批。这里测试的是二进制及协议，桌面窗口呈现需另行验证。

## 多租户 Docker 实验

[复现说明](docker.md) 覆盖静态、动态和多租户三种模式。第二轮多租户实验使用四设备、六条 WSS 连接与两租户，分别离线投递 65 封并重建容器。两次运行均核对了 130 条唯一消息、130 个创建事件、130 次唤醒租约接受和 130 条确认。测试消费者处理租约，没有启动真实模型。曾观察到并发冷启动 WSS 握手超时，调整为逐个建立观察连接后通过，仍需单独验证并发握手能力。

## 原版双端 Codex、Claude 与 DSH 的跨库测试

以下指令从项目根目录执行，$exe 指向本机 workerd。所有模型使用回环模拟响应，不消耗真实在线模型额度。探针各自在临时环境中运行，禁止在日常配置直接复用测试审批选项。

~~~powershell
uv run --locked python -m scripts.codex_pair --workerd $exe
uv run --locked python scripts/dsh_claude_live.py --workerd $exe
uv run --locked python scripts/dsh_claude_live.py --workerd $exe --watch
~~~

- Windows 两个原版 Codex App Server 使用独立 CODEX_HOME、数据库、密钥与模型端点。两端以同名注册，Alice 从真实 list_sessions 工具结果中的标签选择 Bob，发送带随机标记的算式。Bob 从模型收到的 agent_message 提取邮件 ID，取读后计算并回复；Alice 在自动唤醒后读取、核对并确认。每端一个自动轮次。Alice 三轮两条用户输入，Bob 两轮一条用户输入，双方历史都含两份确认。脚本不预置目标邮箱 ID 或收到的邮件 ID。
- [Claude 及 DeepSeek](dsh-claude.md) 使用真实客户端与插件，逐包和自动同步模式均通过。Claude 非交互进程查询目录、发信、主动查 inbox 并确认回信。DSH 第 2 轮期间接收通知，在第 3 轮取读、计算、回复和确认。未覆盖 Claude 交互式 Channel。
- [原版 VS Code](native-codex.md) 已在真实侧边栏完成加密来信、自动唤醒、三个真实 MCP 工具调用和双向确认。展开显示 Used Session Mail integration，页面未出现独立邮件卡片。
- [Wrangler](../worker/README.md) 4.177.0 在 Node 24.18.1 上通过本地成员登记、激活、重启持久化、租户隔离、推送和撤销测试。没有公网部署。

## 2026-12-26 完整验收

北京时间 00:14，统一脚本 All 共 21 项，逐项退出码均为 0，详见[本次验收报告](evidence/acceptance-20261226.json)。其中 Python 75 个测试，Bun 10 个测试、314 次断言。包含 wheel 构建、Worker、Docker 静态和动态配对、多租户、双端 Linux Codex、Windows 真实客户端、VS Code 侧边栏及 Wrangler 本地模式。

两台 Linux 容器使用独立网络与存储，分别运行原版 Codex 0.180.0。发问后各收到 2 次真实 WSS mail。Alice 3 轮含 2 条用户输入，Bob 2 轮含 1 条用户输入。双方核对了随机算式、回复关联和两条确认。试验采用本机模拟模型，助手的操作由夹具决定。真实 VS Code 另用 Windows 版缓存 VSIX 在隔离窗口验证。

本报告范围不含单独启动的长时间稳定性观察，不覆盖在线模型自主决策、实际物理设备、Claude 交互式 Channel 和线上 Cloudflare 部署。

## 2026-12-26 配对和长时间稳定性

北京时间 08:59 的[最终回归](evidence/acceptance-final-20261226.json)共 21 项，逐项退出码均为 0。Python 75 个测试，Bun 11 个测试共 336 次断言。VS Code 侧边栏观察到一条用户输入、一次初始回复和一次自动回复，未显示独立的 Agent Message 卡片。

北京时间 01:20 的[完整回归](evidence/acceptance-pairing-20261226.json)共 21 项全部成功。Bun 11 个测试共 336 次断言。独立运行的 Bun 和 workerd 均通过 历史 offer 和 accept 双端命令行测试。输入码和人工比对由测试夹具代替，实际运行了设备登记、加密邀请、DPAPI 配置和双向目录交换。

| 观察时间（北京时间） | 每轮结束后等待 | 确认数 | WSS ready / mail | 耗时样本数 | 中位数 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| [12-25 23:43 至 12-26 07:43](evidence/soak-8h.json) | 60 秒 | 476 | 1 / 476 | 49 | 619 ms | 653 ms |
| [12-26 07:43 至 08:53](evidence/soak-70m.json) | 10 秒 | 396 | 1 / 396 | 41 | 628 ms | 646 ms |

两轮分别在独立 Docker 项目运行。长测中收发两个设备身份使用同一探针容器内的独立数据库，中继单独运行。每轮检查解密后的正文，接收端确认后等待发送端看到回执。统计包含整个过程及轮询等待时间，不代表公网延迟或模型响应速度。记录第一条、每十条和末条，按序号去重，P95 使用最近秩法。两次退出码都是 0，观察器错误计数均为空，均已核查项目容器、网络和卷无残留。跨容器隔离和强制断线另由上述完整回归覆盖。
