# Agent Mail 安装与设备配对

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

## Windows x64 本地开发包升级

在仓库根目录用 PowerShell 7 运行。第二条命令对已有的用户级 Scoop 安装使用本地升级脚本。首次安装需要 Scoop。

~~~powershell
./scripts/package-scoop.ps1
./dist/scoop/install-scoop.ps1
~~~

升级前关闭旧 TUI，避免同时执行其他 Scoop 操作。脚本要求 shim 指向 current，数据目录链接到 persist。它校验 ZIP 哈希、保留旧版本目录并切换 current，按原状态重启 Manager。已有 MCP 可以继续运行，重新加载宿主后才会使用新版。直接使用 scoop update 时请先停止 Manager 并退出占用程序的宿主，更新后按需重启。

若登录项仍指向工作区构建，用下列命令代替安装命令，在切换版本时迁移已有的匹配项。同版本调用会跳过升级。

~~~powershell
./dist/scoop/upgrade-scoop.ps1 -MigrateLoginFrom (Resolve-Path native/target/release/agent-mail.exe).Path
~~~

备份位于 Scoop 根目录的 persist/agent-mail-backups，可能包含明文邮件、设备密钥和登录项，请妥善保管。切换出错时脚本尝试恢复原版本、快捷方式和 Manager 状态，不覆盖仍有写入的邮箱。失败目录可能保留指向真实数据的 data 联接。手动恢复前先停用相关进程并备份最新数据。

## 从 GitHub 安装

公开 bucket 跟随已验证的 Release。安装后用 `agent-mail --version` 核对。若尚无本文版本的资产，请从源码构建相应平台的包。

~~~powershell
scoop bucket add agent-mail https://github.com/FHYQ-Dong/agent-mail.git
scoop install agent-mail/agent-mail
agent-mail tui
~~~

公开版后续更新前，先等任务完成并退出占用程序的宿主和 TUI，停止运行中的 Manager，再使用 `scoop update agent-mail`。也可以从 [Releases](https://github.com/FHYQ-Dong/agent-mail/releases) 下载对应平台的便携包并核对 SHA256。项目采用 [MIT 许可](../LICENSE)。

## 从 0.3.2 更新

运行 `scoop update agent-mail`，重开 TUI 并重新加载使用 MCP 的宿主。已有设备和邮箱授权无需重新登记。进入 **3 → D** 可以查看同租户的其他设备，或通过 [双端校验码](tui.md#在两台设备间配对) 设置共享范围。设备列表需要更新后的 Worker，旧版 Worker 仍可手动交换指纹。

## 从 0.3.1 更新

使用 `scoop update agent-mail` 保留持久化目录。原设备无需重新登记，关闭旧的 TUI 后再启动新版本。更新自托管 Worker 后，可用网页或以下命令给本机设置名称。

~~~powershell
agent-mail device status
agent-mail device rename "办公室电脑"
~~~

名称最多 64 个字符，可重复，作为管理信息保存在中继。清除时可在网页选择“清空”并保存，或在 TUI **3 → N** 按 Ctrl+U、Enter、Y。设备 ID、指纹、既有授权和消息地址不变。`device name <DEVICE> <LABEL>` 仍然只设置本机对已信任远端设备的备注。

## 从 0.3.0 切换

0.3.1 使用自选用户名作为唯一租户 ID 和消息加密上下文。新版 Worker 使用独立的账户库和队列，旧凭据无法登录。仅用本地邮箱时不必清空数据。跨设备请重新注册，并在各端使用未绑定旧账户的数据目录。无须删除原始对话。

如需保留旧数据，可以用 `agent-mail --data-dir <新目录> device pair` 建立新设备。TUI、MCP 与启动器应使用同一目录。切换前请关闭相关进程，备份旧数据和密钥。普通 Scoop 更新会保留 data 目录。

## Windows x64

已有打包输出时，在项目根目录运行下面的命令。也可将 dist/scoop 中的 install-scoop.ps1、upgrade-scoop.ps1、agent-mail.json 与同版本 ZIP 一起复制到另一台可信设备，在该目录运行 ./install-scoop.ps1。使用 PowerShell 7 和 Scoop，安装脚本会校验 ZIP 并生成临时本地清单。也可使用下述 GitHub bucket。

~~~powershell
./dist/scoop/install-scoop.ps1
agent-mail --version
agent-mail status
agent-mail tui --lang zh-CN
~~~

从源码构建使用 ./scripts/package-scoop.ps1。自动模式通过 vswhere 查找 MSVC x64 工具，缺少时尝试 rustup 的 stable-x86_64-pc-windows-gnu 工具链。指定 -Toolchain msvc 可要求使用 Visual Studio C++ x64 工具、Windows SDK 和匹配的 Rust 工具链。GNU 构建需对应工具链和 GCC。脚本不修改 rustup 默认值。

Windows 发布构建优先使用 MSVC，静态链接 C 运行库。切换同一版本的 GNU 和 MSVC 包时，先退出使用 Agent Mail 的程序，确认持久化的 data 目录已备份。已安装旧包的用户执行 `scoop uninstall agent-mail` 保留持久化数据，切勿附加 `--purge`。再运行新包的 `./dist/scoop/install-scoop.ps1`。此脚本跳过下载缓存和 Scoop 自更新，保留 SHA256 校验。首次安装直接运行上方安装命令即可。

## Linux x86_64 与 ARM64

取得同版压缩包与校验文件后，在两个文件所在目录校验并解压到自己的可写目录。ARM64 请把下方的 x86_64 换成 arm64。Actions 使用 Ubuntu 24.04 原生构建，依赖 glibc、OpenSSL 3 等系统库。自行构建需 Rust、C 编译工具、pkg-config 和 OpenSSL 开发包，在仓库根目录执行 sh scripts/package-linux.sh。

~~~sh
sha256sum -c agent-mail-0.3.4-dev.7-linux-x86_64.tar.gz.sha256
mkdir -p "$HOME/.local/opt/agent-mail"
tar -xzf agent-mail-0.3.4-dev.7-linux-x86_64.tar.gz -C "$HOME/.local/opt/agent-mail"
export PATH="$HOME/.local/opt/agent-mail:$PATH"
agent-mail status
agent-mail tui --lang en
~~~

## macOS Apple Silicon 与 Intel

从同一版 Release 或本地构建目录取得对应的 .tar.gz 与 .tar.gz.sha256。以下命令在原生终端中按 uname -m 选择 arm64 或 x86_64。用 Rosetta 启动的终端可能报告 x86_64。包内两个程序使用临时签名，未使用 Apple Developer ID 或公证。若本机安全策略不允许，核对源码后也可在装有 Rust 与 Xcode 命令行工具的 Mac 上运行 sh scripts/package-macos.sh 自行构建。

~~~sh
file="agent-mail-0.3.4-dev.7-macos-$(uname -m).tar.gz"
shasum -a 256 -c "$file.sha256" &&
  mkdir -p "$HOME/.local/opt/agent-mail" &&
  tar -xzf "$file" -C "$HOME/.local/opt/agent-mail"
export PATH="$HOME/.local/opt/agent-mail:$PATH"
agent-mail --version
agent-mail tui
~~~

默认使用程序旁的 data/agent-mail.sqlite3。Scoop 持久化 data，更新时保留该目录。要自定义位置，在每个命令的子命令前指定相同的 --data-dir 绝对路径。Windows 用当前用户 DPAPI 保护设备密钥与凭据。Linux 主密钥位于 XDG_CONFIG_HOME 下的 agent-mail/storage.key，默认 ~/.config/agent-mail/storage.key，权限 0600。备份时保护好密钥和数据目录，本地数据库含明文。两台设备应分别初始化。

## 本机接入

~~~powershell
agent-mail setup codex
agent-mail setup codex --apply
~~~

第一行预览，第二行写入 MCP。重载后运行 agent-mail tui，在邮箱页按 R 选择本机 Codex 会话，或让各会话通过 register_session 注册标题。用 agent-mail sessions 查看邮箱。希望收到消息自动启动新一轮时按 [唤醒教程](rust-wake.md) 预览 agent-mail setup codex --wake、应用并单独授权。另见 [TUI 快捷键](tui.md) 和 [其他宿主](native-channel.md)。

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
