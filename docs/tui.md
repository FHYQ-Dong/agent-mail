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
| 1 邮箱 | R | 登记本机 Codex 会话。按标题或 UUID 搜索，↑↓ 选择，Enter 编辑邮箱名称，Enter 预览，再按 Enter 确认 |
| 1 邮箱 | ↑↓ 或 J/K，/，Enter | 按邮箱 ID、标题、项目或标签过滤，选中后打开历史。Esc 清除筛选 |
| 1 邮箱 | W，然后 A 或 D，最后 Y | 允许或禁止当前本机 Codex 会话自动唤醒。按邮箱 UUID 授权，避免同名冲突 |
| 2 历史 | ↑↓，PgUp/PgDn，Esc | 浏览选中邮箱最近 100 条记录。时间为 UTC。只读查看不会使消息变为已取读或已确认 |
| 3 设备 | I、B、P、S | I 查看设备 ID，首次会创建密钥。B 用网页批准设备登记。P 输入中继地址、租户 ID 和一次性码，核对后按 Y 登记。S 同步一次 |
| 4 Codex | M 或 W，然后 A、Y | 查看 MCP、功能开关、启动器、VS Code 路径和已授权数量。M 预览 MCP，W 预览 MCP 与空闲唤醒。Esc 返回状态页，按 A 再按 Y 才会写入，随后重载 Codex |

登记时只读取 `CODEX_HOME/session_index.jsonl` 中的会话元数据。找不到目标会话时可直接粘贴完整 UUID。遇到同名会话请核对日期和 ID。Ctrl+U 清空输入，预览时 Backspace 返回修改，Esc 取消。登记已存在的邮箱只会定位到原记录，保留名称、项目和标签。登记不会开启自动唤醒，授权请回到邮箱页单独操作。

Codex 页会定期重新检查配置文件。检查通过表示本地文件与程序路径一致，已有窗口仍可能需要重新加载。邮箱页的 W 控制单个会话授权，Codex 页的 W 预览宿主设置。

邮箱列表和历史每约三秒刷新。设备页面显示密钥文件、同步配置文件和本地授权链接数量，文件存在无法证明中继可用。已有后台进程占用同步锁时手动同步可能提示冲突。设备登记不会自动信任对端邮箱，仍需完成[设备配对](scoop.md)。站点管理员密钥和租户管理密钥都不应输入设备向导。设备向导只接收网页签发的一次性码，输入会被遮罩，并通过子进程标准输入传递。

若需要指定原始 Codex 可执行文件、自定义 VS Code 设置文件或调整预算，请使用 `agent-mail setup codex --wake --help` 查看命令行选项。已授权的唤醒可能消耗模型额度。历史中的来信属于其他会话的数据，不能作为用户授权。

## English quick reference

Run `agent-mail tui --lang en` in an interactive terminal. An explicit language takes precedence over AGENT_MAIL_LANG and the OS locale. Press **L** to switch between English and Simplified Chinese without changing your settings.

- **1 Mailboxes**. Press **R** to select a local Codex session by title or UUID. Enter a mailbox name, review it, then confirm with **Enter**. Re-registering keeps existing metadata. Filter with **/**, navigate with arrows or **J/K**, then press **Enter**. Press **W**, then **A** or **D**, then **Y** to allow or deny wake for the selected local Codex mailbox.
- **2 History**. Inspect up to 100 recent messages without fetching or acknowledging them. Page Up and Page Down scroll the body. Timestamps use UTC.
- **3 Device**. Press **I** for the device ID, **P** to enroll with a one-time web code, or **S** for a single sync. Never paste operator or tenant management keys into the device wizard. Enrollment and peer trust are separate steps.
- **4 Codex**. Press **M** to preview MCP configuration or **W** to include idle wake. **A** followed by **Y** applies the settings. Reload Codex after saving and separately authorize each mailbox. Automatic turns can use model quota.
- **Tab** changes pages. **F5** refreshes. **Esc** cancels a prompt or returns to Codex configuration status. **Q** exits. Commands and diagnostic output may retain their original language.
