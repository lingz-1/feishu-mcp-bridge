# ChatGPT 普通聊天直连飞书（实验性单用户 OAuth，无额外模型 API）

前置验证：飞书企业账号用户 OAuth 已成功，`python -m scripts.user_read_smoke` 已能读取真实测试文档。

本方案**不调用 OpenAI API，不消耗 ChatGPT Work/Codex 配额**。它使用 ChatGPT 插件自定义 MCP 的 OAuth 功能、SDK v2 自带 OAuth DCR/PKCE、你已经加密保存的飞书用户令牌，以及你在**本机 CMD 明确批准**首次登录的动作。ngrok 隧道只负责 HTTPS 转发。

> **单用户开发版本，不是正式生产部署。** OAuth 客户注册和未到期的 Access/Refresh Token 加密保存在 `.secrets/mcp_oauth.sqlite3`，加密密钥由操作系统凭据库管理。正常重启可恢复授权；短期批准请求和授权码仍保存在内存。首次迁移需要重新授权一次，旧内存 Client ID 不能复原。

## 1. 获取代码、验证测试

在真正的 Git 克隆目录（不要 ZIP 套 ZIP）：

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
```

如果测试失败，先停在此处把失败摘要发给助手。

## 2. 为 MCP 服务准备 HTTPS 地址

你之前的 ngrok 免费账号已有静态 HTTPS 开发域名。**这次不再转发飞书 OAuth 8765 端口，而是转发 MCP 的 8000 端口。**

关闭旧的 `ngrok http 8765` 窗口（飞书已授权，不影响令牌），在新 CMD 中运行：

```cmd
ngrok http 8000
```

记下 `Forwarding` 显示的 HTTPS 网址（示例：`https://your-domain.ngrok-free.app`），需要与你最终在 ChatGPT 连接时填写的域名完全一致。请勿使用会随时变化的 URL 作为长期部署地址。

## 3. 更新本地 .env

在项目**本地** `.env` 中确认：

```dotenv
FEISHU_ENABLED=true
FEISHU_DOC_URL=https://你的飞书域名/docx/你的测试文档ID
FEISHU_ALLOWED_DOCUMENT_IDS=你允许的Docx对象ID
FEISHU_ALLOWED_SPACE_IDS=
MCP_HOST=127.0.0.1
MCP_PORT=8000
MCP_PUBLIC_URL=https://你的域名.ngrok-free.app/mcp
```

- `FEISHU_DOC_URL` 可使用之前已测试成功的 Wiki 或 Docx 链接；`read_test_document` 仅允许读取这一个固定 URL。
- `FEISHU_ALLOWED_DOCUMENT_IDS` 为后续其他文档的明确白名单，`read_document` 只能读取白名单中的 Docx ID。留空表示拒绝任意文档查询。
- `FEISHU_ALLOWED_SPACE_IDS` 留空则不开放知识库枚举；暂时测试一篇文档就好。
- `MCP_PUBLIC_URL` 要加 `/mcp`，不要加别的路径，也不要填本地地址。
- 你之前的 `FEISHU_APP_ID`、`FEISHU_APP_SECRET` 和已保存用户令牌保持不变，无需重做飞书 OAuth。
- 旧的 `MCP_AUTH_ISSUER`、`MCP_AUTH_JWKS_URL` 属于第三方身份系统方案，此实验版本不会使用它们。

## 4. 启动受保护的 MCP

在项目目录另开一个 CMD：

```cmd
python -m scripts.selfhosted_mcp
```

它只监听本机 `127.0.0.1:8000`。公开的隧道 URL **必须开启 ChatGPT OAuth 登录才能读取**；程序不会开放无鉴权的云文档 MCP 工具。

本机检查：

```cmd
curl.exe -i https://你的域名.ngrok-free.app/.well-known/oauth-protected-resource/mcp
```

应返回带 `resource` 和 `authorization_servers` 字段的 JSON。

```cmd
curl.exe -i https://你的域名.ngrok-free.app/mcp
```

未带 OAuth Bearer Token 时应返回 `401 Unauthorized`（或 SDK 针对 GET 的未授权响应），**不能返回文档内容**。

## 5. 在 ChatGPT 网页添加或重新连接 MCP

ChatGPT → **Plugins → Add custom MCP server**：

- URL：`https://你的域名.ngrok-free.app/mcp`
- 认证方式：**OAuth**，不是 No authentication
- **不手工填写 OAuth Client ID/Secret**；服务通过标准 DCR 注册 ChatGPT 的 OAuth 客户端
- 保存并安装该插件，在聊天中尝试调用 `read_test_document`

按照 OAuth 流程，浏览器会打开一个授权页面，显示：

```
Waiting for local owner's approval
In the project terminal run: python -m scripts.approve_mcp_login
```

此页面还没有授予访问权限。

## 6. 你在本机明确批准

**只在确实是你刚刚发起 ChatGPT 插件连接时**，在本机项目目录运行：

```cmd
python -m scripts.approve_mcp_login
```

脚本会显示将被批准的 Client ID、ChatGPT OAuth 回调、MCP 资源地址及权限 `feishu:read`。确认无误后手动输入 **`APPROVE`**。它不会发送网络请求；只创建仅本机可操作的一次性批准标记。

网页会自动跳转回 ChatGPT，完成授权码交换。必须在 5 分钟内完成。随后就可以调用 `read_test_document` 读取你允许的测试文档。

## 安全约束

- **绝不把之前的 No authentication MCP 连接指向真实文档服务**。仍应保留服务端的 OAuth 校验。
- 没有任何公开的批准接口；批准文件只能在本机 `.secrets/mcp_pending` 下创建，且被 .gitignore 排除。
- OAuth 的客户端回调只允许 `chatgpt.com` 官方地址，令牌只允许访问当前精确的 `MCP_PUBLIC_URL`，权限限制为 `feishu:read`。
- OAuth 授权码一次性、短期有效，重启时失效；客户端注册和未过期 Access/Refresh Token 加密持久化，刷新令牌按次轮换，正常重启不应丢失授权。
- 这个阶段只开放读取；没有创建、编辑、删除文档的工具。
- 不要在聊天中发送完整 OAuth 回调 URL、code、App Secret、access_token、refresh_token 或任意授权密钥。
- **升级为长期服务前必须评审认证实现、存储恢复、审计、断连撤销与部署配置**；这个版本仅为本人开发验证。

官方参考：
- https://developers.openai.com/plugins/build/auth
- https://developers.openai.com/api/docs/guides/custom-mcp-server
- https://py.sdk.modelcontextprotocol.io/run/authorization/
- https://github.com/modelcontextprotocol/python-sdk/tree/main/examples/stories/oauth
