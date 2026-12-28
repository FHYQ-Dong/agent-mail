# 原版 Codex 接入 Agent Mail

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

两种方式均保留原版客户端，按需求选一种，避免对同一线程重复领取通知。均要求同一可信本地环境，已按 [README](../README.md) 配置名为 session_mail 的 MCP，并通过 register_session 注册目标邮箱。多设备加密同步由[共享服务](daemon.md)处理。启用会带来模型及工具调用，来信不能授予执行权限。

| 方式 | 会话忙碌时 | 会话空闲时 | 实测模型角色 |
| --- | --- | --- | --- |
| 原版命令 Hooks | 在工具结束等事件提供提示，可选 Stop 续轮 | 下一次触发 Hook 再检查 | 普通提示 developer，Stop 继续提示 user |
| stdio 启动器 | 等待当前轮完成 | 可主动触发新轮次 | agent_message |
| 只配置 MCP | 主动调用 inbox 可查收 | 本机实测通知没有触发新轮次 | 工具结果 |

## stdio 启动器

适合希望原版 App Server 空闲时自动唤醒的场景。项目中的 agent-mail-codex 是可选的启动入口。它转发 stdin/stdout，使用原连接发送 thread/inject_items，不开放网络端口。它有权接触原始通信内容，仅限自己信任的本地程序。不落盘保存转发内容。普通 CLI 及非 stdio App Server 命令直接转交原版，直接启动 codex TUI 不会因此获得空闲唤醒。

在仓库根目录执行 uv sync --locked。先在单独的测试环境中为启动该客户端的父进程设置下列变量。示例未更改日常配置。

~~~powershell
$env:AGENT_MAIL_CODEX_BIN = (Get-Command codex.exe).Source
$env:AGENT_MAIL_CODEX_DB = Join-Path $HOME 'agent-mail.sqlite3'
$env:AGENT_MAIL_CODEX_ALLOW = Join-Path $HOME 'agent-mail-threads.json'
$env:AGENT_MAIL_CODEX_BUDGET = '1'
$env:AGENT_MAIL_CODEX_HOURLY_BUDGET = '1'
uv run --locked agent-mail-codex --version
~~~

- BIN 推荐设为所用原版程序的绝对路径。VS Code 测试时选该扩展自己的 bin/windows-x86_64/codex.exe。缺省尝试 PATH 中的 codex。禁止把原版目标指向启动器自己。
- DB 是同一个 MCP 数据库。ALLOW 是本地受信任文件的绝对路径，文件内容为 UTF-8 JSON 字符串数组，例如 ["01a00000-0000-7000-8000-000000000001"]。内容使用本机原生 threadId，不能用远程邮箱 UUID。未配置、缺失、格式错误或空数组均不自动投递。文件放在工作区以外，仅本机用户可写。允许名单可动态更新，已提交的动作不能撤回。
- BUDGET 是每个启动器进程可尝试注入的总次数，默认 1，允许 0 至 10。0 直接透传。重启会重新计数。该限制不限制已启动轮次中的模型调用总量。多个窗口相互独立，共用 SQLite 租约防止同时领取同一封信。
- HOURLY_BUDGET 是可选的数据库级滚动一小时预算。上例让多个窗口合计最多尝试一次。所有共用数据库的启动器要设置相同数值。缺省不参加共享计数，0 禁用本进程自动唤醒。使用本机时钟，SQLite 中的预留跨进程重启保留。仅约束此启动器，不能限制其他适配器、独立接收器或真实模型的具体用量。多个设备的预算相互独立。
- 两个实验功能都需要在测试用 Codex 配置中打开。使用 [features] 下的 multi_agent_v2 = true 和 wake_on_agent_messages = true。后者在测试版本中仍处于开发阶段。投递成功只代表 App Server 接受注入，不能代替模型取读或业务确认。等待回包时不并发注入，15 秒未收到回包后允许其他空闲目标继续，迟到回包不会冒充宿主请求的结果。未决或取消的发送保守消耗预算。失败的租约到期后，其他有预算且获授权的接收器可以重新领取，重试仍有重复唤醒风险。
- 默认关注在该连接完成过成功轮次的线程，也可在宿主显式 thread/resume 对应正确且状态 idle 的回包后关注。忙碌线程等成功完成后再尝试。关闭、归档等事件移除候选。未打开的离线线程不会主动恢复。宿主和进程关闭存在竞态，使用隔离环境验证后再考虑日常启用。
- VS Code 扩展 openai.chatgpt 26.51218.51550 的 chatgpt.cliExecutable 是受限的应用级开发设置。独立配置的 VS Code 测试实例可以将它指向本仓库 .venv/Scripts/agent-mail-codex.exe。该设置在扩展描述中明确有兼容风险。需要让新实例继承上述环境变量。单独打开一个窗口可能复用已有进程。已用同版本未修改 VSIX 在独立 VS Code 窗口验证，详见下方截图。
- 未配置 DB 或 ALLOW、数据库无法打开或预算参数无效时，启动器尽可能直接启动原版。原版程序不存在时无法启动。
- 启动原版子进程时移除全部 AGENT_MAIL_ 前缀的环境变量，包括中继令牌。正常模型和工具凭据仍按宿主默认环境继承。允许名单不是本地恶意程序的安全边界。原始线程进入关闭、归档、取消订阅或新一轮开始时会取消候选。写入前再检查一次名单。已交给 App Server 的请求无法撤回。

## 纯命令 Hooks

适合需要保留原始启动方式、无需空闲自动唤醒的场景。根据 [Codex Hooks](https://developers.openai.com/codex/hooks) 生成配置片段，命令只输出 JSON。

~~~powershell
uv run --locked python -m agent_mail.native_hooks $db --print-config
~~~

将生成的 hooks 段合并到测试用 CODEX_HOME/hooks.json，保留已有定义，按客户端提示通过 /hooks 核对、信任生成的命令。Windows 使用 PowerShell 语法。命令引用当前虚拟环境的绝对 Python 路径，移动环境后需重新生成。不要把自动化探针的临时信任记录复制到真实配置。

默认 SessionStart、UserPromptSubmit、PostToolUse 三个事件会检查未确认消息。每次仅租约领取一条，以 300 秒静默期减少重复。Hook 输出没有宿主接受回执，不设置 accepted_at、fetched_at 或 acked_at。提示仅包含阅读指令和 UUID，不插入正文。缺少注册、无效 Session 和有显式子代理字段的事件跳过。Hook 本身无法保证所有宿主都会提供子代理标志。大型工具输出也会作为 Hook 输入被读取，执行 Python 命令有额外时延。

可选 --continue-once 会额外生成 Stop Hook。仅当 stop_hook_active 为 false 且有待处理通知时请求继续。实测它会在同一轮产生 user 角色的模型上下文。即使没有额外可见用户项，也不符合严格区分模型角色的需求，所以默认关闭。若在意角色隔离，优先选择 stdio 启动器。

## 隔离验收

所有探针均使用临时目录与回环模拟模型，不向真实邮箱发送消息。在项目根目录执行，可给任意探针追加 --codex 和原版可执行文件绝对路径。

~~~powershell
uv run --locked python scripts/native_stdio_probe.py
uv run --locked python scripts/native_stdio_probe.py --busy
uv run --locked python scripts/native_hooks_probe.py
uv run --locked python scripts/native_notifications_probe.py
uv run --locked python -m unittest discover -s tests -p 'test_native*.py' -v
~~~

Windows 上原版 codex-cli 0.180.0 与扩展捆绑的 0.180.0-alpha.5.1 测试结果如下。

1. stdio 探针复现已安装扩展的两个 -c 覆盖参数和 app-server --analytics-default-enabled 启动参数，临时配置显式关闭遥测。动态允许空闲投递及忙碌中到达后等待完成两种场景均通过。两轮只出现一个 userMessage，第二轮输入为 agent_message。通知包含消息 ID，无正文。预算 1 后第二封不再唤醒。已接受与未读、未确认相互独立。损坏数据库时原版仍能初始化回应。当前测试覆盖真实二进制及协议，未覆盖扩展宿主和实际窗口。
2. Hooks 探针只对临时生成且核实来源与命令的四个定义保存可信哈希，只为模拟会话的 read_message 设置工具批准。首次模型请求期间投递，Stop 提示后模拟模型发出工具调用，第三次请求收到随机正文。宿主没有自动业务确认。空闲一秒未额外调用，第二次用户输入出现 developer 通知。两次用户输入共四次模拟请求。真实模型是否主动取读仍由模型和权限策略决定。
3. 通知探针发送 MCP 日志、资源更新、Claude Channel 与工具列表变化，随后同一连接内的 ping 收到回包。3 秒观察窗口内额外模型请求为零。下一轮模型输入及 App Server 事件均未发现随机标记，也未看到工具列表重取。这只能说明该配置下没有观察到唤醒，无法证明所有版本都不支持主动通知。
4. 已安装 CLI 对重复 --listen 和 --stdio 配合 --listen unix:// 均返回参数冲突。已有私有控制套接字的场景仍可使用[独立接收器](codex-local.md)。

## 多进程和故障回归

~~~powershell
uv run --locked python scripts/native_windows_probe.py
uv run --locked python scripts/native_windows_probe.py --failure output
uv run --locked python scripts/native_windows_probe.py --failure launcher
uv run --locked python scripts/native_windows_probe.py --shared-hourly
~~~

探针创建两个独立原版 App Server、一个临时 CODEX_HOME、一个邮件数据库和回环模型，不启动真实 VS Code 窗口。测试关闭插件目录功能，避免启动时的插件市场同步。命令可追加 --codex 指向指定原版二进制。

- 两版均拒绝另一个 App Server 同时恢复同一正在写入的线程，返回 already has an active writer。不同邮箱上的两个空闲线程可以并行接收。移除名单后没有唤醒，重新加入后各收到一次。另用两个独立 Python 进程和屏障竞争同一邮箱，只有一个成功领取，进程退出未确认的通知在模拟租约到期前无法再次领取。
- 每进程预算 1 允许两个窗口合计两次，重新启动第三个进程会获得新预算。增加共享滚动一小时预算 1 后只唤醒一个窗口，调整临时数据库中的预留时间模拟过期后另一窗口正常补收。不会修改系统时钟。
- 输入正常关闭、宿主读端断管、强制结束测试启动器并关闭其管道三种情形，均允许新进程显式恢复同一原始线程，再取得待收通知。故障注入时原进程可非零退出。该结果不意味着宿主能自动拉起替代进程，也不意味着未打开的线程会自主恢复。

## 用本机会话名称管理唤醒

先在目标 Codex 会话调用 register_session 注册邮箱。以下命令接受本机已注册的 Codex 线程，排除远端设备代理和其他带命名空间的 Harness。名单操作独立于中继共享范围，不通过 MCP 暴露给模型。

~~~powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
$env:AGENT_MAIL_CODEX_DB = $db
$env:AGENT_MAIL_CODEX_ALLOW = "$db.wake.json"
$env:AGENT_MAIL_CODEX_BUDGET = '1'
$env:AGENT_MAIL_CODEX_HOURLY_BUDGET = '3'
uv run --locked agent-mail-wake $db list
uv run --locked agent-mail-wake $db allow 'title:放大器设计'
uv run --locked agent-mail-wake $db deny 'title:放大器设计'
~~~

示例最后一行用于撤销。重复标题要从 list 结果中选定邮箱 UUID 代替 title:名称。也可在子命令前加 --allowlist 指向自己的绝对路径，须与启动器的环境变量一致。文件内容只在本机用于授权。若文件无法解析，启动器拒绝唤醒，命令行工具拒绝覆盖。每小时预算跨同一数据库内使用一致配置的启动器共享，按尝试计数。重启不会清除最近一小时记录。

[免补丁加密往返实验](VALIDATION.md) 仅在临时测试配置中许可取读、回复与确认工具。正式会话的工具审批由使用者决定，授权唤醒不授予任意工具执行权限。

## 原版 VS Code 侧边栏验收

Windows 上用 VS Code 缓存的 openai.chatgpt 26.51218.51550 VSIX，解压到全新扩展目录，启动空白工作区、临时用户配置和私有 CODEX_HOME。脚本为该一次性空目录关闭工作区信任提示，使用 unelevated 沙箱设置。不会写已安装扩展、正式配置和真实项目。测试使用 Playwright 连接该临时窗口的本机调试端口。无需下载浏览器。

~~~powershell
uv run --locked --with playwright python -m scripts.vscode_native --screenshot "$env:TEMP/mail-ui.png"
~~~

测试窗口的原生侧边栏显示一次用户输入 MAIL-NATIVE-START、一次初始回复 MAIL-NATIVE-READY 和一次新信触发的 MAIL-NATIVE-ACK。脚本核对 Webview 中的角色标签和发给模拟模型的 agent_message，用户气泡共一条。会话标题也包含输入文本，不能简单按文本出现次数统计气泡。没有显示通知 ID、独立 Agent Message 卡片或消息正文。此路径用原版扩展和原版二进制，借助本地 stdio 启动器注入，依赖开发设置和实验功能。界面表现可能随版本变化。


## 使用桌面启动的配置

需要从桌面直接启动 VS Code 时，可以将路径配置保存到指定 CODEX_HOME 下的 agent-mail-launcher.json。默认目录为用户主目录下的 .codex。使用配置文件前先核对该目录可信，启动器会执行其中指定的本机程序。使用者可手工备份后编辑已有文件。configure 只创建新文件，不覆盖已有文件，也不会自动修改 VS Code 的用户设置。

~~~powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
$binary = Get-ChildItem -Path "$HOME/.vscode/extensions/openai.chatgpt-*/bin/*/codex.exe" | Select-Object -First 1 -ExpandProperty FullName
uv run --locked agent-mail-wake $db configure --binary $binary --budget 1 --hourly 3
~~~

选择与扩展版本匹配的原版程序，扩展更新后检查原路径是否仍存在。命令会输出可用于应用级设置的 chatgpt.cliExecutable。启动器需要原版配置的 multi_agent_v2 和 wake_on_agent_messages 功能以及前述 session_mail MCP。允许名单默认是数据库路径追加 .wake.json，仍需分别注册和授权。设置任意 AGENT_MAIL_CODEX_BIN、DB、ALLOW、BUDGET、HOURLY_BUDGET 中的环境选项时，启动器会整体采用环境模式，不混用文件里的授权。配置文件不存中继凭据。

以下命令在临时配置中复现完整的原版侧边栏联调。将 $exe 指向本机 workerd。--file-config 使用上述命令创建临时启动器配置，--expand 点击界面中的 Worked for。Playwright 已缓存时可以给 uv run 追加 --offline。

~~~powershell
uv run --locked --with playwright python -m scripts.vscode_native --workerd $exe --file-config --expand --screenshot "$env:TEMP/mail-expanded.png"
~~~

接收端原版扩展在真实 VS Code 内运行，远端使用第二份数据库。由模拟模型发出 read_message、reply_message、ack_message 请求，真实 MCP 完成工具调用，发送端核验回复中的随机标记、关联关系和双方确认。测试只在一次性配置中预先许可这三个工具。展开后能看到 Used Session Mail integration，未看到单独邮件卡片。工具执行记录和终端独立邮件记录的范围不同。
