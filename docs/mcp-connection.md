# 下一阶段：把飞书读取工具接入 ChatGPT（安全版）

当前已验证 **飞书企业账号用户 OAuth → 本机加密令牌 → 真实测试文档读取**。
此提交新增五个只读 MCP 工具（连接确认、固定测试文档、白名单 Docx、白名单 Wiki 空间、白名单 Wiki 节点）。

## 一、配置已有本地凭据（无需重新登录飞书）

把 `.env` 留在项目本机，确认以下值：

```dotenv
FEISHU_ENABLED=true
FEISHU_DOC_URL=https://你的租户.feishu.cn/docx/你的测试文档ID
FEISHU_ALLOWED_DOCUMENT_IDS=你允许读取的Docx对象ID
FEISHU_ALLOWED_SPACE_IDS=你允许枚举的Wiki空间ID
```

如果 `FEISHU_DOC_URL` 是 `/wiki/` 链接，测试文档工具会只解析并读取该**固定** Wiki 节点。其他 Wiki 节点不会被任意解析。

目前没有写入/修改/删除工具；所有其它文档与知识库必须显式加入白名单才能读到。

## 二、运行新单元测试

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
```

如有任何失败，先复制测试最后的错误文本，不要发送 App Secret、访问令牌或者授权 URL。

## 三、两种 MCP 运行方式

### A. 本机可信 MCP 测试（推荐先验证）

```cmd
python -m scripts.local_user_mcp
```

该程序通过 **stdio** 与受信任的本地 MCP 客户端通信，**不会开启 HTTP 端口**。不能直接把此命令在 ChatGPT 网页中作为服务器 URL 使用。可用 MCP Inspector 等本地客户端测试：`read_test_document` 应返回已授权测试文档的内容块。

千万不要将这个 stdin/stdout 服务通过没有认证的公网代理分享。

### B. ChatGPT 网页远程 MCP（必须先配置独立 OAuth 身份提供方）

仅当你已有兼容 MCP OAuth 2.1 的外部身份提供方时，才启用下面的服务器。**飞书 OAuth 不等于 ChatGPT 对 MCP 的认证**。服务端独立验证身份提供方发行的 RS256 JWT 签名及 issuer/audience、失效时间、单个授权用户、读权限；读取飞书时才在本地取出独立的飞书用户令牌。

例如，你可以在 Auth0 等现有可信身份提供方创建 OAuth 客户端和自定义 API，按其官方文档配置 authorization code + PKCE、用户登录、ChatGPT 回调、同意范围及 token 刷新。身份提供方必须支持 ChatGPT 的 OAuth 客户端注册/身份识别方式（CIMD、DCR 或预定义客户端），并配置令牌受众与下面的 `MCP_PUBLIC_URL` **完全一致**。不要把 App Secret 放在公开的浏览器页面。

本地 `.env`：

```dotenv
MCP_HOST=127.0.0.1
MCP_PORT=8000
# 与 ChatGPT 中连接的服务器 URL 完全一致
MCP_PUBLIC_URL=https://你的固定HTTPS域名/mcp
# 与 OAuth 提供方元数据声明完全一致，包含末尾 /
MCP_AUTH_ISSUER=https://你的身份提供方/
MCP_AUTH_JWKS_URL=https://你的身份提供方/.well-known/jwks.json
# 必须填写你唯一获准使用此 MCP 服务的账号 sub
MCP_AUTH_ALLOWED_SUBJECT=你的OAuth登录账号subject
# OAuth 提供方需为本服务发放这个 scope
MCP_AUTH_REQUIRED_SCOPE=feishu:read
```

只有配置齐全且验证通过时，才运行：

```cmd
python -m scripts.authenticated_mcp
```

服务会在 localhost:8000/mcp 启动，SDK 提供受保护资源元数据与未认证请求的 401 响应。使用你自己的**HTTPS 域名 + 可信反向隧道/代理**转发 8000 端口，不能关闭认证，也不能通过 ChatGPT 的“No authentication”选项连接。需要在 ChatGPT 插件的服务器连接中选择 **OAuth**，使用身份提供方完成登录（实际可用性取决于账号和 OAuth 提供方配置）。

推荐先在本机测试空 Authorization 是否返回 401，再测试用不属于允许 subject 的 token 是否拒绝，之后才接入真实用户数据。

**重要：** 本项目不把飞书 App Secret、`user_access_token`、`refresh_token`、MCP OAuth token、加密密钥上传至 GitHub。外部 OAuth 身份提供方可能有自己的收费方案；此桥本身不调用大模型 API。

### C. 官方 Secure MCP Tunnel（可选）

OpenAI 还提供 Secure MCP Tunnel：`tunnel-client` 在本机发起出站 HTTPS 连接，MCP 服务不需要公网地址。但这通常需要 OpenAI Platform 的 Tunnel 权限及运行时 API Key，并不等同于你的 ChatGPT Plus 订阅。**如果你希望完全不使用 Platform API Key，这不是默认方案。**

文档：https://developers.openai.com/api/docs/guides/secure-mcp-tunnels

## 四、后续阶段

完成“ChatGPT OAuth → 受保护 MCP → 测试文档读取”的端到端测试后，再实现文档创建/追加/修改，采用写入前预览、文档 ID 白名单、版本冲突检测和必要的人工确认。

参考：
- https://py.sdk.modelcontextprotocol.io/run/authorization/
- https://developers.openai.com/plugins/build/auth
- https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
