# Worker 管理版 · 个人试用

> Agent Mail 0.3.4-dev.7 · [安装指南](getting-started.md) · [配置样例](../examples/README.md)

部署模板 worker/wrangler.toml 使用 MailAccounts 与 MailQueue 两个 SQLite Durable Object 类。站点注册默认关闭。每个站点只用一种部署工具管理同一个 Worker，避免在不同迁移记录之间切换。

## 使用 cf 维护已有站点

本次发布使用 cf 1.3.0。该版本的 cf deploy 需要 cloudflare.config.ts。保留仓库的 Wrangler 模板，在独立目录使用 cf migrate 生成临时构建配置。个人配置 worker/wrangler.personal.toml 不提交，包含 Worker 名称和自定义域名，不能包含密钥。自定义域名由 Cloudflare 管理 DNS 和证书，无需另建 CNAME。

以下在 PowerShell 7、Node 24 下运行。每次使用新目录，构建只复制五个生产模块。先检查 cf whoami 的目标账户和配置中的域名。检查生成的 worker.domains、两个 SQLite 导出以及 workersDev 和 previewUrls 均符合预期。此处仅用于更新已配置 AGENT_MAIL_OPERATOR 的站点。

~~~powershell
cf whoami
$build = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid()))
Copy-Item worker/wrangler.personal.toml (Join-Path $build.FullName 'wrangler.toml')
Copy-Item worker/index.mjs,worker/portal-page.mjs,worker/password-page.mjs,worker/queue.mjs,worker/relay.mjs $build.FullName
Push-Location $build.FullName
try {
    Set-Content package.json '{"name":"agent-mail-deploy","private":true,"type":"module"}'
    npm install --save-dev --save-exact cf@1.3.0 wrangler@4.177.0
    if ($LASTEXITCODE) { throw '安装构建依赖失败' }
    cf migrate
    if ($LASTEXITCODE) { throw '配置转换失败' }
    Get-Content cloudflare.config.ts
    cf deploy --dry-run
    if ($LASTEXITCODE) { throw '构建失败' }
} finally { Pop-Location }
~~~

确认后在同一个终端执行实际更新。使用刚刚预检的构建，普通代码更新无需重新提供密钥。

~~~powershell
Push-Location $build.FullName
try {
    cf deploy --prebuilt
    if ($LASTEXITCODE) { throw '部署失败' }
    cf workers secrets list --worker agent-mail
} finally { Pop-Location }
~~~

首次使用 cf 发布时可通过 --secrets-file 同时配置密钥，文件必须限制读取权限，禁止把凭据留在构建目录。此次部署的站点密钥由当前 Windows 用户使用 DPAPI 加密保存到本机。换电脑前请将密钥另外保存在密码管理器中。需要代建租户时，在可信的 PowerShell 7 终端将下方示例域名改成实际域名。命令会把密钥放到系统剪贴板，注意剪贴板历史、跨设备同步和屏幕共享。

~~~powershell
$domain = 'mail.example.com'
$keyPath = Join-Path $env:LOCALAPPDATA "AgentMail/operations/$domain.operator.xml"
Import-Clixml -LiteralPath $keyPath | ConvertFrom-SecureString -AsPlainText | Set-Clipboard
~~~

在 HTTPS 首页展开“站点管理员”，粘贴后点“代建新租户”，无需开放注册。保存新租户凭据后清空剪贴板并刷新管理页面。站点密钥不用于客户端配对。

## 本地验证和独立 Wrangler 站点部署

在仓库根目录，使用 fnm 管理 Node 24 和 Wrangler。完整离线联调需额外有 uv、项目 Python 环境与已构建的 Rust EXE。仅使用软件的用户不需要这些工具。

~~~powershell
fnm use 24
$cfg = 'worker/wrangler.toml'
npx wrangler@4.177.0 deploy --config $cfg --dry-run
~~~

本地联调可用 `uv run --locked python -m worker.portal_probe --wrangler $wr --exe (Resolve-Path native/target/release/agent-mail.exe)`，其中 $wr 是 Wrangler 包的 bin/wrangler.js 绝对路径。该探针使用临时身份和本地持久化目录，不提供常驻网页。

要在本地浏览器试用，设置仅供本地使用的 worker/.dev.vars，内容为 AGENT_MAIL_OPERATOR=随机管理密钥。使用密码管理器生成 32 个随机字节的 Base64URL 无填充值（43 字符）。不要复用生产密钥。运行 `npx wrangler@4.177.0 dev --local --config $cfg --ip 127.0.0.1`，在浏览器打开打印出的根地址。Rust 设备配对允许 HTTP 仅用于 127.0.0.1。

准备上线时先复制配置，核对 Cloudflare 账户，选择从未使用的名称。先保留 workers_dev 和 preview_urls 关闭，待配置好管理密钥再开放。下列命令会创建线上资源，可能产生费用。

~~~powershell
$cfg = 'worker/wrangler.personal.toml'
if (Test-Path $cfg) { throw '请复用已有个人配置' }
Copy-Item worker/wrangler.toml $cfg -ErrorAction Stop
# 编辑 $cfg，使用独立的 name
npx wrangler@4.177.0 login
npx wrangler@4.177.0 whoami
npx wrangler@4.177.0 deploy --config $cfg
npx wrangler@4.177.0 secret put AGENT_MAIL_OPERATOR --config $cfg
# 在个人配置中开启 workers_dev 或配置独立 HTTPS 域名，然后再次 deploy
npx wrangler@4.177.0 deploy --config $cfg
~~~

提示时输入管理密钥。禁止将管理密钥放进配置文件或 URL。先配好站点访问控制及限流，再考虑允许注册；若用浏览器登录保护页面，不要让交互挑战拦截 /manage/redeem、/v1/*。仅允许可信运营者托管网页，它能接触页面输入的管理凭据。

## 操作

1. 站点管理员在网页底部输入站点密钥，选择允许或关闭注册。关闭时管理员仍可代建租户，原有租户仍可管理设备。开放期间任何能够访问注册 API 的人均可创建租户。
2. 选择“注册”，设置用户名、可选显示名称和 15–128 个字符的密码。也可明确选择随机管理密钥并立即保存。用户名就是租户 ID，设置后固定。管理员代建时先在注册页填写账户资料，再在底部输入站点密钥并点击代建。没有密码重置或找回流程。
3. 用 [Rust CLI](scoop.md) 生成设备 ID，租户核对后签发绑定该设备和租户的 5 分钟一次性码。新签发会替换同设备旧码。设备通过隐藏输入兑换。Worker 保存凭据摘要，兑换码在同一个事务里消费。终端用 /v1/me 复核身份，在本机保存受保护的凭据。
4. 登录后会自动列出已登记和待兑换设备。新设备兑换完成后点击“刷新设备”。在已登记设备旁点“命名”或“改名”，输入最多 64 个字符并保存，留空可清除。名称允许重复，仍需通过设备 ID 区分设备。租户可以管理自己的所有设备，设备凭据只能修改自身名称。
5. 撤销会清除该设备的名称、取消待兑换码、禁止后续身份验证并请求断开已有订阅。已有本机信任、已投递数据和中继历史不会自动清除。密钥泄露时需同时检查其他端的本地授权。

从 0.3.1 更新时保留原有两个 Durable Object 类和绑定。新版在原账户库中按租户和设备 ID 增加可选名称表，旧设备初始显示未命名。名称是中继可见的管理信息，请不要填入机密。改名不会改变加密身份。

使用独立的站点、租户、设备凭据。服务端看得到设备 ID、租户和路由元数据。客户端另外[验证设备指纹并授权共享范围](scoop.md)，管理页不能解密 Session 的正文。支持 [终端发起、网页确认](onboarding.md) 与一次性码两条路径。

## 试用边界

管理版所有账户请求共用一个 MailAccounts 对象。上限为 128 租户，每租户 32 台设备和 16 个有效码。尚无完整的防滥用、管理审计、租户删除、找回和轮换机制，建议默认关闭公开自注册。消息队列仍受每设备 256 条积压、每租户累计 10000 条记录限制。线上和本地的验证范围见[验收记录](VALIDATION.md)。

## 密码模式

用户名为 3–32 个字符，允许汉字、英文字母、数字及 `._-`，首字符须为汉字、字母或数字。英文不区分大小写，全站唯一。显示名称可以为空或重复，最多 64 个字符。网页登录忽略英文大小写。设备配对、投递和密钥绑定均以注册时的原始拼写为准，手动配对请完整复制用户名。

自选密码在浏览器中规范化为 NFC，以 128 位随机盐、PBKDF2-HMAC-SHA256 和 600000 次迭代派生 256 位管理凭据。注册只上传盐和凭据的 SHA-256 摘要以及用户资料。登录时通过 HTTPS 发送派生凭据，拥有该凭据即可管理租户。通过用户名或 ID 登录共享同一个租户的失败计数，短时间内连续失败 8 次会受到限制。请使用唯一、难猜的长密码。浏览器端派生仍依赖站点脚本可信，数据库泄露时弱密码仍可能被猜中。此机制与设备端到端加密私钥相互独立。

## 浏览器会话

登录成功后，站点通过 `__Host-agent_mail` Cookie 维持当前浏览器的登录，使用 Secure、HttpOnly、SameSite=Strict，最长 7 天。服务器只保留随机会话令牌的摘要、租户 ID 和过期时间，每个租户最多 16 个会话。重新登录会轮换当前会话，退出后立即撤销。其他浏览器的会话独立。共用设备请主动退出。

网页通过同源 POST 恢复会话。普通设备管理操作不再重复发送长期密钥。跨标签页切换账户后，旧页面的设备操作会被拒绝，请刷新并核对身份。站点管理和设备客户端仍使用各自的凭据。本地 HTTP 测试仅在回环地址使用独立 Cookie。此版本使用全新的 MailAccounts 与 MailQueue 对象，不能继续使用 0.3.0 的租户凭据。
