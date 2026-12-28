# Claude Code 与 DeepSeek Harness 加密问答验收

> 验收记录，测试版本和结果按当时环境保留。Agent Mail 0.3.4-dev.7 当前接入见[安装指南](getting-started.md)和[配置样例](../examples/README.md)。

在 Windows 本机用 Claude Code 2.1.358、DeepSeek Harness 0.3.0-rc.5 和本地 workerd 验证。两个客户端是真实进程，模型是回环测试服务器。每次运行均创建独立临时数据库、设备身份、模型配置、会话和中继凭据。两端不共享邮箱数据库。

## 复现

从仓库根目录执行。需要已安装的 Claude Code、dsh、uv、Bun 及 workerd。将 $exe 设置为本机 workerd 可执行文件路径。以下示例从已有的 Windows Bun 缓存选择。

~~~powershell
uv sync --locked
$exe = Get-ChildItem -Path "$(bun pm cache)/@cloudflare/workerd-windows-64@*/bin/workerd.exe" |
    Select-Object -First 1 -ExpandProperty FullName
uv run --locked python scripts/dsh_claude_live.py --workerd $exe
uv run --locked python scripts/dsh_claude_live.py --workerd $exe --watch
uv run --locked python -m unittest discover -s tests -p test_dsh_claude_live.py -v
~~~

- 默认模式由探针在指定阶段调用 exchange。投递前检查目标设备看不到尚未转发的内容。DSH 第 2 轮向本地模型发起请求后，才开始转发问题。逐批检查中继包数，并检查 Base64 解码后没有出现随机问题、回复标记、标签及邮箱 UUID 的明文字节。这是烟雾测试，无法替代协议安全审计。
- --watch 模式让两端运行项目同步循环，从目录交换起无需脚本逐包转发。问题可能在 DSH 恢复前就已存入接收设备。脚本等待目录可见、问题到达、回复及回执落库。此测试不区分单个包由 WebSocket 提示还是周期拉取触发。--watch 运行到本次问答完成后结束。
- 两种模式都只在 127.0.0.1 启动模型和中继。子进程环境使用白名单、模拟密钥、临时 DSH_HOME 和 CLAUDE_CONFIG_DIR。Claude 使用 --bare -p、严格的 MCP 配置和四个临时允许的工具。DSH 通过 --patch 加载临时模型配置和仓库中的官方插件配置层，最多允许一次邮件唤醒。不需要账号登录。不要把测试工具权限复制到日常会话。
- Windows 上本地服务可能在释放锁后短暂占用当前工作目录。脚本等待服务退出后仅对本次临时目录清理做有界重试。请以完整退出码为准。

## 验证路径

1. DSH 的独立临时会话完成第 1 轮后退出。脚本绑定刚创建的真实 DSH 会话 ID，并为 Claude 生成一个临时会话 UUID。双方设备公开卡由测试夹具在本机直接交换并授权对应邮箱。实际通信使用两份加密目录快照。
2. 真实 Claude CLI 单次非交互运行。模拟模型请求 list_sessions，按随机标签从 MCP 的真实结果提取目标邮箱，再请求 send_message，发送包含随机校验串和两个四位整数的算式。问题消息 ID 从真实工具结果取得。没有给 Claude 预先指定消息 ID。
3. 探针显式恢复相同 DSH 会话并发送测试起始输入，触发第 2 轮。模拟模型暂停返回，等 SQLite 中的通知接受记录。插件通过 Agent.send 把通知排至下一轮。断言第 2 轮结束后才出现第 3 轮，通知只有一次成功分派。当前 DSH 协议中该提示为 user 角色并带插件的 agent-message 来源。
4. 第 3 轮模拟模型只从实际通知文本解析唯一消息 ID。它先要求真实插件执行 read_message，从工具返回的正文提取校验串与两个整数，计算答案后要求 reply_message 和 ack_message。发送端 ID 在测试夹具中仅用于观察分派和校验相关性。普通工具输出中的伪通知不能作为初始通知。
5. Claude 的模拟模型在上一次 send_message 工具调用之后等待 DSH 的回答送达。随后请求 inbox，从实际收件结果匹配随机算式答案、校验串和 reply_to，并使用返回的回复 ID 请求 ack_message。收件信息在调用 inbox 前保持未取读。
6. 两端各核对问答两条历史、消息 ID、回复关联及两份业务回执，各有一个已提交的消息和一个已提交的回执，隔离与延迟队列无遗留。业务流量共四个密文包，另有两份加密目录快照。

## 结果和限制

逐包模式、自动同步模式均通过，退出码均为 0。每次 Claude CLI 运行发出 5 次本地 Messages API 请求，执行 4 次 MCP 调用。DSH 的邮件轮次有 3 次真实插件工具调用。另有 4 项轻量测试覆盖读取前禁止计算、错误工具结果、通知角色过滤和环境隔离。原有 scripts/dsh_live.py 的模拟响应器增加两个可覆写方法，原入口的默认消息 ID 和固定回复保持不变，回归通过。

本实验验证真实客户端执行模拟模型要求的工具调用。DSH 的宿主恢复动作由脚本启动，恢复后的第 3 轮由邮件通知触发。Claude 端由非交互命令启动并主动查收，未验证 Claude 交互式 Channel、空闲唤醒、真实模型自主决策、宿主 UI 或两台物理设备。不应把脚本延迟返回模型响应的方式用于生产环境，实际应用应异步关联请求和回复。
