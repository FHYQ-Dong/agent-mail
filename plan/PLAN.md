# Agent Mail 通用通信方案

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
2026-12-25 设计快照。运行说明见 [README](../README.md)，实测范围见 [验证记录](../docs/VALIDATION.md)。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
## 责任边界

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
```mermaid

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
flowchart LR

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  subgraph A[设备 A]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
    C[Codex MCP] --> L[本地邮箱与事件服务]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
    H[Claude Code Channel] --> L

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
    D[DeepSeek 插件] --> L

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
    L --> DB[(本地 SQLite)]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
    L --> K[设备密钥与同步]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  end

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  K <-->|密文和游标| W[共享 Worker]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  W --> T[按租户分开的 Durable Object]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  T <-->|密文和游标| B[设备 B]

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
```

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
同机消息先走本地数据库，不依赖网络。当前已实现本地共享 MCP、SQLite、启动器和部分 Codex 适配。Channel、DSH 插件、设备密钥、云中继均为计划。MCP 是工具入口之一。WebSocket、HTTP 或进程内插件不必模拟 Codex 的工具调用。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
| 层 | 持有的状态 | 不应获得的权限 |

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
|---|---|---|

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
| Harness 适配器 | 当前会话绑定、能力、忙闲状态、UI 定位 | 其他会话的控制权和设备私钥 |

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
| 本地服务 | 明文邮箱、索引、去重、投递租约、策略 | 自动扩大宿主授权 |

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
| 同步客户端 | 可信设备目录、密钥引用、密文发件箱与游标 | 代表用户审批工具调用 |

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
| 云中继 | 租户、设备队列、密文、流量限额 | 解密正文、控制宿主或调用模型 |

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
## 身份与发现

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
- 本机用 harness 和原生 session ID 绑定邮箱。Codex 沿用历史 UUID，其他宿主使用带命名空间的字符串。绑定进程只服务一个会话。切换会话时退出旧进程并重新绑定。客户端复用同一 MCP 连接承载多个会话时必须逐请求验证上下文，无法确定时拒绝投递。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
- 云端把租户、设备、邮箱、一次在线实例分开。设备产生随机设备 ID，每个邮箱有独立稳定 ID。在线实例只持有可过期的投递权，重启后更新代次，旧实例不得确认新租约。原生 session ID 和本地工作目录不出设备。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
- 设备目录在端侧验签并解密。索引支持名称、项目、标签、设备和宿主筛选。重名返回候选，未唯一解析时不自动发送。回信用已验证的原始邮箱和 reply_to，避免名称改变后串信。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
- 能力逐项公布并带有效期。至少区分 pull、push、wake_idle、defer_busy、resume_closed、inline_ui。缺少声明视为未知。只支持拉取的接收端仍能收信。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
## 建议的端侧消息 v1

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
以下内容位于加密载荷内。示例字段未全部进入现有 MCP。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
```json

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
{

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "v": 1, "id": "message-uuid", "from": "mailbox-a", "to": "mailbox-b",

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "conversation": "discussion-uuid", "reply_to": null,

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "kind": "question", "body": "请检查仿真结果",

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "action": "analyze", "reply": "required",

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "wake": "if_idle", "schedule": "next_turn",

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
  "expires_at": "2026-12-27T00:00:00Z"

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
}

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
```

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
action 独立于 reply。wake 控制是否可以启动一轮，schedule 控制忙碌时何时交付。默认忙时等下一轮，禁止自动打断和恢复已关闭会话。若宿主只能插入当前任务，适配器先在本地排队。宿主可以拒绝或降低请求等级，并告知实际采用的策略。跨用户和外部事件初始只显示，自动唤醒按来源授权。回复深度、速率、费用预算和停止条件由接收端控制，自动回执不得再触发回执。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
## 可靠性

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
1. 本地写入按发送邮箱和 request_id 幂等。跨设备版本应在同一事务写入消息和发件箱。每个目标设备对应一个稳定的投递 ID，遇到未知结果重试原密文。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
2. 远端在持久化后返回排队凭据。推送仅提醒拉取，重连按设备游标补收。接收端将验签解密后的内容、去重记录和游标原子写入，之后才确认设备收件。过期、撤销和不能解密要有独立状态。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
3. 以 message_id 去重，先显示后按策略领取唤醒租约。宿主注入确认、正文取读、处理确认、业务回复分别记录。多封通知可合并为一轮，沉默也可能完成。RPC 超时可能重复启动任务，不能承诺精确一次执行。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
4. 当前卡片锚点、原生注入和 turn ID 是适配器细节。后续将展示锚点迁往适配器表，本地事件订阅使用单调游标，避免每五秒重读所有历史。MCP 工具和宿主控制接口应分权。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
## 路线与验收

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。


> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
1. 已完成本地通用身份第一步。用两个独立 stdio 进程、相同非 UUID 的会话名验证互发、回复和身份隔离。尚属可信本机场景。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
2. 先实现设备端事件订阅和权限分离，用 [Claude Code](../docs/harnesses/claude-code.md) 自定义 Channel 与 [Codex](../docs/harnesses/codex.md) MCP 做真机闭环。Claude 准入不可用时可优先试 [DeepSeek Harness](../docs/harnesses/deepseek.md) Web 插件。对照验证空闲、忙碌、切换、重启、静默和重复投递。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
3. 完成 [云中继安全设计](E2EE.md) 的设备配对与离线验收。先在本地模拟两个租户和恶意中继，再考虑部署。不要把当前 loopback MCP 直接暴露到公网。

> 以下保留设计快照。最新原型、已验证范围和差异见 [同步说明](../docs/sync.md) 与 [宿主验收](../docs/VALIDATION.md)。
