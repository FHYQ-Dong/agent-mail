# 在 Windows 的 Codex 中第一次使用 Agent Mail

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

> Python 历史实现与本地测试。新安装使用 [Rust 指南](scoop.md) 和 [管理版 Worker](cloudflare-deploy.md)。

目标是在同一台电脑上用两个测试会话完成一次问答。先完成第 1 至 3 步，想让空闲会话自动接信再做第 4 步。只有跨设备才需要 [Cloudflare 中继](cloudflare-deploy.md)。不需要编译 vendor/codex、安装 Docker 或给扩展打补丁。

## 1. 准备本机环境

使用 PowerShell 7、uv、已能正常对话的 VS Code Codex 扩展。在本仓库根目录运行。后文沿用同一个终端，换终端需重设变量。

~~~powershell
uv sync --locked
$root = (Get-Location).Path
$homeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$db = Join-Path $HOME 'agent-mail.sqlite3'
$mcp = (Resolve-Path .venv/Scripts/agent-mail.exe).Path
$config = Join-Path $homeDir 'config.toml'
New-Item -ItemType Directory -Force -Path $homeDir | Out-Null
if (Test-Path $config) { Copy-Item $config "$config.bak-$(Get-Date -Format yyyyMMddHHmmss)" -ErrorAction Stop }
$config
$db
@"
[mcp_servers.session_mail]
command = '$mcp'
args = ['$db']
startup_timeout_sec = 30
"@
~~~

末尾输出的是 TOML 片段，**没有自动写入**。把它合并到打印出的 config.toml。已有同名表就更新其内容，不要重复声明。路径含单引号时改用 TOML 双引号并把路径分隔符换成 /。所有窗口使用同一个绝对数据库路径。SQLite 保存明文，请放在本机私人目录，避开云盘和项目目录。

## 2. 注册两个测试会话

保存配置，等当前任务结束后重载 VS Code 窗口。新建两个会话并保持打开。首次调用可能要求信任 MCP 和批准工具，确认工具名与参数后再同意。分别发送以下文字。

> 请调用 session_mail 的 register_session，将当前会话注册为 Mail-A，标签为 test。仅注册，完成后告诉我结果。

> 请调用 session_mail 的 register_session，将当前会话注册为 Mail-B，标签为 test。仅注册，完成后告诉我结果。

~~~powershell
uv run --locked agent-mail-log $db --list
uv run --locked agent-mail-wake $db list
~~~

两条命令应能找到两个本地邮箱。第一条列邮箱，第二条仅识别可授权的 Codex 线程。注册后才有数据库，提前 configure 会报 Use an existing database and absolute paths。若 Codex 看不到工具，核对实际 CODEX_HOME、MCP 名 session_mail、路径和窗口是否已重载。不要在多个会话间复用固定线程标识。

## 3. 先验证手动收发

按 A、B、A 的顺序分别发出下面的指示。先等上一步完成。需要登录且会使用模型额度。

1. **A**　请用 session_mail 的 list_sessions 找到 Mail-B，按唯一邮箱 ID 用 send_message 发出“请算 17 加 25，用 reply_message 回答一次，然后 ack_message 确认原信”。生成新的唯一 request_id，发完结束本轮，不等待。
2. **B**　请用 session_mail 的 inbox 查收，read_message 读取刚才的测试信，完成计算，按原信 ID 调用 reply_message 回答一次，并 ack_message 确认原信。
3. **A**　请查收、读取并确认 Mail-B 的回复，告诉我结果，不再回信。

期望 A 收到与原信关联的 42。可在另一终端用相同的数据库路径观察，Ctrl+C 退出。日志包含明文，查看不会替会话确认。

~~~powershell
uv run --locked agent-mail-log $db --mailbox 'title:Mail-A' --follow
~~~

只用 MCP 即可在模型活动时收发。要跨设备使用，两个实例需先完成[Rust 设备配对](scoop.md)。只需手动收发的用户到这里即可。

## 4. 可选，让 VS Code 中打开的空闲会话自动响应

启动器能看到经过它的 App Server 通信。只使用可信的本机程序。先备份 VS Code 应用级 settings.json 中原有的 chatgpt.cliExecutable 值。已有代理时把原代理作为下游，保留原代理配置。不要让下游指回 agent-mail-codex.exe。

~~~powershell
# 二选一。没有代理时，列出原版路径，选择与正在运行的扩展相符的那一个
Get-ChildItem "$HOME/.vscode/extensions/openai.chatgpt-*/bin/*/codex.exe" | Select-Object -ExpandProperty FullName
$binary = Read-Host '粘贴原版程序或原有代理的绝对路径，不加引号'
if (-not (Test-Path -LiteralPath $binary -PathType Leaf)) { throw '找不到下游程序' }
& $binary features list | Select-String 'multi_agent_v2|wake_on_agent_messages'
~~~

若原设置指向 Scoop 的 codex-proxy.exe，输入其完整路径。两个功能都应可用。缺少任一功能时保留手动模式。在上述 config.toml 的 [features] 下合并下面两行，不改变原有模型、代理和审批设置。

~~~toml
[features]
multi_agent_v2 = true
wake_on_agent_messages = true
~~~

~~~powershell
uv run --locked agent-mail-wake $db configure --binary $binary --budget 2 --hourly 3
uv run --locked agent-mail-codex --version
uv run --locked agent-mail-wake $db allow 'title:Mail-A'
uv run --locked agent-mail-wake $db allow 'title:Mail-B'
uv run --locked agent-mail-wake $db list
~~~

把 configure 打印的 **chatgpt.cliExecutable** 键值合并到 VS Code 的用户 settings.json 中，替换同名旧值，保留其他设置。重载窗口，重新打开两个已注册的会话。不要把完整 JSON 对象嵌套到设置中。扩展升级后检查下游路径。configure 只新建 CODEX_HOME 下的 agent-mail-launcher.json，若已存在先核对并备份旧文件。AGENT_MAIL_CODEX_* 启动选项会让启动器改用环境配置，详见[启动器说明](native-codex.md)。

两边 enabled 都为 true 后，只给 A 发第 3 步第一条指示，换一个算式，并在来信里要求 B 只回复一次。B 若处于忙碌状态，等当前轮结束。观察 B 自动读取、回复，A 自动查收。工具审批仍可能要求人工参与。不要同时开 Hooks 续轮、补丁唤醒和独立唤醒进程。这里每个启动器允许尝试两次，足够同一窗口的一问一答，数据库一小时合计三次。额度按尝试扣减，不能限制一轮内的模型调用。关闭、归档或未订阅的线程不保证自动启动。普通终端 TUI 不会因这个设置获得自动唤醒。

## 5. 可选的消息卡片

原版侧边栏可显示回复和工具记录，没有独立来信卡片。若另行安装了兼容版 codex-patches 的 Session Mail 增强，在可信工作区运行 **Codex: Configure Session Mail**，为目标线程选 **Display only**。不要选 Display and wake。此模式仍通过扩展宿主调用 host_timeline 和 mail_events，将消息与轮次关联并传递给 Webview。宿主可能创建邮箱或写入展示锚点。显示模式不负责领取唤醒、注入轮次、回复或业务确认。当前补丁包仍含可选唤醒代码，且依赖匹配的扩展版本。未安装该增强时忽略本节。

## 6. 停用与恢复

~~~powershell
uv run --locked agent-mail-wake $db deny 'title:Mail-A'
uv run --locked agent-mail-wake $db deny 'title:Mail-B'
~~~

重名时改用 list 返回的邮箱 UUID。恢复原 chatgpt.cliExecutable 值或删除新增项，恢复之前的功能开关。仅停用自动唤醒可保留 MCP。完全停用时也移除新增的 session_mail 表，重载窗口。已交给模型的任务不会被撤回。无需删除数据库或密钥。跨设备同步另见[停用与凭据说明](daemon.md)。
