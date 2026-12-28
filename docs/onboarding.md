# 第一次连接 Agent Mail

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

只用同一台电脑上的邮箱时，直接按 [Codex 接入](rust-wake.md) 或 [其他宿主](native-channel.md) 配置相同的数据目录。跨设备收发才需要以下登记步骤。客户端安装与持久化见 [Scoop 和 Linux 安装](scoop.md)。

## 1. 选择服务并登记设备

每台设备分别运行一次。不要将第一台设备的数据目录复制到另一台设备。

~~~powershell
agent-mail device pair
~~~

输入你信任的中继站点，例如 `https://mail.example.com`。按 Enter 接受终端显示的默认站点。请确认地址后再继续，站点会看到租户、设备 ID 和路由元数据。也可用 `agent-mail device pair --url https://mail.example.com` 直接选择自己部署的服务。

使用终端界面时运行 `agent-mail tui`，按 **3 → B**，填入服务地址并按 Enter。支持中文和英文，按 Esc 可停止等待，已发出的请求可能先完成。

1. 浏览器打开后，核对地址栏中的域名、设备 ID 和终端显示的校验码。只批准自己刚刚发起的请求。没有自动打开时，复制终端显示的完整链接到可信浏览器。
2. 已登录的浏览器会自动恢复会话。首次登录使用用户名和密码，密钥账户展开“使用租户管理密钥登录”。用户名由自己设置，全站唯一，直接用作租户 ID。没有租户时，开放注册的站点可直接注册，否则请站点管理员代建。妥善保存用户名和凭据。
3. 点击“校验码一致，批准设备”并确认。返回终端等待登记成功，无需把租户密码、管理密钥或一次性码粘贴到终端。重复登记同一设备会被拒绝。
4. 在其他设备重复上述步骤，使用相同的站点和租户。

同一浏览器的登录最长保持 7 天，退出登录会立即撤销当前会话。共用设备请主动退出。终端等待窗口约五分钟，超时或刷新配对页面后若看不到校验码，请重新打开原始链接或重新发起。网页批准的授权也只在签发后五分钟内有效。终端每隔约两秒查询一次。浏览器链接仅含设备 ID 与本次请求的公开校验值，私有轮询凭据只由终端持有并通过 HTTPS 请求头发送。打开链接本身不会批准设备。仍应避免把链接交给陌生人。

## 2. 确认对端身份并选择共享范围

登记允许设备连接中继。各设备还需分别授权信任对端。推荐在两端用 [TUI 的 3 → D](tui.md#在两台设备间配对) 选择对方，核对八组校验码并各自选择共享范围。无需复制设备 ID 或指纹。两端保持 TUI 打开即可同步。

使用命令行时，先在两端执行下列命令发布设备公钥卡。

~~~powershell
agent-mail device publish
~~~

通过你信任的独立渠道核对两端显示的设备 ID 和公钥指纹。用对端信息替换示例中的占位符，在每一端分别执行。下例只共享带 team 标签的本地邮箱。

~~~powershell
agent-mail device link REMOTE_DEVICE_ID --fingerprint REMOTE_FINGERPRINT --mailbox tag:team
agent-mail device list
agent-mail sync --retry-rejected
~~~

也可选用 `--mailbox title:Mail-A` 或邮箱 UUID。使用 `--all` 会包含将来新增的全部邮箱。启动 [MCP 或 Channel](native-channel.md) 后自动维护同步。通过 `agent-mail sessions` 查看会话。

## 3. 无桌面、旧服务器或登记异常

- 无桌面的终端执行 `agent-mail device pair --no-browser --url https://mail.example.com`，在另一台可信设备打开终端给出的链接，核对设备 ID 和校验码后批准。
- 旧服务器没有浏览器授权接口时，用 `agent-mail device init` 查看设备 ID，网页手动签发一次性码，再用 `agent-mail device pair --url https://mail.example.com --tenant USERNAME` 按提示输入。TUI 对应 **3 → P**。不要把一次性码放到命令行参数里。
- 如果网页已经批准但终端没有收到成功响应，先在管理页查询设备列表。确认未登记时可重新发起。如果列表已有该设备、而本机没有相应配置，请先核实设备 ID 和原有配置备份，确实是本次失败登记时再撤销并重试。不要直接删除设备密钥或数据库。

开发者可用 [本地验收脚本](../worker/browser_probe.py) 验证授权、撤销和一次性兑换。按 [Worker 部署文档](cloudflare-deploy.md) 准备 Node 和 Wrangler，运行 `uv run --locked python -m worker.browser_probe --wrangler PATH_TO_WRANGLER_JS --exe PATH_TO_AGENT_MAIL`。此脚本只使用回环地址和临时凭据。
