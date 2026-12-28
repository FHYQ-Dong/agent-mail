# 加密设备同步原型

> Python 兼容实现与实验记录。下文的进程参数不适用于 Rust 接收端。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

> Python 历史实现与本地测试。新安装使用 [Rust 指南](scoop.md) 和 [管理版 Worker](cloudflare-deploy.md)。

当前可在本机以两个独立数据库验证。Worker 尚未公开部署。接入线上前需评审访问控制、密钥生命周期、客户端故障恢复和存储上限。不要暴露本机 MCP 或复制明文 SQLite 到共享盘。


## 先复现

从项目根目录运行 uv sync --locked。以下命令使用临时目录、随机凭据和隔离数据库。Bun 版使用与 Worker 共用的队列代码。workerd 版运行实际 Worker 模块和 SQLite Durable Object。设置 $exe 为本机已有的 workerd 可执行文件绝对路径。

```powershell
uv run --locked python -m scripts.device_live
uv run --locked python -m scripts.device_live --workerd $exe
uv run --locked python -m worker.e2e
uv run --locked python -m worker.e2e --workerd $exe
uv run --locked python scripts/claude_live.py --workerd $exe
```

最后一条要求安装 Codex CLI 和 Claude Code，使用本机模拟模型。运行过程创建两个独立的设备身份和数据库，问题、回复、两个处理确认分别加密，经本机 workerd 传输。同步前先检查另一台设备没有收到对应内容。没有启用 Claude 交互式 Channel，不验证自主决策或公网质量。

## 按设备配对

两端分别初始化并注册同一租户下的独立中继凭据。使用各自的绝对数据库路径。下例在 A 端运行，B 端互换 A 和 B 文件名，使用自己的本机邮箱和对方指纹。仅交换公开卡，通过另外的可信途径逐字核对完整指纹。不要交换密钥文件、令牌或数据库。

~~~powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
uv run --locked agent-mail-sync $db --tenant personal init
uv run --locked agent-mail-sync $db --tenant personal export-device ./A.json
# 两端交换卡之后
uv run --locked agent-mail-sync $db --tenant personal pair-device ./B.json --fingerprint $verifiedB --mailbox $localBox
uv run --locked agent-mail-sync $db --tenant personal devices
~~~

- 可重复给出 --mailbox。用 --all 替换全部 --mailbox 参数会授权所有当前和未来本机邮箱。两端分别授权后再启动[自动同步](daemon.md)或手动同步。重新配对可修改范围。两端都需要支持目录协议。配对前已经收到的包可能进入隔离区，核对后用 retry-rejected 重试。
- 每个授权邮箱可向对方共享的任何邮箱投递。手工授权和单独拒绝优先于目录。通过 list_sessions 查找名称或标签，同名时结合 remote:设备标识和邮箱 UUID 选择。目录仅包含邮箱 UUID、标题和标签，不转发其他设备导入的会话、原生线程 ID 或项目路径。标题和标签会对配对设备可见，视为外部输入。
- 快照沿用正文的加密和签名，每次变化或约三天重发一次，包有效期七天。接收端拒绝旧版本覆盖新版本。已导入授权不会随包过期而消失。单份目录最多 256 项、90000 字节紧凑 UTF-8 JSON。devices 输出 enabled 为 1 表示启用，0 表示撤销，-1 表示目录无效或超限而暂停，缩小范围后重新配对。
- 本地执行 uv run --locked agent-mail-sync $db --tenant personal revoke-device $device 会同时停用对该设备的手工授权，取消未提交的待发项，保留历史。对端不会自动删除旧目录。双方应分别撤销并在中继移除凭据。已提交的消息无法撤回。更换设备或恢复旧库后需核对身份及目录版本。

## 按邮箱配对与运行

每台设备使用自己的数据库和密钥。下列命令以 A 为例。此前需在该数据库中用 register_session 注册本机邮箱。将示例中的邮箱标识、文件和地址替换为实际值。只给你信任且允许向该邮箱投递的对象配对，来信会进入已有的唤醒策略。第一次使用先备份旧库，确保配置目录为本机用户私有。

```powershell
$db = Join-Path $HOME 'agent-mail.sqlite3'
$box = '本机邮箱的 UUID'
uv run --locked agent-mail-sync $db --tenant personal init
uv run --locked agent-mail-sync $db --tenant personal export $box .\A-public.json
```

init 创建受 Windows 当前用户 DPAPI 保护的设备密钥文件，默认位置为数据库路径追加 .device。重复运行会加载已有密钥。一个数据库只绑定一个设备和租户，不能用另一份密钥替换。非 Windows 仅可使用内存密钥跑测试。导出的配对卡包含租户、邮箱 ID 和两把公钥，仍有身份隐私，请私下交换。导出不会覆盖同名文件。

在 B 端也执行上述步骤，使用相同租户和不同邮箱。通过可信的独立渠道核对 B 导出时显示的完整 64 位十六进制指纹。不要把从未验证的中继下载的文件与同一中继给出的指纹当成信任依据。

```powershell
uv run --locked agent-mail-sync $db --tenant personal pair $box .\B-public.json --fingerprint $verifiedFingerprint --alias '工作站审查'
```

B 端对 A 的卡片执行对应操作。每次只授权一对邮箱。通过 list_sessions 检索本地别名，核对 mailbox_id，沿用 send_message、reply_message、read_message 和 ack_message。无需把原生会话 ID、密钥或中继凭据给模型。

设备还需向 [Worker](../worker/README.md) 管理者登记 init 显示的 device 和同一 tenant，并各自获得独立的 Bearer 凭据。服务端的设备登记与本地邮箱配对相互独立。将 AGENT_MAIL_TOKEN 仅注入独立同步进程，避免让启动模型的 shell 继承。仅允许 HTTPS 或本机 127.0.0.1、::1 回环 HTTP。以下使用本机中继示例地址。

```powershell
uv run --locked agent-mail-sync $db --tenant personal sync http://127.0.0.1:8787 --watch
```

省略 --watch 只处理一批，最多发 32 个包和收 32 个包。持续模式使用 WebSocket 提示和 HTTP 补收，独立于本地 MCP 生命周期。不要和自动同步同时运行。启用前确认模型用量和唤醒设置。

未通过验签、授权、到期或关联校验的密文先存本地 sync_rejected，再向中继确认传输。双方配对完成后可以手动复查积压。已过期或受损的包仍然留在隔离区。

```powershell
uv run --locked agent-mail-sync $db --tenant personal retry-rejected
uv run --locked agent-mail-sync $db --tenant personal revoke $box $remoteMailbox
```

撤销为本地操作，阻止这对邮箱的新投递并取消仍在本地排队的待发项。历史消息与本地别名保留。不能撤回已发、在途或已解密的数据。移除设备还需在中继停用凭据，并通知各对端撤销本地配对。重新批准同一配对后，仍在有效期内的历史隔离包可以被重新接受。无自动换钥或目录撤销同步。

## 安全边界

- 设备独立生成 X25519 和 Ed25519 密钥。设备标识为两把公钥带协议域的 SHA-256 前 16 字节。配对指纹覆盖完整配对卡，按邮箱固定公钥。采用 [cryptography HPKE](https://cryptography.io/en/latest/hazmat/primitives/hpke/) 的 X25519、HKDF-SHA256、AES-256-GCM 基础模式，并用 [Ed25519](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/) 签名路由上下文与密文。不同于设计稿的 HPKE Auth 模式。先根据已配对设备验签，再解密并校验具体邮箱授权。此应用层组合未经过独立安全审计。
- 租户、发收设备和投递 UUID 绑定到协议上下文。正文、消息 ID、邮箱 ID、回复关系、业务确认及有效期放入密文。本地别名和原生会话 ID 不上传。Worker 可观察连接地址、租户、设备、时间、流量和包长度，可拒绝、延迟或丢弃数据。模型服务商仍能看到读入上下文的内容。
- 消息与待发记录同事务写入。首次封装生成独立投递 UUID 并持久化密文，未知网络结果重发同一包。入站消息和去重记录在同一事务内提交，再发 DELETE。业务处理确认独立加密回传。远端已读时间只在处理确认到达时补记，不能据此获取实际取读时间。回复和确认可能分批到达。
- 远端正文上限 16 KiB UTF-8，最终还受中继 128 KiB Base64 包限制。有效期从首次封装起 7 天。端侧检查过期，中继暂不自动清理。每设备最多 256 个待收包，每租户 10000 条含去重记录。正式部署前需加去重保留策略、限流和密钥轮换。
- [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 保护磁盘上的私钥，不保护同一用户权限下的恶意程序。密钥丢失后没有恢复机制。数据库和事件日志仍为明文。长期私钥泄露可能暴露历史密文，未实现持续前向保密或入侵后恢复。
