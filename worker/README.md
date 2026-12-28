# Agent Mail Worker

配套客户端为 `0.3.4-dev.7`。部署使用同一提交中的 Worker 代码，保留原有 Durable Object 迁移标识。客户端配置见[安装指南](../docs/getting-started.md#sync)。

唯一部署入口为 [wrangler.toml](wrangler.toml)。[部署和管理说明](../docs/cloudflare-deploy.md) 包含本地预览、上线、注册开关、一次性码和撤销。[设备配对](../docs/scoop.md) 由两个端点自行确认公钥指纹。

index.mjs 提供管理页、MailAccounts 和租户路由，queue.mjs 中的队列以 MailQueue 导出。用户名是唯一的租户 ID。fixture.mjs 仅供旧协议测试和 Docker 实验使用，勿用于部署。管理页不接收客户端私钥。

本地联调使用 python -m worker.portal_probe，参数见部署说明。网页逻辑和队列的单元测试在项目根目录运行 bun test worker/portal-page.test.mjs worker/relay.test.mjs。
