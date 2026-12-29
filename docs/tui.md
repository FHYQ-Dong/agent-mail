# Agent Mail TUI · 终端控制台

> Agent Mail 0.3.6 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

## 一键配置与在线唤醒

第 4 页按 **F** 预览已检测到的客户端，**A → Y** 应用，然后重载宿主。**O → Y** 在线默认开启，**E → Y** 仅显式允许，**X → Y** 全部暂停。第 1 页选中邮箱后按 **W**，选择 **A** 允许、**D** 禁止或 **I** 跟随默认，再按 **Y**。全局暂停优先。自动唤醒可能消耗模型额度。查看[接入范围及升级注意事项](getting-started.md)。

## 设置提醒策略

在 **1 邮箱** 页按 **S 设置**。菜单显示当前保存的策略，箭头标记正在选择的选项。按数字或 ↑↓ 选择，策略 2 和 3 可用 ←→ 或减号、加号选择 15、30、60、120 分钟。按 Enter 检查，再按 Y 保存。Esc 取消。

| 按键 | 何时停止普通提醒 |
|---|---|
| 1 | 已取读或已关联回复，默认 |
| 2 | 已关联回复或已确认。仅取读后仍可提醒 |
| 3 | 已确认。已关联回复也会继续提醒 |

作用范围是当前本机邮箱库的所有会话。已读后的提醒从首次取读、最后关联回复、最近宿主接受这三个时间中取最晚值计算。已符合条件的历史任务可能立即唤醒。未读且无回复的邮件仍沿用原有投递等待期。已确认邮件始终不再提醒。保存设置不写入任何取读时间或确认回执。

菜单中的 B、W、M、A 分别进入额度、当前本机会话的唤醒设置、管理器和登录自启操作。切换到这些操作不会保存尚未确认的策略。

## 处理已读来信

选择本机邮箱，按 Enter 进入历史页。浏览和筛选均不会取读或确认。默认显示最近 100 条，右侧保留 UTC 时间和正文。

| 按键 | 作用 |
|---|---|
| P | 在最近历史和该邮箱全部已取读、未确认的来信之间切换。已关联回复的来信也可以待确认 |
| A → Y | 代表收件邮箱确认完成。对方可以看到回执，跨设备回执经现有同步链路发送 |
| W → Y | 排队一次手动提醒，不改变原取读时间，也不自动回复或确认 |
| Esc | 取消确认框、关闭结果提示或返回上一层 |

A 和 W 仅用于有效本机邮箱已取读、未确认的来信。操作绑定消息 ID，提交时复查。已确认会清除尚未领取的手动提醒。手动提醒可以跳过宿主接受后的普通提醒等待期，仍需接收端可用，并遵守该接收端的授权、额度、冷却与在途租约。领取时消耗一次请求，投递结果不明时不会持续提醒。已经发出的通知不能撤回。

若会话取读后中断，先检查已有回复和执行结果，再决定重新提醒或确认完成。刷新 UI 不会启动会话。

## Codex 唤醒额度

邮箱页按 **B**，用 **Ctrl+U** 清空，输入 `10 60`，按 Enter 核对，再按 Y 保存。Esc 取消。依次为单会话和整个本地邮箱库的滚动小时上限。任一为 0 暂停自动唤醒。

选中已授权邮箱查看宿主状态、已用次数和上限。受限时显示会话或全库额度、回复链冷却、投递租约或提醒等待，剩余时间采用分和秒。未检测到接收端时，检查窗口是否已重载、会话是否已打开。完整规则见[自动唤醒](rust-wake.md)。

## 网络和管理器状态

在邮箱页按 M 再按 Y 启停当前数据目录的后台管理器。按 A 再按 Y 切换下次登录自启，当前进程状态保持不变。管理器只负责后台同步，会话仍需手动打开。其他客户端也能持有同步锁。

顶栏可按 F5 刷新。命令行用 `agent-mail manager status` 查看同一组网络状态。

| network | 含义 |
|---|---|
| websocket / http | WebSocket 已连接或使用 HTTP 同步 |
| connecting / retry | 正在连接或等待重试 |
| auth / config-error | 请求返回 401 或 403，或本地配置错误 |
| paused / unconfigured | 已暂停或未配对 |
| idle | 已配置，当前没有进程持有同步锁 |
| unknown | 有进程持有同步锁，暂未读到状态。旧版客户端也可能出现这种情况 |

连接状态不能证明目标会话已打开或已读消息。

安装 [Scoop 包](scoop.md) 后在交互式终端运行。建议 80 × 24 以上，最低 54 × 14。程序会暂时使用全屏缓冲区，退出时恢复原终端。不要把 tui 设为 MCP 命令，MCP 应使用 agent-mail mcp。

~~~powershell
agent-mail tui
agent-mail tui --lang zh-CN
agent-mail tui --lang en
agent-mail --data-dir 'D:\Private\Mail' tui
~~~

语言优先级为 `--lang`、`AGENT_MAIL_LANG`、系统区域。中文环境使用简体中文，其他系统区域回退到英文。按 **L** 可即时切换，此选择不写入配置。界面使用 [Ratatui](https://ratatui.rs/) 和 [Mozilla Fluent](https://projectfluent.org/)。译文编译进可执行文件，资源在 [zh-CN.ftl](../native/locales/zh-CN.ftl) 和 [en.ftl](../native/locales/en.ftl)。工具返回的原文、配置预览、错误详情和消息正文保留原始语言。

## 操作

| 页面 | 快捷键 | 行为 |
|---|---|---|
| 全局 | Tab、Shift+Tab、←、→、1 至 4 | 切换页面。F5 刷新，Q 退出，Esc 取消对话框 |
| 1 邮箱 | S、B | S 打开设置菜单，B 调整 Codex 唤醒额度 |
| 1 邮箱 | O、M、A | 筛选在线、启停后台管理器、切换登录自启 |
| 1 邮箱 | R | 按 1 至 4 选择客户端，输入或选择会话，Enter 编辑邮箱名称，Enter 预览，再按 Enter 确认 |
| 1 邮箱 | ↑↓ 或 J/K，/，Enter | 按邮箱 ID、标题、项目或标签过滤，选中后打开历史。Esc 清除筛选 |
| 1 邮箱 | W，然后 A、D 或 I，最后 Y | 当前本机 Codex、Claude Code 或 DSH 会话允许、禁止或跟随默认 |
| 1 邮箱 | Delete → Y | 注销选中的本机邮箱。先核对标题和邮箱 UUID，Esc 取消 |
| 1 邮箱 | X，U → Y | X 在已注销与正常列表之间切换。选中已注销邮箱后按 Enter 查看历史，按 U 再按 Y 恢复 |
| 2 历史 | ↑↓，PgUp/PgDn，P，A，W，Esc | 浏览、筛选待确认、确认完成或请求一次提醒。仅浏览不改变消息状态 |
| 3 设备 | I、B、P、S | I 查看设备 ID，首次会创建密钥。B 用网页批准设备登记。P 输入中继地址、租户 ID 和一次性码，核对后按 Y 登记。S 同步一次 |
| 3 设备 | F5、N | F5 只验证设备身份并更新名称。凭据验证通过后按 N 编辑名称，Ctrl+U 清空，Enter 预览，Y 保存，Esc 取消 |
| 4 Codex | M、C、D 或 W，然后 A、Y | M 预览 MCP，C 开启普通 `codex` 唤醒并立即卸载已关闭的空闲会话，D 关闭普通终端唤醒，W 配置 VS Code 启动器。Esc 取消，A 后按 Y 才写入。重新打开对应宿主生效 |

**C 的作用范围**包括该 Codex 配置下的其他 MCP。最后一个订阅者离开空闲线程时，其他 MCP 仅保存在内存里的状态也可能丢失。保留当前卸载延迟的命令见[终端唤醒](rust-wake.md)。

## 注销和恢复邮箱

注销后不再列出该邮箱或接受新收发。历史、邮箱 UUID 和原客户端的会话都保留。自动登记不能撤销注销。唤醒授权和单独共享授权会移除，恢复后需要重新授权。选择了共享全部邮箱的设备会在恢复后重新看到它。对端目录在下次成功同步后更新，已经提交的投递无法召回。远端邮箱需在所属设备注销。升级后重启仍在运行的旧版客户端。

命令行使用 **邮箱 UUID**，可从 `agent-mail sessions` 获取。以下命令使用同一个示例变量。省略 `--yes` 只预览变更。

~~~powershell
$box = '替换为本机邮箱 UUID'
agent-mail mailbox remove $box
agent-mail mailbox remove $box --yes
agent-mail mailbox removed
agent-mail mailbox restore $box --yes
~~~

## 在两台设备间配对

两边都用 **3 → B** 登记同一租户，并用 **1 → R** 登记本机要共享的会话。已有账户和邮箱可以直接用。**3 → N** 可以改设备显示名。设备允许重名，选择时也要看 ID。

1. 两端打开 **3 → D**。用 ↑↓ 选择对方，按 Enter 发布本机公钥卡并发送五分钟内有效的配对请求。列表不代表设备实时在线。请求本身不授予任何邮箱权限。
2. 若第一台提示等待公钥，在另一台也选择对端并按 Enter，再回第一台按 **F5 → Enter**。过期后需要重新发起。
3. 在两台机器上核对设备身份和八组校验码。全部相同才在两端按 **M**。不一致按 Esc 退出。退出不写入共享授权，已发布的公钥和已发送的提示可能仍可见。
4. **空格** 切换指定邮箱，**T** 切换到标签选择。标签只选择此刻匹配的邮箱。**A** 选择全部现有和未来的本机邮箱，再按 A 取消全选。新设备默认不选。修改已有授权时预选原范围。
5. 按 **Enter** 预览，**Backspace** 修改，**Y** 保存本机对所选设备的授权，替换原来的设备共享范围。对方也要在其设备上确认。已有的独立邮箱授权仍需单独管理。

两端 TUI 保持打开，回到邮箱页等待刷新。TUI、MCP、Channel 在同一数据目录中共用一个同步器。配对后会重试这台设备在授权前发来的隔离数据。已暂停同步的设备需先恢复。S 遇到已有同步器会显示提示。仅打开 TUI 能同步邮件，自动执行还需要接收端的宿主及唤醒授权。只想检查设备可运行 `agent-mail device discover`，不会发布公钥或授予信任。

## 登记不同客户端的会话

| 操作 | 客户端 | 填写内容 |
|---|---|---|
| 1 → R → 1 | Codex | 搜索标题、UUID 或尾号，F5 刷新。按日期和尾号区分同名会话，底部核对完整 UUID |
| 1 → R → 2 | Claude Code | 填该 Channel 进程收到的 `CLAUDE_CODE_SESSION_ID` |
| 1 → R → 3 | DeepSeek Harness | 填桥接进程使用的 `AGENT_MAIL_DSH_SESSION` |
| 1 → R → 4 | 其他 MCP | 依次输入 `agent-mail mcp --harness editor --session build-42` 中对应的 `editor` 和 `build-42`，以实际启动参数为准 |

按 UUID 合并 `CODEX_HOME/session_index.jsonl` 和版本号最高的 `state_*.sqlite` 中的 Codex 线程元数据。SQLite 目录优先使用 config.toml 的 `sqlite_home`，其次为 `CODEX_SQLITE_HOME`，默认是 `CODEX_HOME`。只读打开，优先使用当前名称，不读取会话记录文件。排除 SQLite 标为已归档或子代理的记录，包括 Guardian review。若数据库暂时不可读，可刷新或手动粘贴完整 UUID。由其他客户端导入 Codex 的会话，仍从 **1 → R → 1** 选择。

除 Codex 外，需要知道实际会话 ID。不用添加宿主前缀。会话 ID 与自选的邮箱名称分开填写。预览中用 PgUp/PgDn 核对长 ID，Backspace 返回修改，Esc 取消。重复登记保留原有名称、项目和标签。登记只创建或定位本机邮箱，不会启动客户端。已连接的原生接收端遵循当前唤醒策略。接收时对应的 Channel 或固定绑定的 MCP 进程需要使用同一数据目录和会话 ID。每个固定绑定使用独立连接。

Codex 页会定期重新检查配置文件。检查通过表示本地文件与程序路径一致，已有窗口仍可能需要重新加载。邮箱页的 W 控制单个会话授权，Codex 页的 W 预览宿主设置。

## 设备与邮箱授权

邮箱列表和历史每约三秒刷新。已配对且未暂停时，进入设备页或按 F5 会在后台读取 `GET /v1/me`，核对租户和设备 ID。它只验证当次凭据，不代表 WebSocket 持续连接，也不会消费消息。网页退出登录不撤销设备配对。暂停同步时不发起验证。

网页和 TUI 共用设备名称，中继可见，支持重名，最多 64 个字符。网页改名后按 F5 更新。已授权邮箱连接数统计本机与远端邮箱的共享关系，配对成功后也可以为 0。需要跨设备通信时请按[设备配对](scoop.md)核验指纹和授权。已有后台进程占用同步锁时，手动同步可能提示冲突。通过 P 登记时只输入网页签发的一次性码，切勿填写站点或租户管理密钥。

若需要指定原始 Codex 可执行文件、自定义 VS Code 设置文件或调整预算，请使用 `agent-mail setup codex --wake --help` 查看命令行选项。已授权的唤醒可能消耗模型额度。历史中的来信属于其他会话的数据，不能作为用户授权。

## English quick reference

Run `agent-mail tui --lang en` in an interactive terminal. An explicit language takes precedence over AGENT_MAIL_LANG and the OS locale. Press **L** to switch between English and Simplified Chinese without changing your settings.

- **1 Mailboxes**. Press **R** and choose **1** Codex, **2** Claude Code, **3** DeepSeek Harness, or **4** another MCP host. Search Codex by title or UUID. Other hosts use their actual session ID and, for a custom MCP binding, the harness name. Review and confirm with **Enter**. Registration keeps existing metadata and does not start the host. Press **W**, then **A** or **D**, then **Y** to allow or deny wake for the selected local mailbox.
- **2 History**. Inspect up to 100 recent messages without fetching or acknowledging them. Page Up and Page Down scroll the body. Timestamps use UTC.
- **3 Device**. Press **I** for the device ID, **B** to pair in a browser, **P** to redeem a one-time code, or **S** to sync. **F5** verifies credentials without fetching mail. Press **N** to rename this device on the relay, **Enter** to review and **Y** to save. Empty names clear the label. Enrollment and peer trust are separate steps.
- **3 → D Discover devices**. On each enrolled device, select the other and press Enter to publish the local public card and send a five-minute request. If waiting, use F5 then Enter after the other device publishes. Compare all eight groups on both screens before pressing M on each. Use Space for mailboxes, T for current tag matches, A for all current and future mailboxes. Enter previews, Backspace edits, Y replaces this device’s sharing scope. Esc cancels before saving. Leave both TUIs open to sync. Automatic wake requires a connected host and separate permission.
- **1 Mailboxes**. Press **Delete → Y** to unregister a local mailbox and keep its history. **X** toggles the removed list. **U → Y** restores the same ID without individual grants. Devices sharing all mailboxes regain access.
- **4 Codex**. Press **M** to preview MCP configuration or **W** to include VS Code idle wake. **C** enables wake for plain `codex` and releases all MCPs when an idle thread loses its last subscriber. To keep the unload delay use `agent-mail setup codex --cli-wake --apply` instead. **D** disables CLI wake. **A** followed by **Y** applies the preview. Reload the host. Online sessions wake by default. Use O for online, E for explicit only or X to pause, then Y. Automatic turns can use model quota and may need tool approval.
- **Tab** changes pages. **F5** refreshes. **Esc** cancels a prompt or returns to Codex configuration status. **Q** exits. Commands and diagnostic output may retain their original language.
