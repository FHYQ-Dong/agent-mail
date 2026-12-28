# Rust 版 Codex 自动唤醒

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

Windows、Linux 和 macOS 使用同一份 Rust 代码。安装包内的 agent-mail 与 agent-mail-codex 两个入口都要保留。各启动方式共用本机邮箱、唤醒授权、投递租约和滚动小时预算。自动唤醒可能消耗模型额度。

## 直接运行 codex

已在 Windows 的 Codex CLI 0.180.0 验证。普通终端使用原版 Codex 本机 App Server。只需配置一次，无需改别名或安装扩展。**4 → C → A → Y** 等同于以下预览和应用命令。

~~~powershell
agent-mail setup codex --cli-wake --unload-now
agent-mail setup codex --cli-wake --unload-now --apply
~~~

- **立即释放**。上面两条命令使用 `thread_unload_delay_secs = 0`。空闲线程的最后一个订阅者退出后，该线程的所有 MCP 连接会释放，其他 MCP 的内存状态可能丢失。已有非零设置时拒绝覆盖。正在执行的任务不会被强制中止。
- **保留原延迟**。首次配置时从两条命令去掉 `--unload-now`。此版本 Codex 默认约 60 秒。窗口关闭后仍加载的线程在这段时间内可能继续收信并触发唤醒。要切换回原延迟，请先用下方禁用命令移除 Agent Mail 写入的零延迟设置。
- **只同步**。只需要工具和收发时用 `agent-mail setup codex --apply`。已启用唤醒的用户要单独关闭唤醒。

重新打开 `codex` 或 `codex resume`。新会话先完成一轮，在 TUI 用 **1 → R → 1** 登记，选中本机邮箱按 **W → A → Y** 授权。已登记且已授权的邮箱不用重复操作。无须保持 TUI 打开。

普通终端由 `session_mail` MCP 连到 `$CODEX_HOME/app-server-control/app-server-control.sock`。同一数据目录和 Codex 主目录的多个 MCP 只选一个接收进程。仅检查有待投递消息且已授权的线程，查询已加载列表和空闲状态，不主动恢复、不订阅线程。忙碌时等待，已卸载的会话在下次恢复时补收。工作期间需要 Codex 默认本机服务可用，远程、独立运行的 `--no-daemon` 或另一个主目录的 App Server 不在这条连接的范围内。启用标记和配置路径不代表连接已经建立。

最后一个使用者释放连接后 Agent Mail 自动停止，Codex 自己的后台服务可能保留。仍开启的 TUI、其他客户端或手动 `agent-mail sync --watch` 可以继续同步。关闭普通 CLI 唤醒可用 **4 → D → A → Y** 或以下命令。它保留 MCP、功能标记、VS Code 设置及邮箱授权，只移除 CLI 接收配置和带有 Agent Mail 管理标记的零延迟设置。

~~~powershell
agent-mail setup codex --disable-cli-wake --apply
~~~

## 独立终端启动器（可选）

先用 `agent-mail codex --help` 确认客户端有此命令。已在 Windows 和 Codex CLI 0.180.0 验证。已登记并授权的邮箱可以直接恢复原会话。先等旧终端的任务结束，退出原会话，在原项目目录执行下面任意一条。

~~~powershell
agent-mail codex resume                 # 打开原版会话选择器
agent-mail codex resume --last          # 恢复上次会话
agent-mail codex resume <thread-uuid>   # 指定 Codex 会话 UUID，替换整个占位符
agent-mail codex                        # 新建会话
~~~

使用 Codex 的会话 UUID，邮箱 UUID 仅用于 Agent Mail 操作。新会话先完成一轮，在另一个终端打开 `agent-mail tui`，按 **1 → R → 1** 搜索并登记，选中本机邮箱按 **W → A → Y** 授权。也可以用下文第 2 节的命令。保持该 Codex 终端打开。已配对设备共用现有同步器。未配对的本机邮箱可离线通信。

普通 `codex` 不会经由此入口。CLI 不需要配置 VS Code，也不需要安装扩展补丁。启动器复用同一数据目录下已配置的 `session_mail`。没有配置时通过 App Server 参数临时加载 MCP 和唤醒功能，不把这些配置写入用户文件。原版 Codex 仍可能保存自己的终端偏好。已明确禁用 MCP 或数据目录不匹配时停止启动。可用 `agent-mail --data-dir <绝对目录> codex resume` 选择原来的目录。

默认从 PATH 查找 Codex。启动器选项放在 Codex 参数前，需要时用 `--` 分隔。使用同一数据库的已有启动器预算会沿用，单次可指定 `--budget` 和 `--hourly`。

~~~powershell
agent-mail codex --budget 1 -- --no-alt-screen
agent-mail codex --binary 'D:\Tools\codex.exe' resume --last
~~~

每次运行打开一个仅供本机使用的临时回环 WebSocket，原版 Codex TUI 通过 `--remote` 和一次性随机令牌连接。通过认证后停止监听，桥接至本次启动的 stdio App Server。启用 `multi_agent_v2` 和 `wake_on_agent_messages`，空闲时用 `thread/inject_items` 投递 `agent_message`，不向用户输入队列追加文字。退出终端后该启动器及其 App Server 退出。不同交互终端各有自己的 App Server。

仅支持交互终端。不要另传 `--remote`、`--remote-auth-token-env`、`--cloud` 或 `--no-daemon`。当前 Codex 的远程模式也限制 `--add-dir` 与 `--worktree`。如需使用其他工作目录，先在终端切换目录再启动。

**授权与工具审批分开。** 自动轮次可以收到消息 ID，读取正文、回复或确认仍可能出现 Codex 工具审批。请核对具体调用。审批策略禁止调用时，邮件可能继续显示未处理。退出后不会替你重启 Codex，稍后通过此入口恢复原线程可处理积压邮件。

macOS 使用默认的 `~/Library/Application Support/Code/User/settings.json`。在 Terminal 中运行相同的命令即可，路径含空格时加引号。将两个程序放在同一可写目录，保留原有文件名和执行权限，避免使用指向 agent-mail 的符号链接代替启动器。设备凭据由本用户的密钥文件保护，默认存放于 `~/.config/agent-mail/storage.key`，自定义 XDG_CONFIG_HOME 时请确保终端与图形界面宿主使用同一路径。

## 1. VS Code 扩展预览后启用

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
agent-mail setup codex --wake --binary 'D:\Tools\codex.exe' --settings "$env:APPDATA\Code\User\settings.json" --budget 10 --hourly 60 --apply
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

邮箱页按 **S** 配置整个本机库的[提醒策略](tui.md)。策略 1 取读或回复后停止，策略 2 持续到回复或确认，策略 3 持续到确认。后两种间隔可设 15、30、60 或 120 分钟。历史页 P 筛选待确认来信，A 确认完成，W 单次提醒。

- 只唤醒已打开、已授权且成功完成过当前轮或收到空闲恢复回包的线程。忙碌时等待当前轮完成，不会代替用户打开已关闭的线程。
- Rust 版每个会话默认每滚动 3600 秒 10 次，整库默认 60 次。每次预留在满一小时后独立释放。不同窗口对同一会话共享额度，重启不会清零。旧版留下的预留只计入全库，无法可靠地划分到各会话。
- 同一数据库内按 reply_to 追溯到最早的消息，同一链 600 秒内最多 4 次自动唤醒尝试，超出后可先处理其他链。该规则也适用于人工关联回复，无法识别改发独立新邮件的循环。所有限制针对唤醒尝试，不限制单轮模型成本。
- 用 `agent-mail wake limits` 看本机额度，`agent-mail wake limits --session 10 --global 60` 同时保存两项。也可在 TUI 邮箱页按 B。单会话接受 0–10，全库接受非负 32 位整数，任一设为 0 均暂停。恢复正值后新版接收进程下一次轮询重新检查。
- 数据库未设置时沿用与本库匹配的启动器配置，旧 BUDGET 数值改作单会话每小时上限。库内设置覆盖正值。启动参数显式指定的限额和环境变量模式的限额仍可进一步收紧。启动器本身设为 0 或无效时，需修正配置后重启。旧二进制需重新加载才能执行新规则。
- `agent-mail wake list` 分别显示 enabled 授权、wake_host 宿主观测、quota 额度及冷却。retry_after_seconds 是限制预计解除的剩余秒数，不能保证届时宿主空闲。宿主观测不用于授权。VS Code 及交互启动器上报已授权线程的空闲或忙碌状态，普通 CLI 仅在检查到期邮件时报告忙碌。旧版、未加载或无可用观测均显示 unobserved。共享额度和进程特有的更低上限可能不同。
- 通知只携带消息 ID 和读取提示，正文由 MCP 取读。数据库中的租约默认为 60 秒，默认[提醒策略](tui.md)下，宿主接受后，只有仍未取读、未确认且收件方没有关联回复的消息，才在 30 分钟后重新具备普通提醒资格。取读后中断可在[历史页](tui.md)请求一次手动提醒。接受、读取和业务确认是独立状态。无法确认的写入保留租约和已用预算。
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
uv run --locked python scripts/rust_cli_wake_probe.py --exe native/target/release/agent-mail.exe --plain
uv run --locked python scripts/rust_cli_wake_probe.py --exe native/target/release/agent-mail.exe
uv run --locked python scripts/rust_cli_wake_probe.py --exe native/target/release/agent-mail.exe --temporary
~~~

第一个脚本可通过 --codex 指定下游程序的绝对路径。验证未授权时不触发、授权后独立轮次、工具读取与关联回复、业务确认、单会话限额、同进程恢复和一条用户输入。后三条在 Windows conhost 运行实际 Codex 终端，覆盖新建、按 UUID 恢复、忙碌等待、退出后补收与进程清理。--plain 直接启动原版 Codex，检查 MCP 接管和释放。最后两条测试独立启动器，分别使用预配置和动态加载的 MCP。这些测试只使用本机模拟模型。
