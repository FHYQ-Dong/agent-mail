# Agent Mail 安装与设备配对

> Agent Mail 0.3.6 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

<a id="bucket"></a>

## Windows x64 安装

**已安装 Scoop** 时使用项目的公开 bucket。已添加 bucket 时跳过第一行。安装的是[清单](../bucket/agent-mail.json)中已发布的版本。

~~~powershell
scoop bucket add agent-mail https://github.com/FHYQ-Dong/agent-mail.git
scoop install agent-mail/agent-mail
agent-mail --version
~~~

显示 `agent-mail 0.3.6` 后运行 `agent-mail setup --auto`，再[重载客户端](getting-started.md#reload)。只接入一个客户端时按 [Codex](getting-started.md#codex)、[Claude Code](getting-started.md#cc) 或 [DSH](getting-started.md#dsh) 的说明操作。在线唤醒可能消耗模型额度。

希望自选目录时使用[自解压安装程序](getting-started.md#selfextract)。双击 EXE，选择目录并点击 **安装并配置** 即可。只解压文件时用[便携 ZIP](getting-started.md#portable)。同一台电脑建议固定一种安装方式，避免不同的客户端连接到不同数据库。

<a id="upgrade"></a>

## 升级与数据备份

升级前用 `agent-mail status` 确认数据目录。备份整个 `data` 和宿主设置，保护好其中的邮件、设备密钥和凭据。等当前任务完成后关闭使用 Agent Mail 的客户端和 TUI。若 `agent-mail manager status` 显示正在运行，先执行 `agent-mail manager stop`，升级后再用 `agent-mail manager start` 恢复。

- **Scoop** 使用 `scoop update agent-mail`。Scoop 持久化 `data`，无需重新登记已有邮箱。若公开清单版本仍低于目标版本，请等 bucket 更新。不要在 Scoop 管理的目录里运行自解压安装。
- **图形安装** 使用新版自解压 EXE 并选中原安装目录。安装器替换程序和插件，保留 `data`，然后重新检测客户端。配置未完成时可展开详细信息并重试。
- **便携 ZIP** 先核对 SHA256，再更新原目录中的两个程序、插件和许可文件。保留原有数据目录。

用 `agent-mail --version` 和 `agent-mail status` 核对版本与数据路径。未加入 PATH 的用户在安装目录使用 `./agent-mail.exe` 代替 `agent-mail`。

**从旧版白名单升级到 0.3.6** 时，在重载前执行 `agent-mail wake default`。旧名单内的 UUID 保持明确允许，名单外的在线会话在 `online` 策略下也可能被唤醒。只允许名单内的会话时运行 `agent-mail wake default manual`。需要自动通知的 CC、DSH 邮箱也要单独允许。修改后旧接收端无法读取新格式。

此前只安装了程序时，先[接入客户端](getting-started.md#auto)。已接入的用户直接重开客户端。VS Code 要在每个窗口执行 `Developer: Reload Window`。

<a id="build"></a>

## 开发者构建 Windows 包

在含有本文和 `scripts/selfextract` 的源码仓库根目录，用 PowerShell 7 运行以下命令。需要 Rust、Windows C++ 构建工具和 .NET Framework 4.8。打包不会安装程序或改动用户配置。

~~~powershell
./scripts/package-scoop.ps1
~~~

一次构建会生成两种独立的 Windows 产物。

| 文件 | 用途 |
|---|---|
| `dist/windows/agent-mail-0.3.6-windows-x64-selfextract.exe` | 图形安装，内嵌同版 ZIP，运行时不依赖 Scoop、PowerShell 或 Python |
| `dist/scoop/agent-mail-0.3.6-windows-x64.zip` | 便携版，供 Scoop 分发 |

已有匹配的 ZIP 和本地清单时，运行 `./scripts/package-selfextract.ps1` 即可单独生成安装器。它会检查 ZIP 的 SHA256，用 Windows .NET Framework 的 C# 编译器生成单文件 EXE。安装器以当前用户身份运行，不请求提权。自动配置和冲突处理复用 Rust 客户端的 `setup --auto`。

以下命令在临时用户目录中测试安装、配置、重试和升级回滚，跳过写入用户 PATH。需要生成窗口预览时，可在桌面处于解锁状态时附加 `-Screenshots dist/installer-preview`。

~~~powershell
./scripts/test-selfextract.ps1 -Installer dist/windows/agent-mail-0.3.6-windows-x64-selfextract.exe
~~~

Windows 客户端构建优先使用 MSVC x64 和 Windows SDK。缺少时脚本尝试 `stable-x86_64-pc-windows-gnu` 和 GCC。指定 `-Toolchain msvc` 可要求使用 MSVC。脚本不切换默认 Rust 工具链。

## 从 0.3.2 更新

先按[原地升级](#upgrade)更新并在重载前核对旧白名单。已有设备和邮箱无需重新登记。进入 **3 → D** 可以查看同租户的其他设备，或通过 [双端校验码](tui.md#在两台设备间配对) 设置共享范围。设备列表需要更新后的 Worker，旧版 Worker 仍可手动交换指纹。

## 从 0.3.1 更新

先按[原地升级](#upgrade)更新并在重载前核对旧白名单。原设备无需重新登记。更新自托管 Worker 后，可用网页或以下命令给本机设置名称。

~~~powershell
agent-mail device status
agent-mail device rename "办公室电脑"
~~~

名称最多 64 个字符，可重复，作为管理信息保存在中继。清除时可在网页选择“清空”并保存，或在 TUI **3 → N** 按 Ctrl+U、Enter、Y。设备 ID、指纹、既有授权和消息地址不变。`device name <DEVICE> <LABEL>` 仍然只设置本机对已信任远端设备的备注。

## 从 0.3.0 切换

0.3.1 使用自选用户名作为唯一租户 ID 和消息加密上下文。新版 Worker 使用独立的账户库和队列，旧凭据无法登录。仅用本地邮箱时不必清空数据。跨设备请重新注册，并在各端使用未绑定旧账户的数据目录。无须删除原始对话。

如需保留旧数据，可以用 `agent-mail --data-dir <新目录> device pair` 建立新设备。TUI、MCP 与启动器应使用同一目录。切换前请关闭相关进程，备份旧数据和密钥。普通 Scoop 更新会保留 data 目录。

<a id="linux"></a>
## Linux x86_64 与 ARM64

取得同版压缩包与校验文件后，在两个文件所在目录校验并解压到自己的可写目录。ARM64 请把下方的 x86_64 换成 arm64。Actions 使用 Ubuntu 24.04 原生构建，依赖 glibc、OpenSSL 3 等系统库。自行构建需 Rust、C 编译工具、pkg-config 和 OpenSSL 开发包，在仓库根目录执行 sh scripts/package-linux.sh。

~~~sh
sha256sum -c agent-mail-0.3.6-linux-x86_64.tar.gz.sha256
mkdir -p "$HOME/.local/opt/agent-mail"
tar -xzf agent-mail-0.3.6-linux-x86_64.tar.gz -C "$HOME/.local/opt/agent-mail"
export PATH="$HOME/.local/opt/agent-mail:$PATH"
agent-mail --version
~~~

显示 `agent-mail 0.3.6` 后继续[一键接入](getting-started.md#auto)。PATH 设置只影响当前终端。

<a id="macos"></a>
## macOS Apple Silicon 与 Intel

从同一版 Release 或本地构建目录取得对应的 .tar.gz 与 .tar.gz.sha256。以下命令在原生终端中按 uname -m 选择 arm64 或 x86_64。用 Rosetta 启动的终端可能报告 x86_64。包内两个程序使用临时签名，未使用 Apple Developer ID 或公证。若本机安全策略不允许，核对源码后也可在装有 Rust 与 Xcode 命令行工具的 Mac 上运行 sh scripts/package-macos.sh 自行构建。

~~~sh
file="agent-mail-0.3.6-macos-$(uname -m).tar.gz"
shasum -a 256 -c "$file.sha256" &&
  mkdir -p "$HOME/.local/opt/agent-mail" &&
  tar -xzf "$file" -C "$HOME/.local/opt/agent-mail"
export PATH="$HOME/.local/opt/agent-mail:$PATH"
agent-mail --version
~~~

显示 `agent-mail 0.3.6` 后继续[一键接入](getting-started.md#auto)。PATH 设置只影响当前终端。

默认使用程序旁的 data/agent-mail.sqlite3。Scoop 持久化 data，更新时保留该目录。要自定义位置，在每个命令的子命令前指定相同的 --data-dir 绝对路径。Windows 用当前用户 DPAPI 保护设备密钥与凭据。Linux 主密钥位于 XDG_CONFIG_HOME 下的 agent-mail/storage.key，默认 ~/.config/agent-mail/storage.key，权限 0600。备份时保护好密钥和数据目录，本地数据库含明文。两台设备应分别初始化。

## 本机接入

已完成自动接入时，直接[重载客户端](getting-started.md#reload)并[测试收发](getting-started.md#test)。只接入其中一种客户端时，选择 [Codex](getting-started.md#codex)、[Claude Code](getting-started.md#cc) 或 [DSH](getting-started.md#dsh)。日常管理运行 `agent-mail tui`，按键见 [TUI 手册](tui.md)。

## 跨设备

优先使用 [浏览器确认](onboarding.md)。以下保留手动兑换码方式。

部署 [管理版 Worker](cloudflare-deploy.md)，先在网页创建租户。两端分别执行下列命令。用 init 输出的设备 ID 在网页签发一次性码，在 pair 提示时输入，替换示例地址和用户名。手动配对时使用注册时的原始大小写。

~~~powershell
agent-mail device init
agent-mail device pair --url https://mail.example.com --tenant USERNAME
agent-mail device publish
~~~

publish 发布设备公钥卡。通过独立可信渠道交换并核对各自输出的设备 ID 和指纹。两端分别使用对方的 ID 和指纹，本端用 --mailbox 选择愿意共享的本地邮箱。下例共享已注册的 Mail-A，对端需要换为该端的标题。也可用 tag:team 或邮箱 UUID，--all 会包含将来新增的邮箱。

~~~powershell
agent-mail device link REMOTE_ID --fingerprint REMOTE_FINGERPRINT --mailbox title:Mail-A
agent-mail device list
agent-mail sync --retry-rejected
~~~

不经中继交换公钥时用 device export-device card.json，再在对端用 device pair-device card.json 加相同的指纹和共享选项。网页撤销设备后，在对端也运行 agent-mail device revoke-device REMOTE_ID 撤销本地信任。

MCP 或 Channel 在线时自动同步。没有客户端时可单独运行 agent-mail sync 或 agent-mail sync --watch。全局暂停和恢复使用 agent-mail sync --pause 与 agent-mail sync --resume。配对前到达的信封可能被隔离，完成配对后用 sync --retry-rejected 按当前授权重新验证。未通过的密文保留。查看本机消息用 agent-mail log --mailbox title:Mail-A --follow。不要同时运行 Python 和 Rust 同步器消费同一设备队列。
