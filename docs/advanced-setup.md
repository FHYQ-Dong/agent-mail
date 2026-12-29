# Agent Mail 0.3.6 高级配置

普通安装请使用[一键接入](getting-started.md#auto)。本页供需要自定义路径、单独调整唤醒桥接、使用自定义 Profile 或排查已有配置冲突时参考。自动接入完成后无需重复添加同名服务。

[Codex](#codex) · [Claude Code](#cc) · [DeepSeek Harness](#dsh) · [配置样例](../examples/README.md)

<a id="paths"></a>

## 手工配置所需的路径

Scoop 用户直接运行 `agent-mail` 即可。**只有下文手工填写 CC 或 DSH 配置的示例使用这些变量。** 使用自动接入或只配置 Codex 可以跳过本节。

同一台机器默认共用程序旁的 `data/agent-mail.sqlite3`。需要独立数据目录时，在每条命令中使用相同的绝对路径，例如 `agent-mail --data-dir 'D:\AgentMailData' setup --auto` 和 `agent-mail --data-dir 'D:\AgentMailData' tui`。CC 的数据目录也要保持一致。DSH 的 `database` 要写到完整的 `agent-mail.sqlite3` 文件名。

下面的 PowerShell 示例通过 Scoop 获取跨版本稳定的路径。便携版把第一行改成解压目录，例如 `$am = "$HOME/Apps/AgentMail"`。自定义数据目录时把第三行换成对应路径。在同一个终端完成手工配置。

~~~powershell
$am = scoop prefix agent-mail
$bin = Join-Path $am 'agent-mail.exe'
$data = Join-Path $am 'data'
~~~

<a id="codex"></a>
## Codex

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
## Claude Code（CC）

按 [Claude Code 安装说明](https://code.claude.com/docs/en/setup) 安装，执行 `claude --version`，首次运行 `claude` 完成登录。以下两种方式都用 Rust 的 `channel` 子命令。

**方式 A，普通 CC 会话手动收发。** 适合日常使用。先执行 `claude mcp get mail` 检查服务名。若名称已被其他服务使用，换成未占用的名称，不要删除原服务。

~~~powershell
claude mcp add --scope user mail -- $bin --data-dir $data channel --max-notifications 0
claude mcp get mail
claude
~~~

Linux / macOS 如按[安装指南](scoop.md#linux)解压，可直接使用下面的路径。自定义安装时替换为实际路径。

~~~sh
claude mcp add --scope user mail -- "$HOME/.local/opt/agent-mail/agent-mail" --data-dir "$HOME/.local/opt/agent-mail/data" channel --max-notifications 0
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
## DeepSeek Harness（DSH）

先按 [DeepSeek Harness 官方说明](https://github.com/deepseek-ai/deepseek-harness) 安装桌面版或 CLI，并在 DSH 里完成模型设置。已有 Node.js 的用户可用 `npx @deepseek-ai/dsh web` 试用 Web。以下命令假设 `dsh --version` 可用。若仅使用 npx，命令中的 `dsh web` 换成 `npx @deepseek-ai/dsh web`。

**选择 Profile。** 下表以 DSH 0.3.0-rc.5 为例。可以先停用对应宿主再编辑。若设置了 `DSH_HOME`，使用该宿主实际继承的目录，常见默认值为 `$HOME/.dsh`。自定义 Profile 使用它自己的名称。

| 实际使用的宿主 | 相对于 DSH 主目录的配置文件 |
|---|---|
| 桌面应用 | `profiles/desktop/cordis.patch.yml` |
| Web | `profiles/web/cordis.patch.yml` |
| 自定义终端 TUI（需另有应用模板） | `profiles/tui/cordis.patch.yml` |
| 单次任务 | `profiles/headless/cordis.patch.yml` |

**生成配置片段。** 在已设置[手工配置路径](#paths)的 PowerShell 里执行。此命令只打印配置，核对路径后再使用。若插件不存在，检查是否装了旧版本或者只复制了 exe。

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
