# Rust 版 Codex 自动唤醒

Windows、Linux 和 macOS 使用同一份 Rust 代码。Windows 已用原版 Codex CLI 0.180.0 和现有 codex-proxy.exe 分别做本地模拟模型验收。安装包内的 agent-mail 与 agent-mail-codex 两个入口都要保留。普通 CLI 交互终端不自动获得唤醒功能，以下流程用于连接 stdio App Server 的 VS Code。

macOS 使用默认的 `~/Library/Application Support/Code/User/settings.json`。在 Terminal 中运行相同的命令即可，路径含空格时加引号。将两个程序放在同一可写目录，保留原有文件名和执行权限，避免使用指向 agent-mail 的符号链接代替启动器。设备凭据由本用户的密钥文件保护，默认存放于 `~/.config/agent-mail/storage.key`，自定义 XDG_CONFIG_HOME 时请确保终端与图形界面宿主使用同一路径。

## 1. 预览后启用

在 `agent-mail tui` 按 **4** 可检查本机配置状态，按 **F5** 刷新。若 0.3.0 在 Windows 写入启动器路径后提示 `Invalid escape`，升级后重新预览 W。仅当未转义的值与当前启动器完整路径唯一匹配时才会提出修复，确认应用时会备份原设置。其他 JSONC 语法错误需单独检查。

关闭正在工作的会话前先等任务完成。在已安装 Agent Mail 的终端中执行。

~~~powershell
agent-mail setup codex --wake
~~~

默认只预览。核对以下项目后再写入。

- Codex 的配置路径取自 CODEX_HOME，缺省为当前用户目录的 .codex。设置会合并 session_mail MCP、multi_agent_v2 和 wake_on_agent_messages。已有同路径同参数的 Rust MCP 可以直接升级，遇到其他同名配置会拒绝覆盖。
- 启动器读取该目录的 agent-mail-launcher.json。BIN 应是原版 Codex 或原有代理的绝对路径。默认读取 VS Code 用户设置中的 chatgpt.cliExecutable，未配置时搜索 PATH 中的 Codex。已有自定义代理时，确认 BIN 仍指向它。不要把它设为 Agent Mail 自身。
- VS Code 用户级 settings.json 会把 chatgpt.cliExecutable 指向同目录的 agent-mail-codex。支持带注释的 JSONC，原文件变更前会备份。多配置文件、非默认 VS Code 或 Remote 环境请明确传入目标路径。不要给不可信的程序 App Server 访问权限。

~~~powershell
agent-mail setup codex --wake --apply
~~~

若需覆盖路径或预算，使用下面的完整命令代替。路径需是当前宿主上的绝对路径，按实际情况替换。预览时省略 --apply。

~~~powershell
agent-mail setup codex --wake --binary 'D:\Tools\codex.exe' --settings "$env:APPDATA\Code\User\settings.json" --budget 2 --hourly 3 --apply
~~~

更换数据目录时在每条命令使用同一 --data-dir 参数。若已有不同的启动配置，先备份并核对 agent-mail-launcher.json 再处理。不要给启动 VS Code 的父进程遗留 AGENT_MAIL_CODEX_BIN、DB、ALLOW、BUDGET、HOURLY_BUDGET 等环境设置，它们会覆盖文件模式。代理子进程不会继承 AGENT_MAIL_ 前缀的环境变量。

## 2. 仅授权需要的会话

重载 VS Code 窗口。新建两个可信测试会话，请它们分别调用 session_mail 的 register_session，标题设为 Mail-A 和 Mail-B。查看并逐个允许自动唤醒。

~~~powershell
agent-mail wake list
agent-mail wake allow title:Mail-A
agent-mail wake allow title:Mail-B
agent-mail wake list
~~~

重名时把 title:Mail-A 换为 list 给出的邮箱 UUID。未授权会话仍能通过 MCP 手动收发。启用期间不要为同一会话同时开启其他自动唤醒适配器。

只给 A 发一条要求。请它通过 list_sessions 找到 B，发信询问 17 加 25，让 B 只回复一次再确认。A 发出消息后先结束当前轮。如果自动唤醒成功，两边在各自的原有会话内使用 read_message、reply_message 和 ack_message。客户端的工具审批仍然生效。自动唤醒可能使用真实模型额度，其他会话来信不能代替用户授权。原版 UI 不保证渲染独立来信卡片。

## 3. 语义与故障排查

- 只唤醒已打开、已授权且成功完成过当前轮或收到空闲恢复回包的线程。忙碌时等待当前轮完成，不会代替用户打开已关闭的线程。
- --budget 默认 2，允许 0 到 10，限制每个启动器进程生成的注入尝试数。--hourly 默认 3，在同一个 SQLite 数据库共享滚动一小时预算。任意为 0 即禁用自动唤醒。这两个限制都不限制单轮内的模型及工具调用总次数。
- 通知只携带消息 ID 和读取提示，正文由 MCP 取读。数据库中的租约默认为 60 秒，宿主接受后未确认的消息 30 分钟后重新具备提醒资格。接受、读取和业务确认是独立状态。无法确认的写入保留租约和已用预算。
- 若只看到收件记录，先检查 wake list 的 enabled、实际打开的设置路径、下游程序是否支持两个功能标记以及预算。尝试结束当前任务并重新打开目标会话。已提交的请求不能通过撤销召回。

## 4. 撤销和恢复

~~~powershell
agent-mail wake deny title:Mail-A
agent-mail wake deny title:Mail-B
~~~

恢复 VS Code 的原 chatgpt.cliExecutable 和 Codex 的原有 features 配置，重载窗口。可保留 session_mail 使用手动收发。恢复时检查备份之后是否存在其他编辑，再逐项合并。不要删除数据库或设备密钥。

## 5. 开发验收

仓库根目录运行以下命令。脚本复制可执行文件到临时目录，使用临时 CODEX_HOME、设置文件和回环模拟模型，不修改日常 Codex 或 VS Code 配置。

~~~powershell
uv run --locked python scripts/rust_wake_probe.py --exe native/target/release/agent-mail.exe
~~~

可通过 --codex 指定下游程序的绝对路径。验证未授权时不触发、授权后独立轮次、工具读取与关联回复、业务确认、一次进程预算和一条用户输入。
