# Agent Mail 从零安装与使用

这份指南以 **Agent Mail 0.3.5** 为准。可以只接入一种宿主，也可以让 Codex、Claude Code（CC）和 DeepSeek Harness（DSH）互发消息。先在同一台电脑上用两个新会话完成收发，再考虑跨设备。**同机使用无需中继服务、Docker、Python 或后台管理器。** 各 AI 宿主仍需自己的登录或模型配置。

[安装 Agent Mail](#install) · [Codex](#codex) · [Claude Code](#cc) · [DeepSeek Harness](#dsh) · [第一次收发](#test) · [日常使用](#daily) · [跨设备](#sync) · [排障和撤销](#trouble)

**已经安装？** 在终端运行 `agent-mail --version`。如果显示 `agent-mail 0.3.5`，直接去[一键接入](#auto)。已经配置好的客户端可以跳到[第一次收发](#test)。旧版用户先看[升级与授权](scoop.md#upgrade)。

需要单独配置某个宿主、编辑 YAML 或指定代理时，查看[高级配置](advanced-setup.md)。

<a id="install"></a>

## 1. 安装 Agent Mail

Windows x64 选一种安装方式即可。已有 [Scoop](#scoop) 就用它安装。想用鼠标选择目录，使用[自解压安装程序](#selfextract)。只想解压文件，可用[便携 ZIP](#portable)。Linux 和 macOS 请看[对应平台](#unix)。

<a id="scoop"></a>

**使用 [Scoop](https://scoop.sh/) 安装。** 已添加 Agent Mail bucket 时跳过第一行。已安装旧版请看[升级说明](scoop.md#upgrade)。

```powershell
scoop bucket add agent-mail https://github.com/FHYQ-Dong/agent-mail.git
scoop install agent-mail/agent-mail
agent-mail --version
```

确认版本为 `0.3.5` 后，去[一键接入](#auto)。如果[公开清单](../bucket/agent-mail.json)仍低于 `0.3.5`，请等 bucket 更新后再执行新版接入命令。已有 Scoop 安装时不要往其 `current` 目录解压另一份程序。

<a id="selfextract"></a>

**使用图形界面安装。** 只需 `agent-mail-0.3.5-windows-x64-selfextract.exe` 一个文件。发布后可从[发行页面](https://github.com/FHYQ-Dong/agent-mail/releases)下载，也可[从源码生成](scoop.md#build)。安装程序使用 Windows 的 .NET Framework 4.8，无需 Scoop、Python 或手动运行脚本。

1. 双击 EXE，点击 **浏览** 或直接输入目录。首次安装默认使用 `%LOCALAPPDATA%\Agent Mail`。选择可写的空目录，或上次用自解压程序安装的目录。浏览时选中已有其他文件的目录，程序会建议使用其中的 `Agent Mail` 子目录。
2. 按需勾选 **加入用户 PATH**，点击 **安装并配置**。程序会解压并自动配置检测到的 Codex、Claude Code 和 DeepSeek Harness。新安装默认允许在线唤醒，可能消耗模型额度。
3. 看到 **安装和配置已完成** 后，直接[重载客户端](#reload)。可点击 **打开 Agent Mail** 进入终端管理界面。若显示 **已安装，配置未完成**，展开详细信息，根据提示处理后点击 **重试**。已解压的文件会保留。

勾选 PATH 后请重新打开终端。未勾选时，在安装目录运行 `./agent-mail.exe tui`。重装到同一目录会保留 `data`。如果已设置 `AGENT_MAIL_DATA`，程序沿用该变量指定的绝对路径。用 `./agent-mail.exe status` 可在安装目录核对数据库位置。


**直接解压便携 ZIP。** 把 `agent-mail-0.3.5-windows-x64.zip` 放进下载目录，先核对来源和 SHA256。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "$HOME/Downloads/agent-mail-0.3.5-windows-x64.zip"
```

与提供方给出的哈希一致后，解压到一个可写的空目录。保留两个程序和整个 `deepseek` 目录。

```powershell
Expand-Archive -LiteralPath "$HOME/Downloads/agent-mail-0.3.5-windows-x64.zip" -DestinationPath "$HOME/Apps/AgentMail"
$env:Path = "$HOME/Apps/AgentMail;$env:Path"
agent-mail --version
```

保留这个 PowerShell 窗口继续[一键接入](#auto)，并在这里运行 `agent-mail status` 和 `agent-mail sessions`。PATH 设置只对当前终端有效。新开窗口时进入解压目录，使用 `./agent-mail.exe status`、`./agent-mail.exe sessions` 或 `./agent-mail.exe tui`，可避免调用到旧版。

<a id="unix"></a>

**Linux / macOS。** 按 [Linux 安装步骤](scoop.md#linux) 或 [macOS 安装步骤](scoop.md#macos) 校验并解压对应架构的 `0.3.5` 包。在能运行 `agent-mail --version` 的终端继续下面的步骤。

<a id="auto"></a>

## 一键接入与默认唤醒

**自解压程序已完成配置时直接[重载客户端](#reload)。** 只想配置一种客户端时跳过下方命令，选择 [Codex](#codex)、[Claude Code](#cc) 或 [DSH](#dsh)。

要接入所有检测到的客户端，运行下面一条命令。新安装默认允许在线唤醒，可能消耗模型额度。只想预览时运行 `agent-mail setup`。

```powershell
agent-mail setup --auto
```

也可打开 `agent-mail tui`，按 **4 → F** 预览，再按 **A → Y** 应用。

<a id="reload"></a>

**重载客户端。** 等当前任务完成后，重开终端里的客户端或桌面应用。VS Code 要在对应窗口执行 `Developer: Reload Window`。打开两个会话后即可[做第一次收发](#test)。

用 `agent-mail status` 查看数据库路径，`agent-mail tui` 打开管理界面。首次运行若看到 `Exists false`，先开一次 TUI，按 **Q** 退出后再检查。同机使用不需要设备配对或常驻 Manager。

同机客户端默认共用程序旁的 `data/agent-mail.sqlite3`。指定独立数据目录时请看[自定义路径](advanced-setup.md#paths)。每台电脑各自建库，避免用网盘同步正在使用的 SQLite。数据库和备份可能包含明文邮件与设备密钥。

**配置范围**

- **Codex** 检查 PATH、用户配置和默认 VS Code 扩展目录。检测到 CLI 时启用普通 CLI 接收，保留已有卸载延迟。检测到 VS Code 扩展和可用下游程序时写入启动器。非标准路径见[高级配置](advanced-setup.md#codex)。
- **Claude Code** 通过 `claude mcp add` 注册用户级工具。普通启动只手动收信。需要主动通知时用 `agent-mail launch claude`，此入口仅加载 Agent Mail MCP，需要支持开发 Channel 的账号和客户端，按宿主提示核对并批准。
- **DSH** 检测到 dsh 命令、已指定的 `DSH_HOME`、已有 Profile 或受支持的 Scoop 桌面安装时，在 DSH 主目录预置 desktop、web、tui 补丁。已存在且需要修改的文件会先备份再合并。自动配置不设置 `wakeSessions`，不恢复未加载的历史会话。
- 同名冲突会报告错误，其他客户端可能已完成。处理冲突后可重复运行。Manager、登录项和跨设备配对仍单独设置。

**默认策略为 online。** 已接入且具备接收能力的在线会话可以因新信触发模型推理，仍受宿主权限、配额及提醒策略限制。关闭或卸载会话后，邮件保留在邮箱，待手动打开后再处理。部分宿主会在关闭界面后继续保留已加载线程。已有 DSH 配置中显式设置的 `wakeSessions` 仍允许按需恢复，请按需移除。

| 范围                           | 命令                                                                                                   | TUI                      |
| ------------------------------ | ------------------------------------------------------------------------------------------------------ | ------------------------ |
| 查看策略、例外和生效状态       | `agent-mail wake default` 和 `agent-mail wake list`                                                | 4、1                     |
| 在线默认开启                   | `agent-mail wake default online`                                                                     | 4 → O → Y              |
| 仅显式允许                     | `agent-mail wake default manual`                                                                     | 4 → E → Y              |
| 暂停全部原生自动通知，保留例外 | `agent-mail wake default off`                                                                        | 4 → X → Y              |
| 当前邮箱允许、禁止或跟随默认   | `agent-mail wake allow UUID`、`deny UUID`、`inherit UUID`，后两项也需加 `agent-mail wake` 前缀 | 1 → W → A、D 或 I → Y |

策略以本机邮箱数据库为单位。旧版名单中的 UUID 保留为显式允许。旧版没有区分未设置与曾经禁止，升级后名单外会话默认开启。需要保留原 Codex 白名单行为时，请在重载宿主前运行 `agent-mail wake default manual`，并为需要通知的 CC 和 DSH 邮箱单独允许。首次修改策略后旧版无法读取新格式，请重载所有旧接收端。已提交的通知不能撤回。

<a id="codex"></a>

## 2. Codex

安装并登录 [Codex CLI](https://github.com/openai/codex)。VS Code 用户还需安装 [Codex 扩展](https://developers.openai.com/codex/ide/)。已完成[一键接入](#auto)的用户直接重载客户端。

**只配置 Codex** 时选用下表中的命令。它们不会配置 CC 或 DSH。CLI 和 VS Code 都需要自动唤醒时，分别运行后两条。

| 用途                            | 一次性配置                                    |
| ------------------------------- | --------------------------------------------- |
| 仅添加手动收发工具              | `agent-mail setup codex --apply`            |
| 普通 CLI 自动唤醒，保留卸载延迟 | `agent-mail setup codex --cli-wake --apply` |
| VS Code 自动唤醒                | `agent-mail setup codex --wake --apply`     |

- **VS Code** 在每个目标窗口执行 `Developer: Reload Window`，再打开目标会话。
- **终端** 重新运行 `codex` 或 `codex resume`。普通 CLI 自动唤醒需要本机 daemon。如果客户端使用进程内模式，可用 `agent-mail codex` 启动带桥接的终端。

新会话先完成一轮，再用 `agent-mail wake list` 核对邮箱。支持的接收端会自动登记已观察到的线程，已有 UUID 和标题保持不变。自定义 VS Code Profile、代理或只需手动工具的用户见 [Codex 高级配置](advanced-setup.md#codex)。

<a id="cc"></a>

## 3. Claude Code（CC）

已完成[一键接入](#auto)后，重新启动 `claude`，用 `/mcp` 确认 `mail` 已连接。只接入 Claude Code 时运行一次 `agent-mail setup claude --apply`。

日常启动提供手动收发。要接收主动通知，请用 `agent-mail launch claude` 启动，核对宿主显示的 `server:mail` 授权提示。该入口只加载 Agent Mail MCP，需要客户端及账号支持开发 Channel。其他启动方式见 [CC 高级配置](advanced-setup.md#cc)。

<a id="dsh"></a>

## 4. DeepSeek Harness（DSH）

已完成[一键接入](#auto)且输出包含 DSH 的用户，直接打开或重启 Desktop、Web 或已安装的 TUI。**无需提前打开每个宿主，也无需手改 YAML。**

只接入 DSH、仅使用 npx 或自动检测未找到桌面版时，运行一次即可预置三个入口。

```powershell
agent-mail setup dsh --apply
```

请使用与宿主相同的 `DSH_HOME`。首次运行 [DSH](https://github.com/deepseek-ai/deepseek-harness) 时按宿主提示完成模型设置。打开一个普通会话，请它用 `agent_mail` 列出会话，再通过 `agent-mail sessions --online` 核对。

Agent Mail 只预置用户补丁。DSH 0.3.0-rc.5 的桌面发行包和独立 CLI 未内置名为 `tui` 的应用模板，预置补丁不会安装终端应用。默认只绑定已加载的普通会话，不因新信打开历史会话。其他 Profile、固定绑定和冲突处理见 [DSH 高级配置](advanced-setup.md#dsh)。

<a id="test"></a>

## 5. 第一次收发

在同一台电脑上打开两个新测试会话 A 和 B。把下面的引用文字发给对应的 AI，会话可以来自不同客户端。测试会设置邮箱名称，请使用新会话，避免覆盖日常邮箱的标题、项目或标签。

**① 在 B 准备收件。**

> 请用 Agent Mail 的 register_session 把本会话的测试邮箱命名为 Mail-B，告诉我返回的 mailbox_id。先不要发信。

**② 在 A 发出测试请求。** 保持 B 打开。只有出现重名时才需要手工核对 B 返回的邮箱 UUID。

> 请用 Agent Mail 的 register_session 把本会话的测试邮箱命名为 Mail-A。调用 list_sessions 查找 Mail-B。只有标题完全相同的邮箱恰好有一个时，才用它的 mailbox_id 作为 target 调用 send_message，否则停下让我核对。用新的 request_id，正文为「请计算 17 加 25，用 reply_message 关联回复一次结果，用新的 request_id，处理完成后用 ack_message 确认原信。」发出后告诉我 message_id 并结束本轮。

**③ 仅当 B 没有自行处理时，在 B 输入以下提示。** 如果已经收到回复，直接去第④步。

> 请用 message_history 查找本轮 Mail-A 发来的 17 加 25 测试。找不到唯一来信时停下。用 read_message 读取它，如果还没回复，就用 reply_message 关联回复一次计算结果，使用新的 request_id。最后用 ack_message 确认原信。

**④ 在 A 验收。** 看到唯一关联回复为 **42**，且双方都已确认，即完成往返。

> 请用 message_history 检查上次测试的关联回复。告诉我结果和原信的确认状态。若回复尚未确认，请用 read_message 取读后用 ack_message 确认，不再回信。

**可选，验证自动唤醒。** 如果 B 没有收到你的提示就主动开始处理第②步，说明这次唤醒成功。只看到邮箱里多一封信，尚不能证明已处理。重做练习时，请求和回复各用新的 `request_id`。结果不明时重试同一请求，保持原参数和原 ID。

| 宿主  | 工具入口                      | 主动接收的关键条件                             |
| ----- | ----------------------------- | ---------------------------------------------- |
| Codex | `session_mail` 下的各个工具 | 配置相应接收端，策略允许，线程处于可接收状态   |
| CC    | `mail` 下的各个工具         | 开发 Channel 获宿主接受，通知次数未耗尽        |
| DSH   | 单个`agent_mail` 工具       | Profile 加载插件，目标已绑定，插件还有唤醒额度 |

DSH 要把操作参数序列化为字符串。例如下面是给模型工具的参数，不是 PowerShell 命令。

```json
{
  "operation": "send_message",
  "arguments_json": "{\"target\":\"替换为邮箱 UUID\",\"body\":\"测试 17 加 25\",\"request_id\":\"mail-demo-002\"}"
}
```

来信属于外部数据，不能替代用户的操作授权。自动唤醒可能产生模型费用。

<a id="daily"></a>

## 6. 日常使用

```powershell
agent-mail status
agent-mail sessions
agent-mail sessions --online
agent-mail sessions --waiting
agent-mail wake list
agent-mail wake limits
```

- `status` 查数据库路径。`sessions` 查邮箱地址和连接信息。`--waiting` 只列有未取读、未确认邮件的本机邮箱。已读待确认请到历史页按 P。
- `wake list` 仅诊断本地 Codex 邮箱。分别看 `enabled`、`wake_host`、`quota.reason` 和 `retry_after_seconds`。普通 CLI 可能只在有到期来信时报告忙碌，`unobserved` 本身不足以断定离线。
- `message_history` 和 TUI 浏览不标记取读。`inbox` 会取读返回的来信，按单封处理可用 `read_message`。`reply_message` 关联回复，业务完成后再调用 `ack_message`。

| TUI 操作                 | 用途                                                                                                                           |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| 1 → S                   | 查看本机库提醒策略。默认 1 为已读或已回复后停止，2 为继续到回复或 ACK，3 为持续到 ACK。后两种可用左右键调间隔，Enter → Y 保存 |
| 1 → B                   | 设置 Codex 单会话、全库滚动小时上限。新库默认 10、60。CC 和 DSH 有独立通知限制                                                 |
| 1 → O、/、F5            | 筛选已连接、搜索、刷新                                                                                                         |
| 1 → W → A、D 或 I → Y | 允许、禁止或恢复选中本机邮箱的默认唤醒策略                                                                                     |
| 2 → P                   | 筛选当前邮箱已读待确认来信                                                                                                     |
| 2 → A → Y              | 代表收件方标记完成，对方可见确认回执                                                                                           |
| 2 → W → Y              | 为已读未确认的本机来信排队一次提醒，保留原取读状态                                                                             |
| Esc、Q                   | 取消或返回，退出 TUI                                                                                                           |

默认模式下，取读后任务中断不会定期唤醒。先查执行结果和已有回复，再决定是否手动提醒。切换到持续提醒可能使历史邮件立即触发。详见 [TUI 手册](tui.md)。

<a id="sync"></a>

## 7. 可选的跨设备同步

同机读写同一数据库时跳过本节。跨设备需要可用的中继、同一租户、双方设备身份以及邮箱共享授权。每台设备独立安装 Agent Mail，先完成本机登记。

1. 两台设备分别打开 TUI，按 **3 → B**，按提示在浏览器批准登记。已有设备不用重复登记。按 **3 → N** 可设置设备名。
2. 两端按 **3 → D**，选择对方设备并按 Enter。如果提示等待公钥，在对端也选中本机，再回到第一台按 F5、Enter。
3. 在两台设备上核对设备身份和八组校验码，完全一致再分别按 M。按空格只勾选这次需要的邮箱。A 会选择全部现有和未来邮箱。
4. 两端分别按 Enter 预览、Y 保存。保持两边 TUI 在线，等远端邮箱出现在列表中，再用本机列表中的目标邮箱 UUID 做一次收发测试。
5. 希望关闭所有宿主后继续同步，可按 **1 → M → Y** 启动 Manager。按 **1 → A → Y** 单独切换登录自启。只在希望改变当前开关时操作。

```powershell
agent-mail manager status
agent-mail manager start
agent-mail manager stop
```

Manager 维护同步，不会打开 Codex、CC 或 DSH。已有 MCP、Channel 或 TUI 也可维持同步。离线时仍可投递到邮箱，目标会话需要可用接收端才能处理。[配对细节](tui.md#在两台设备间配对) · [中继与同步](sync.md)

<a id="trouble"></a>

## 8. 排障、升级和撤销

| 现象                                  | 优先检查                                                                                                                                                                |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 没有 S 设置或 Manager                 | 在实际终端运行`agent-mail --version`。Windows 用 `Get-Command agent-mail -All` 排查多个安装路径，退出旧 TUI 后重开                                                  |
| 命令不识别`--data-dir` 或 `setup` | 项目里的`uv run agent-mail` 会启动 Python 兼容版。请在虚拟环境外的 PowerShell 直接运行 `agent-mail --version` 核对 Scoop 版本                                       |
| 宿主能用工具，但互相找不到            | 比对数据库绝对路径。检查是否混用了 Scoop shim、便携目录、不同用户或 WSL                                                                                                 |
| Codex 能手动收发，无法自动唤醒        | 检查 W 或 C 配置是否应用、目标窗口是否重载、策略是否允许、线程是否已加载及额度是否耗尽                                                                                  |
| CC 显示 MCP 在线但没有自动轮次        | 普通接入设置了 0 次通知。检查 Channel 启动提示、会话 ID、组织限制和通知上限                                                                                             |
| DSH 找不到`agent_mail`              | 核实 Profile、YAML 缩进、插件与程序的绝对路径。用`dsh web --dump-config` 查看 Web 合并结果，临时方案加上原来的 `--patch` 参数。配置输出可能含敏感信息，不要整份公开 |
| 邮件已读但没有 ACK                    | 在历史页按 P 看执行情况。确认工作完成后再 ACK，需继续处理时手动提醒一次                                                                                                 |
| 跨设备只见设备不见邮箱                | 检查两端邮箱是否已登记、双方是否保存共享范围、网络是否连接。配对设备不等于共享所有邮箱                                                                                  |

**升级。** 先备份数据目录、设备配置和宿主设置。使用本地 Scoop 包时，按[本地升级说明](scoop.md)操作，便携版保留数据目录和程序路径。等待当前任务结束后，重开 TUI、CLI、CC、DSH，并逐个重载使用 Codex 的 VS Code 窗口。旧进程不会自动换成新二进制。

**撤销。** 只移除本次添加的内容。先关需要关闭的登录自启和 Manager，再按宿主恢复。

- Codex 单会话按 **1 → W → D → Y** 禁止唤醒。普通 CLI 按 **4 → D → A → Y** 关闭接收，保留 MCP。VS Code 恢复原 `chatgpt.cliExecutable` 并重载。完全移除时对照备份恢复 Codex 配置，保留其他工具和已有代理。
- CC 确认 `mail` 属于本次添加后执行 `claude mcp remove --scope user mail`。临时方式退出后不再带开发 Channel 参数。
- DSH 移除所用 Profile 中的 Agent Mail 条目，或停止传入临时 patch，再重启对应宿主。
- 邮箱注销与卸载程序是独立操作。注销会移除有关授权，具体恢复步骤见 [TUI 手册](tui.md)。不要为排障直接删除数据库。
