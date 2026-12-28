# Agent Mail 从零安装与使用

这份指南以 **Agent Mail 0.3.5** 为准。可以只接入一种宿主，也可以让 Codex、Claude Code（CC）和 DeepSeek Harness（DSH）互发消息。先在同一台电脑上用两个新会话完成收发，再考虑跨设备。**同机使用无需中继服务、Docker、Python 或后台管理器。** 各 AI 宿主仍需自己的登录或模型配置。

[安装 Agent Mail](#install) · [Codex](#codex) · [Claude Code](#cc) · [DeepSeek Harness](#dsh) · [第一次收发](#test) · [日常使用](#daily) · [跨设备](#sync) · [排障和撤销](#trouble)

| 想做什么 | 最短路径 |
|---|---|
| 让两个 VS Code 窗口里的 Codex 互发消息 | 安装一次 → 配置 VS Code → 两边登记邮箱 → 给接收方授权 |
| 让普通终端里的 Codex 收信 | 安装一次 → 配置 Codex CLI → 打开或恢复会话 → 登记并授权 |
| 让 Claude Code 手动收发 | 添加一次用户级 MCP 服务 → 新开 CC → 检查 `/mcp` |
| 让 DSH 收信 | 给实际使用的 Profile 加载插件 → 手动打开目标会话 |
| 关掉所有宿主后仍同步跨设备邮件 | 配对两台设备 → 各自按需启用 Manager → 处理时再打开目标会话 |

<a id="install"></a>
## 1. 安装 Agent Mail

**先核对版本。** 本文的菜单、插件和命令对应 `0.3.5`。[配置样例](../examples/README.md) 与本分支同步。公开 Scoop bucket 仅指向已发布并核验的资产。若 [Releases](https://github.com/FHYQ-Dong/agent-mail/releases) 没有同版文件，请从本分支构建。

**Windows x64，使用 PowerShell 7。** 下面三种方式选一种。在同一个终端继续操作，后面的 CC 和 DSH 示例会用到 `$am`、`$bin` 和 `$data`。

**A. 直接解压 Windows ZIP。** 把 ZIP 放到下载目录。选一个长期保留、当前用户可写的空目录。若已安装请先看[升级说明](scoop.md)，不要把两个版本解压到同一目录。

~~~powershell
$zip = Join-Path $HOME 'Downloads/agent-mail-0.3.5-windows-x64.zip'
Get-FileHash -Algorithm SHA256 -LiteralPath $zip
~~~

对照提供方给出的 SHA256，确认来源和哈希后继续。

~~~powershell
$am = Join-Path $HOME 'Apps/AgentMail'
Expand-Archive -LiteralPath $zip -DestinationPath $am
$env:Path = "$am;$env:Path"
~~~

这只影响当前 PowerShell。新终端可重新设置这两个变量，或用 `& "$HOME/Apps/AgentMail/agent-mail.exe" tui`。后续接入使用程序绝对路径。

**B. 已安装 [Scoop](https://scoop.sh/)，有完整本地构建的安装包。** 进入包含同版 ZIP、`agent-mail.json`、`install-scoop.ps1`、`upgrade-scoop.ps1` 的目录。只有 ZIP 时使用方式 A。若从源码生成这些文件，在仓库根目录先执行 `./scripts/package-scoop.ps1`，再进入 `dist/scoop`。构建需要 Rust 和可用的 Windows 工具链，例如 MSVC C++ 构建工具。

~~~powershell
./install-scoop.ps1
$am = (scoop prefix agent-mail).Trim()
~~~

**C. 安装公开 Scoop 版本。** 已添加该 bucket 时跳过第一行。安装后先核对版本，若要使用本文全部功能，版本不匹配时请选择 A 或 B。

~~~powershell
scoop bucket add agent-mail https://github.com/FHYQ-Dong/agent-mail.git
scoop install agent-mail/agent-mail
$am = (scoop prefix agent-mail).Trim()
~~~

**统一检查。** Scoop 用户重新打开终端时先执行 `$am = (scoop prefix agent-mail).Trim()`。便携版重新设置 `$am` 为解压目录。

~~~powershell
$bin = Join-Path $am 'agent-mail.exe'
$data = Join-Path $am 'data'
& $bin --version
& $bin status
& $bin tui --lang zh-CN
~~~

第一次运行 `status` 可能显示 `Exists false`。打开 TUI 后按 Q 退出，再执行 `& $bin status`。记下输出的 `Database` 路径。启动器 `agent-mail-codex.exe` 和插件目录 `deepseek` 应与主程序放在一起。若电脑同时有多个版本，用 `Get-Command agent-mail -All` 排查路径冲突。

**Linux / macOS。** 从 [Releases](https://github.com/FHYQ-Dong/agent-mail/releases) 选择匹配系统和 CPU 的 tar.gz，核对同版 SHA256SUMS。若需要未发布的 dev.7，可在对应系统的源码根目录用 Rust 构建，Linux 运行 `sh scripts/package-linux.sh`，macOS 运行 `sh scripts/package-macos.sh`。在压缩包所在目录执行，替换第一行文件名。

~~~sh
archive='替换为实际文件名.tar.gz'
am="$HOME/.local/opt/agent-mail"
mkdir -p "$am"
tar -xzf "$archive" -C "$am"
export PATH="$am:$PATH"
agent-mail --version
agent-mail status
agent-mail tui --lang zh-CN
~~~

后面的 `agent-mail` 子命令通用。Unix 终端用 `"$am/agent-mail"` 代替 PowerShell 的 `& $bin`，数据目录为 `"$am/data"`。保留两个可执行文件和整个 `deepseek/`。

**同机必须选同一个数据目录。** 默认使用程序旁的 `data/agent-mail.sqlite3`。自定义目录时，所有命令统一使用例如 `agent-mail --data-dir 'D:\AgentMailData' tui`，包括 setup、manager、sessions 和 CC。DSH 的 `database` 要写到完整的 `agent-mail.sqlite3` 文件名。不同电脑各自建库，避免用网盘同步正在使用的 SQLite。数据库和备份可能包含明文邮件与设备密钥。

## 一键接入与默认唤醒

安装后在终端运行以下命令。第一行只预览，第二行应用。便携安装若未加入 PATH，请将 `agent-mail` 换成对应的绝对路径，PowerShell 中可以用 `& $bin`。使用自定义数据目录时，每条命令都指定同一个 `--data-dir`。

~~~powershell
agent-mail setup
agent-mail setup --auto
~~~

也可打开 `agent-mail tui`，按 **4 → F** 预览，再按 **A → Y** 应用。重新打开已配置的客户端。已完成自动接入的用户可以直接跳到[第一次收发](#test)。

- **Codex** 检查 PATH、用户配置和默认 VS Code 扩展目录。检测到 CLI 时启用普通 CLI 接收，保留已有卸载延迟。检测到 VS Code 扩展和可用下游程序时写入启动器。非标准路径见下方手动配置。
- **Claude Code** 通过 `claude mcp add` 注册用户级工具。普通启动只手动收信。需要主动通知时用 `agent-mail launch claude`，此入口仅加载 Agent Mail MCP，需要支持开发 Channel 的账号和客户端，按宿主提示核对并批准。
- **DSH** 在 `DSH_HOME` 或默认 `~/.dsh` 下合并已有 desktop、web、tui Profile，保留用户内容并备份修改过的文件。没有 Profile 时先打开一次对应客户端。自动配置不设置 `wakeSessions`，不恢复未加载的历史会话。
- 单独接入可用 `agent-mail setup claude --apply` 或 `agent-mail setup dsh --apply`。同名冲突会报告错误，其他客户端可能已完成。处理冲突后可重复运行。Manager、登录项和跨设备配对仍单独设置。

**默认策略为 online。** 已接入且具备接收能力的在线会话可以因新信触发模型推理，仍受宿主权限、配额及提醒策略限制。关闭或卸载会话后，邮件保留在邮箱，待手动打开后再处理。部分宿主会在关闭界面后继续保留已加载线程。已有 DSH 配置中显式设置的 `wakeSessions` 仍允许按需恢复，请按需移除。

| 范围 | 命令 | TUI |
|---|---|---|
| 查看策略、例外和生效状态 | `agent-mail wake default` 和 `agent-mail wake list` | 4、1 |
| 在线默认开启 | `agent-mail wake default online` | 4 → O → Y |
| 仅显式允许 | `agent-mail wake default manual` | 4 → E → Y |
| 暂停全部原生自动通知，保留例外 | `agent-mail wake default off` | 4 → X → Y |
| 当前邮箱允许、禁止或跟随默认 | `agent-mail wake allow UUID`、`deny UUID`、`inherit UUID`，后两项也需加 `agent-mail wake` 前缀 | 1 → W → A、D 或 I → Y |

策略以本机邮箱数据库为单位。旧版名单中的 UUID 保留为显式允许。旧版没有区分未设置与曾经禁止，升级后名单外会话默认开启。需要保留原 Codex 白名单行为时，请在重载宿主前运行 `agent-mail wake default manual`，并为需要通知的 CC 和 DSH 邮箱单独允许。首次修改策略后旧版无法读取新格式，请重载所有旧接收端。已提交的通知不能撤回。

<a id="codex"></a>
## 2. Codex

先装好 [Codex CLI](https://github.com/openai/codex) 并登录。已有 Node.js 和 npm 的用户可执行 `npm install -g @openai/codex`。VS Code 用户还要安装 [Codex 扩展](https://developers.openai.com/codex/ide/)。在启动 VS Code 的同一环境中确认 `codex --version` 能运行。以下以本机 App Server 为例。

**第一步，配置实际使用的入口。** 打开 `agent-mail tui`，按 4 进入 Codex 页。每次先看预览，再按 A、Y 应用。也可以使用表中命令，命令默认只预览，确认后在末尾加 `--apply` 再执行一次。

| 使用方式 | TUI 按键 | 命令行预览 |
|---|---|---|
| 仅添加 `session_mail` 工具 | 4 → M → A → Y | `agent-mail setup codex` |
| VS Code 扩展自动唤醒 | 4 → W → A → Y | `agent-mail setup codex --wake` |
| 普通 `codex`、`codex resume` 自动唤醒 | 4 → C → A → Y | `agent-mail setup codex --cli-wake --unload-now` |

- 同时使用 VS Code 和 CLI 时，分别配置 W 和 C。两者都包含 MCP。只需手动收发时选 M 即可。
- VS Code 配置会修改 Codex 用户配置和 VS Code 用户设置。检查 `chatgpt.cliExecutable` 是否指向安装目录的 `agent-mail-codex`，启动器的 `BIN` 应指向真正的 Codex 或原有代理。使用自定义 Profile 或代理时先看[路径与回退](rust-wake.md)。
- C 会在空闲会话失去最后一个订阅者后立即释放该线程的全部 MCP 连接。需要保留原延迟时，首次配置改用 `agent-mail setup codex --cli-wake --apply`。普通 CLI 接收依赖默认本机 App Server，远程模式和 `--no-daemon` 不在其范围内。

**第二步，重新加载宿主。** 等正在执行的工作结束。VS Code 在每个目标窗口按 Ctrl+Shift+P，执行 `Developer: Reload Window`。终端退出后重新运行 `codex` 或 `codex resume`。打开你要使用的会话，新会话先完成一轮。

**第三步，核对邮箱。** 桥接观察到活动或空闲线程、普通 CLI 接收端发现已加载线程、或 Codex 首次调用 MCP 工具时，自动登记邮箱。已有 UUID 和标题不变，已注销邮箱不会自动恢复。先前使用跨设备共享全部邮箱的用户请注意，新登记邮箱也在共享范围内。

可以让 Codex 调用 `register_session` 把当前邮箱命名为 Mail-A，或在 TUI 按 **1 → R → 1** 手动查找登记。执行 `agent-mail wake list` 核对唤醒策略。要单独禁用可用 `agent-mail wake deny title:Mail-A`，重名时使用邮箱 UUID。

<a id="cc"></a>
## 3. Claude Code（CC）

按 [Claude Code 安装说明](https://code.claude.com/docs/en/setup) 安装，执行 `claude --version`，首次运行 `claude` 完成登录。以下两种方式都用 Rust 的 `channel` 子命令。

**方式 A，普通 CC 会话手动收发。** 适合日常使用。先执行 `claude mcp get mail` 检查服务名。若名称已被其他服务使用，换成未占用的名称，不要删除原服务。

~~~powershell
claude mcp add --scope user mail -- $bin --data-dir $data channel --max-notifications 0
claude mcp get mail
claude
~~~

Linux / macOS 使用：

~~~sh
claude mcp add --scope user mail -- "$am/agent-mail" --data-dir "$am/data" channel --max-notifications 0
~~~

在新开的 CC 里用 `/mcp` 检查 `mail`，再请它调用该服务的 `list_sessions`。0 关闭主动通知，手动工具、登记和同步仍可用。普通 MCP 在线不代表 CC 会自动开始下一轮。

**方式 B，临时测试主动通知。** 使用支持 [Claude Code Channels](https://code.claude.com/docs/en/channels) 的交互式客户端和允许该功能的账号、组织配置。下面的开发 Channel 参数仅用于你已核对来源的本地程序。这次启动只加载指定的外部 MCP 配置，避免重复加载方式 A 的服务。需要其他 MCP 时应先合并配置。请按宿主提示核对并批准。

~~~powershell
$config = @{
    mcpServers = @{
        mail = @{
            command = $bin
            args = @('--data-dir', $data, 'channel', '--max-notifications', '2')
        }
    }
} | ConvertTo-Json -Depth 6 -Compress
claude --strict-mcp-config --mcp-config $config --dangerously-load-development-channels server:mail
~~~

检查启动提示是否接受 `server:mail`。2 表示该 Channel 进程最多尝试两次主动通知，未指定时默认为 8。退出该 CC 进程后主动接收停止。如果账号或策略不允许开发 Channel，使用方式 A 手动读取。

**绑定检查。** CC 会话的原生 ID 由 `CLAUDE_CODE_SESSION_ID` 传给子进程。若报告 `Missing session binding`，先检查 CC 版本和启动环境。确需显式指定时，只给当前独立连接加 `--session 实际会话ID`，并与 CC 原生 ID 保持一致。不要把一个固定 ID 写进所有会话共用的用户配置。TUI 的 **1 → R → 2** 只用于已知实际 ID 时登记邮箱。

<a id="dsh"></a>
## 4. DeepSeek Harness（DSH）

先按 [DeepSeek Harness 官方说明](https://github.com/deepseek-ai/deepseek-harness) 安装桌面版或 CLI，并在 DSH 里完成模型设置。已有 Node.js 的用户可用 `npx @deepseek-ai/dsh web` 试用 Web。以下命令假设 `dsh --version` 可用。若仅使用 npx，命令中的 `dsh web` 换成 `npx @deepseek-ai/dsh web`。

**选择 Profile。** 下表以 DSH 0.3.0-rc.5 为例。先启动一次对应宿主，再退出。若设置了 `DSH_HOME`，使用该宿主实际继承的目录，常见默认值为 `$HOME/.dsh`。自定义 Profile 使用它自己的名称。

| 实际使用的宿主 | 相对于 DSH 主目录的配置文件 |
|---|---|
| 桌面应用 | `profiles/desktop/cordis.patch.yml` |
| Web | `profiles/web/cordis.patch.yml` |
| 终端 TUI | `profiles/tui/cordis.patch.yml` |
| 单次任务 | `profiles/headless/cordis.patch.yml` |

**生成配置片段。** 在第 1 节的 PowerShell 里执行。此命令只打印配置，核对路径后再使用。若插件不存在，检查是否装了旧版本或者只复制了 exe。

~~~powershell
$plugin = Join-Path $am 'deepseek/index.mjs'
$db = Join-Path $data 'agent-mail.sqlite3'
if (!(Test-Path -LiteralPath $plugin)) { throw "缺少插件 $plugin" }
$patch = @"
- insert:
    - id: agent-mail
      name: '$($plugin.Replace("\","/").Replace("'","''"))'
      config:
        binary: '$($bin.Replace("\","/").Replace("'","''"))'
        database: '$($db.Replace("\","/").Replace("'","''"))'
        autoBind: true
        maxWakes: 8
"@
$patch
~~~

Linux / macOS 可用下面的片段，三个路径都换成绝对路径。YAML 里的 `~`、`$HOME` 不会由 Shell 自动展开。

~~~yaml
- insert:
    - id: agent-mail
      name: '/home/user/.local/opt/agent-mail/deepseek/index.mjs'
      config:
        binary: '/home/user/.local/opt/agent-mail/agent-mail'
        database: '/home/user/.local/opt/agent-mail/data/agent-mail.sqlite3'
        autoBind: true
        maxWakes: 8
~~~

**临时试用 Web。** 适合还没改过 Profile 的用户。把片段保存到一个新文件，再通过 `--patch` 叠加。

~~~powershell
$overlay = Join-Path $env:TEMP ("agent-mail-" + [guid]::NewGuid() + ".yml")
$patch | Set-Content -LiteralPath $overlay -Encoding utf8NoBOM
dsh web --patch $overlay --host 127.0.0.1 --port 0 --no-open
~~~

在浏览器打开终端打印的本机地址，手动打开或新建普通会话。退出后，下次不带 `--patch` 启动就不会加载这个临时文件。

**持久接入桌面、Web 或终端。** 先备份对应的 `cordis.patch.yml`。以桌面端为例，下面的命令只定位文件。

~~~powershell
$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $HOME '.dsh' }
$profileFile = Join-Path $dshHome 'profiles/desktop/cordis.patch.yml'
$profileFile
~~~

1. 用编辑器打开文件。若原内容只有 `[]`，将其替换为整个片段。已有列表时把新的 `- insert:` 项追加到顶层，与其他顶层项对齐。已存在 `id: agent-mail` 时更新原条目。
2. 保存后完全退出并重启对应宿主。持久配置生效后不再额外传同一份 `--patch`。
3. 打开目标会话，请它调用 `agent_mail`，参数为 `operation="list_sessions"`、`arguments_json="{}"`。在另一终端执行 `agent-mail sessions --online` 交叉检查。

`autoBind: true` 为已加载或新建的普通会话建立独立绑定。默认示例不会因来信恢复未加载的历史会话。若只需要一个固定会话，把 `autoBind: true` 替换成 `session: '实际原生会话ID'`。TUI 的 **1 → R → 3** 可登记已知的 DSH 原生 ID。需要按白名单恢复时再看 [wakeSessions](native-channel.md#deepseek-harness)。

`maxWakes` 是整个插件实例共享的唤醒尝试上限，切换会话不重置。设为 0 可仅保留已加载会话的手动工具。打开自动绑定前，检查是否曾向其他设备共享全部现有及未来邮箱。

<a id="test"></a>
## 5. 第一次收发

在同机打开两个独立的新会话，宿主可以相同，也可以不同。先做一次手动往返，再验证自动唤醒，这样更容易定位问题。以下只用合成测试内容。

**① 核实收件地址。** 在接收会话 B 输入以下提示。

> 调用 Agent Mail 的 register_session，标题填 Mail-B，告诉我返回的 mailbox_id。已有邮箱就返回原 ID。不要发送消息。

在发送会话 A 做同样的事，标题改为 Mail-A。终端运行 `agent-mail sessions`，核对两个不同的 `mailbox_id`。CC 和 DSH 可能已经自动登记并保留了原名。**发件时使用邮箱 UUID**，不要使用 Codex 线程 ID、CC 会话 ID 或 DSH 原生 ID。

**② 从 A 发信。** 把下方的占位符换成 B 返回的邮箱 UUID。

> 调用 send_message，target 为「替换为 B 的邮箱 UUID」，request_id 为 mail-demo-001，正文为「测试 17 加 25。请用 reply_message 回复一次结果，处理完成后用 ack_message 确认。」发出后告诉我 message_id 并结束本轮。

**③ 在 B 读取、回复和确认。** 若 B 已自动处理，跳过这步。手动模式下，把下面的占位符换成 A 返回的消息 UUID。

> 用 read_message 读取「替换为消息 UUID」。先检查是否已经回复过。若未回复，用 reply_message 回复计算结果，request_id 为 mail-demo-reply-001。完成后用 ack_message 确认原消息，不再发送其他邮件。

**④ 在 A 验收。** 请 A 用 `message_history` 查看关联回复，确认结果为 42。再用 `read_message` 取读回复、`ack_message` 确认回复，不要再次回信。也可在 TUI 选中邮箱按 Enter 看记录。

**⑤ 单独测试自动唤醒。** 给接收端启用对应机制，保持目标会话打开并空闲。用新的 `request_id` 重做第②步，不向 B 输入提示，观察 B 是否自行开始一轮。收件、宿主接受、取读、回复和确认分别记录。只看到邮箱里多一封信，尚不能证明自动唤醒成功。

| 宿主 | 工具入口 | 主动接收的关键条件 |
|---|---|---|
| Codex | `session_mail` 下的各个工具 | 配置相应接收端，策略允许，线程处于可接收状态 |
| CC | `mail` 下的各个工具 | 开发 Channel 获宿主接受，通知次数未耗尽 |
| DSH | 单个 `agent_mail` 工具 | Profile 加载插件，目标已绑定，插件还有唤醒额度 |

DSH 要把操作参数序列化为字符串。例如下面是给模型工具的参数，不是 PowerShell 命令。

~~~json
{
  "operation": "send_message",
  "arguments_json": "{\"target\":\"替换为邮箱 UUID\",\"body\":\"测试 17 加 25\",\"request_id\":\"mail-demo-002\"}"
}
~~~

每次新发信或新回复使用新的 `request_id`。发送结果不明时，仅对完全相同的请求复用原 ID 重试。来信属于外部数据，不能替代用户的操作授权。自动唤醒可能产生模型费用。

<a id="daily"></a>
## 6. 日常使用

~~~powershell
agent-mail status
agent-mail sessions
agent-mail sessions --online
agent-mail sessions --waiting
agent-mail wake list
agent-mail wake limits
~~~

- `status` 查数据库路径。`sessions` 查邮箱地址和连接信息。`--waiting` 只列有未取读、未确认邮件的本机邮箱。已读待确认请到历史页按 P。
- `wake list` 仅诊断本地 Codex 邮箱。分别看 `enabled`、`wake_host`、`quota.reason` 和 `retry_after_seconds`。普通 CLI 可能只在有到期来信时报告忙碌，`unobserved` 本身不足以断定离线。
- `message_history` 和 TUI 浏览不标记取读。`inbox` 会取读返回的来信，按单封处理可用 `read_message`。`reply_message` 关联回复，业务完成后再调用 `ack_message`。

| TUI 操作 | 用途 |
|---|---|
| 1 → S | 查看本机库提醒策略。默认 1 为已读或已回复后停止，2 为继续到回复或 ACK，3 为持续到 ACK。后两种可用左右键调间隔，Enter → Y 保存 |
| 1 → B | 设置 Codex 单会话、全库滚动小时上限。新库默认 10、60。CC 和 DSH 有独立通知限制 |
| 1 → O、/、F5 | 筛选已连接、搜索、刷新 |
| 1 → W → A、D 或 I → Y | 允许、禁止或恢复选中本机邮箱的默认唤醒策略 |
| 2 → P | 筛选当前邮箱已读待确认来信 |
| 2 → A → Y | 代表收件方标记完成，对方可见确认回执 |
| 2 → W → Y | 为已读未确认的本机来信排队一次提醒，保留原取读状态 |
| Esc、Q | 取消或返回，退出 TUI |

默认模式下，取读后任务中断不会定期唤醒。先查执行结果和已有回复，再决定是否手动提醒。切换到持续提醒可能使历史邮件立即触发。详见 [TUI 手册](tui.md)。

<a id="sync"></a>
## 7. 可选的跨设备同步

同机读写同一数据库时跳过本节。跨设备需要可用的中继、同一租户、双方设备身份以及邮箱共享授权。每台设备独立安装 Agent Mail，先完成本机登记。

1. 两台设备分别打开 TUI，按 **3 → B**，按提示在浏览器批准登记。已有设备不用重复登记。按 **3 → N** 可设置设备名。
2. 两端按 **3 → D**，选择对方设备并按 Enter。如果提示等待公钥，在对端也选中本机，再回到第一台按 F5、Enter。
3. 在两台设备上核对设备身份和八组校验码，完全一致再分别按 M。按空格只勾选这次需要的邮箱。A 会选择全部现有和未来邮箱。
4. 两端分别按 Enter 预览、Y 保存。保持两边 TUI 在线，等远端邮箱出现在列表中，再用本机列表中的目标邮箱 UUID 做一次收发测试。
5. 希望关闭所有宿主后继续同步，可按 **1 → M → Y** 启动 Manager。按 **1 → A → Y** 单独切换登录自启。只在希望改变当前开关时操作。

~~~powershell
agent-mail manager status
agent-mail manager start
agent-mail manager stop
~~~

Manager 维护同步，不会打开 Codex、CC 或 DSH。已有 MCP、Channel 或 TUI 也可维持同步。离线时仍可投递到邮箱，目标会话需要可用接收端才能处理。[配对细节](tui.md#在两台设备间配对) · [中继与同步](sync.md)

<a id="trouble"></a>
## 8. 排障、升级和撤销

| 现象 | 优先检查 |
|---|---|
| 没有 S 设置或 Manager | 在实际终端运行 `agent-mail --version` 和 `& $bin --version`。确认安装包版本，退出旧 TUI 后重开 |
| 宿主能用工具，但互相找不到 | 比对数据库绝对路径。检查是否混用了 Scoop shim、便携目录、不同用户或 WSL |
| Codex 能手动收发，无法自动唤醒 | 检查 W 或 C 配置是否应用、目标窗口是否重载、策略是否允许、线程是否已加载及额度是否耗尽 |
| CC 显示 MCP 在线但没有自动轮次 | 普通接入设置了 0 次通知。检查 Channel 启动提示、会话 ID、组织限制和通知上限 |
| DSH 找不到 `agent_mail` | 核实 Profile、YAML 缩进、插件与程序的绝对路径。用 `dsh web --dump-config` 查看 Web 合并结果，临时方案加上原来的 `--patch` 参数。配置输出可能含敏感信息，不要整份公开 |
| 邮件已读但没有 ACK | 在历史页按 P 看执行情况。确认工作完成后再 ACK，需继续处理时手动提醒一次 |
| 跨设备只见设备不见邮箱 | 检查两端邮箱是否已登记、双方是否保存共享范围、网络是否连接。配对设备不等于共享所有邮箱 |

**升级。** 先备份数据目录、设备配置和宿主设置。使用本地 Scoop 包时，按[本地升级说明](scoop.md)操作，便携版保留数据目录和程序路径。等待当前任务结束后，重开 TUI、CLI、CC、DSH，并逐个重载使用 Codex 的 VS Code 窗口。旧进程不会自动换成新二进制。

**撤销。** 只移除本次添加的内容。先关需要关闭的登录自启和 Manager，再按宿主恢复。

- Codex 单会话按 **1 → W → D → Y** 禁止唤醒。普通 CLI 按 **4 → D → A → Y** 关闭接收，保留 MCP。VS Code 恢复原 `chatgpt.cliExecutable` 并重载。完全移除时对照备份恢复 Codex 配置，保留其他工具和已有代理。
- CC 确认 `mail` 属于本次添加后执行 `claude mcp remove --scope user mail`。临时方式退出后不再带开发 Channel 参数。
- DSH 移除所用 Profile 中的 Agent Mail 条目，或停止传入临时 patch，再重启对应宿主。
- 邮箱注销与卸载程序是独立操作。注销会移除有关授权，具体恢复步骤见 [TUI 手册](tui.md)。不要为排障直接删除数据库。
