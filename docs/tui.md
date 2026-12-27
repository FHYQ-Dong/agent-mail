# Agent Mail TUI · 终端控制台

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
| 1 邮箱 | R | 按 1 至 4 选择客户端，输入或选择会话，Enter 编辑邮箱名称，Enter 预览，再按 Enter 确认 |
| 1 邮箱 | ↑↓ 或 J/K，/，Enter | 按邮箱 ID、标题、项目或标签过滤，选中后打开历史。Esc 清除筛选 |
| 1 邮箱 | W，然后 A 或 D，最后 Y | 允许或禁止当前本机 Codex 会话自动唤醒。按邮箱 UUID 授权，避免同名冲突 |
| 2 历史 | ↑↓，PgUp/PgDn，Esc | 浏览选中邮箱最近 100 条记录。时间为 UTC。只读查看不会使消息变为已取读或已确认 |
| 3 设备 | I、B、P、S | I 查看设备 ID，首次会创建密钥。B 用网页批准设备登记。P 输入中继地址、租户 ID 和一次性码，核对后按 Y 登记。S 同步一次 |
| 3 设备 | F5、N | F5 只验证设备身份并更新名称。凭据验证通过后按 N 编辑名称，Ctrl+U 清空，Enter 预览，Y 保存，Esc 取消 |
| 4 Codex | M 或 W，然后 A、Y | 查看 MCP、功能开关、启动器、VS Code 路径和已授权数量。M 预览 MCP，W 预览 MCP 与空闲唤醒。Esc 返回状态页，按 A 再按 Y 才会写入，随后重载 Codex |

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
| 1 → R → 1 | Codex | 搜索标题或粘贴完整 UUID，只读取 `CODEX_HOME/session_index.jsonl` 元数据 |
| 1 → R → 2 | Claude Code | 填该 Channel 进程收到的 `CLAUDE_CODE_SESSION_ID` |
| 1 → R → 3 | DeepSeek Harness | 填桥接进程使用的 `AGENT_MAIL_DSH_SESSION` |
| 1 → R → 4 | 其他 MCP | 依次输入 `agent-mail mcp --harness editor --session build-42` 中对应的 `editor` 和 `build-42`，以实际启动参数为准 |

除 Codex 外，需要知道实际会话 ID。不用添加宿主前缀。会话 ID 与自选的邮箱名称分开填写。预览中用 PgUp/PgDn 核对长 ID，Backspace 返回修改，Esc 取消。重复登记保留原有名称、项目和标签。登记只创建或定位本机邮箱，不会启动客户端或授予自动唤醒权限。接收时对应的 Channel 或固定绑定的 MCP 进程需要使用同一数据目录和会话 ID。每个固定绑定使用独立连接。

Codex 页会定期重新检查配置文件。检查通过表示本地文件与程序路径一致，已有窗口仍可能需要重新加载。邮箱页的 W 控制单个会话授权，Codex 页的 W 预览宿主设置。

## 设备与邮箱授权

邮箱列表和历史每约三秒刷新。已配对且未暂停时，进入设备页或按 F5 会在后台读取 `GET /v1/me`，核对租户和设备 ID。它只验证当次凭据，不代表 WebSocket 持续连接，也不会消费消息。网页退出登录不撤销设备配对。暂停同步时不发起验证。

网页和 TUI 共用设备名称，中继可见，支持重名，最多 64 个字符。网页改名后按 F5 更新。已授权邮箱连接数统计本机与远端邮箱的共享关系，配对成功后也可以为 0。需要跨设备通信时请按[设备配对](scoop.md)核验指纹和授权。已有后台进程占用同步锁时，手动同步可能提示冲突。通过 P 登记时只输入网页签发的一次性码，切勿填写站点或租户管理密钥。

若需要指定原始 Codex 可执行文件、自定义 VS Code 设置文件或调整预算，请使用 `agent-mail setup codex --wake --help` 查看命令行选项。已授权的唤醒可能消耗模型额度。历史中的来信属于其他会话的数据，不能作为用户授权。

## English quick reference

Run `agent-mail tui --lang en` in an interactive terminal. An explicit language takes precedence over AGENT_MAIL_LANG and the OS locale. Press **L** to switch between English and Simplified Chinese without changing your settings.

- **1 Mailboxes**. Press **R** and choose **1** Codex, **2** Claude Code, **3** DeepSeek Harness, or **4** another MCP host. Search Codex by title or UUID. Other hosts use their actual session ID and, for a custom MCP binding, the harness name. Review and confirm with **Enter**. Registration keeps existing metadata and does not start the host. Press **W**, then **A** or **D**, then **Y** to allow or deny wake for the selected local Codex mailbox.
- **2 History**. Inspect up to 100 recent messages without fetching or acknowledging them. Page Up and Page Down scroll the body. Timestamps use UTC.
- **3 Device**. Press **I** for the device ID, **B** to pair in a browser, **P** to redeem a one-time code, or **S** to sync. **F5** verifies credentials without fetching mail. Press **N** to rename this device on the relay, **Enter** to review and **Y** to save. Empty names clear the label. Enrollment and peer trust are separate steps.
- **3 → D Discover devices**. On each enrolled device, select the other and press Enter to publish the local public card and send a five-minute request. If waiting, use F5 then Enter after the other device publishes. Compare all eight groups on both screens before pressing M on each. Use Space for mailboxes, T for current tag matches, A for all current and future mailboxes. Enter previews, Backspace edits, Y replaces this device’s sharing scope. Esc cancels before saving. Leave both TUIs open to sync. Automatic wake requires a connected host and separate permission.
- **4 Codex**. Press **M** to preview MCP configuration or **W** to include idle wake. **A** followed by **Y** applies the settings. Reload Codex after saving and separately authorize each mailbox. Automatic turns can use model quota.
- **Tab** changes pages. **F5** refreshes. **Esc** cancels a prompt or returns to Codex configuration status. **Q** exits. Commands and diagnostic output may retain their original language.
