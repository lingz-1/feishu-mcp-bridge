# ChatGPT ↔ Feishu Wiki MCP 联调（读写版）

前提：用户已经确认 `python -m scripts.workspace_check` 能浏览指定知识空间，且
`python -m scripts.workspace_check --demo` 成功创建/追加/替换/读回。
**不再需要调试文档 URL、文档 ID、段落 ID、单篇读写权限，也不需要重新登录飞书。**

## 0. 先确认 ChatGPT 账号权限

按 OpenAI 当前官方说明，自定义 **完整 MCP（包括写入）** 在 ChatGPT Web 上
面向具备权限的 Business、Enterprise、Edu 工作空间。个人账号的能力以当前
Plugins 界面和账号授权为准。

- 在 ChatGPT Web 的 Plugins → + 中查找 `Add custom MCP server`。
- 如果未提供该功能，**这是 ChatGPT 账号/工作空间能力限制**，不要通过禁用
  MCP 身份验证、开放匿名写接口来绕过。
- 更多信息：https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt

**账号未获得完整 MCP 写权限时，下面只用于验证服务器端的 OAuth、
工具定义和访问控制，不能等同于已经实现 ChatGPT 对飞书的真实写入。**

## 1. 保留目前成功的 Feishu 用户 OAuth，不要重做 8765 授权

本机 `.env` 保留已有的
`FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_OAUTH_REDIRECT_URI`、
`FEISHU_USER_OAUTH_MODE`、`FEISHU_ALLOWED_SPACE_IDS` 等已工作配置。

正式读写模式还要求：

```dotenv
FEISHU_ENABLED=true
FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access
FEISHU_MCP_WRITE_ENABLED=true
MCP_HOST=127.0.0.1
MCP_PORT=8000
```

服务会在调用飞书时从加密存储获取已有用户令牌、过期时自动刷新。
`workspace_check` 无参数时只做目录检查；它的“READ ONLY DIAGNOSTIC”绝
不代表 MCP 只读。

## 2. 先建一个 HTTPS MCP 通道（不是飞书 OAuth 回调）

在一个 CMD 运行：

```cmd
ngrok http 8000
```

查看 ngrok 的 **Forwarding** 域名，例如
`https://your-random-host.ngrok-free.app`。请把它填进本地 `.env`：

```dotenv
MCP_PUBLIC_URL=https://your-random-host.ngrok-free.app/mcp
```

**这不是** `FEISHU_OAUTH_REDIRECT_URI`。不需要重开 `ngrok http 8765`。
如果这次获得新 ngrok 域名，必须在启动 MCP 服务器前同步修改
`MCP_PUBLIC_URL`。保持 ngrok 终端运行。

**安全**：本地 MCP 必须只绑定 `127.0.0.1`，公网访问必须通过已经测试的
OAuth 保护；不要选择 ChatGPT “No authentication”，也不要开放任何
匿名的飞书编辑接口。

## 3. 启动并检查 MCP

更新代码：

```cmd
git pull
python -m pip install -r requirements.txt
```

在第二个 CMD 启动：

```cmd
python -m scripts.selfhosted_mcp
```

这个窗口需要保持运行。第三个 CMD 输入：

```cmd
python -m scripts.mcp_connection_check --remote
```

期望输出：匿名 `GET /mcp` 返回 HTTP 401，
OAuth protected resource 与 authorization-server discovery 返回 200，
最后出现 `PASS: MCP auth is reachable`。这一步**不读取或修改任何飞书文档**，
只诊断公开的 OAuth 元数据和受保护的 MCP 入口。

如果公网网络限制导致 `--remote` 无法访问，可先运行
`python -m scripts.mcp_connection_check` 检查本地端口；不要因此关闭认证。

## 4. 在 ChatGPT 中添加插件（只需连接一次）

仅当账号允许添加 **带读写权限的自定义 MCP**：

1. ChatGPT Web → Plugins → + → Add custom MCP server。
2. 名称 `Feishu Knowledge`。
3. URL 填与 `.env` 一致的 `https://your-random-host.ngrok-free.app/mcp`。
4. Authentication 选择 **OAuth**，不要选 No authentication。
5. 创建后按提示完成授权。登录跳转到本项目的
   `/oauth/pending` 页面，是第一次连接的单次 MCP 登录审批；
   不是飞书登录，也不是每篇文章的审批。
6. 在本机另一个 CMD 运行：
   ```cmd
   python -m scripts.approve_mcp_login
   ```
   核对其中 `Requested scopes` 必须包含
   `feishu:read` 和 `feishu:write`，只批准你自己刚发起的连接，
   然后输入 `APPROVE`。**这个操作仅首次连接时进行，不是 `WRITE`。**
7. 返回 ChatGPT，确认发现至少以下工具：
   `wiki_find_pages`、`wiki_read_page`、
   `wiki_create_page`、`wiki_append_page`、
   `wiki_replace_text`、`wiki_rename_page`。
   如果插件只显示读取工具或提示 `feishu:write` 缺失，
   重新检查 MCP OAuth Scope/工作空间允许的动作。
8. 新会话中选中该插件，先让它列出知识空间路径，再创建一篇**独立测试页**，
   然后读取刚创建的测试页内容以确认写入与读回。

**ChatGPT 自身可能根据写入动作的风险显示确认弹窗**；
这是平台端动作确认，与项目已去掉的本机 `WRITE` 无关。
删除段落仍保持高风险审批。

## 5. 真实完成标准

以下状态需分别验证，不能仅凭单项成功推断全部成功：

- [x] 本机 Feishu 用户 OAuth、知识空间浏览
- [x] 本机真实新建/追加/替换/读回
- [ ] MCP 本机及 HTTPS 接口 401 + OAuth 元数据
- [ ] ChatGPT 账户已允许读写 MCP 插件
- [ ] ChatGPT 完成 MCP OAuth 并发现写工具
- [ ] ChatGPT 创建测试页，随后读回验证

注意：当前自建 MCP OAuth 提供者是单用户开发实现，OAuth 客户端和令牌在
本机加密 SQLite 中；若客户端注册和刷新令牌仍有效，服务正常重启后应能恢复同一 ChatGPT MCP 连接。临时批准文件与授权码仍仅在内存中，重启会失效。
首次从早期内存版本升级，需要完整授权一次，不能恢复已丢失的旧 Client ID。验证方法见下方。


## 6. 真实验收：ChatGPT MCP OAuth 重启后不丢失

以下动作必须在当前单用户 Windows 机器上完成；GitHub CI 只能证明模拟的重启恢复逻辑。

1. 在实际运行的仓库目录拉取当前分支并测试：

   ```cmd
   git switch feat/chat-confirmed-wiki-deletion
   git pull origin feat/chat-confirmed-wiki-deletion
   python -m pip install -r requirements.txt
   python -m pytest -q tests
   ```

2. 关闭当前 MCP 服务（原 CMD 中 Ctrl+C），保持固定域名 ngrok 到 8000 的转发，并重新执行
   `python -m scripts.selfhosted_mcp`。**不要删除** `.env`、`.secrets`、
   Windows Credential Manager 中的现有密钥。
3. 如果此前连接是在内存模式下注册且不在持久化数据库中，那么旧 Client ID 无法凭空找回；
   首次升级后需要在 ChatGPT 中重新添加/授权**一次**。只批准自己刚刚发起且带正确作用域的连接，
   使用 `python -m scripts.approve_mcp_login` 并输入 `APPROVE`。
4. 首次连接成功后、**未重启**前运行：

   ```cmd
   python -m scripts.check_mcp_oauth_state
   ```

   `Registered OAuth clients` 至少为 1、`Active refresh grants` 至少为 1，
   才继续重启测试；否则先排查注册和令牌交换，不要多次删除插件。
5. 停止并再次启动 MCP 服务（不关闭 ngrok、**不**删除 ChatGPT 中的插件）。
   再次执行 `python -m scripts.check_mcp_oauth_state`：客户端及有效刷新授权应仍存在。
6. 在**原有 ChatGPT MCP 连接**中直接调用 `wiki_status` 和 `wiki_find_pages`。
   无需重新添加插件，也无需再次执行本机 `APPROVE`，才算重启持久化真实通过。
   此步骤如果失败，需要记录安全的错误信息和诊断输出；不要发送访问令牌或客户端密钥。

注意：MCP 授权刷新令牌不是无限期授权；新签发/轮换的 MCP 刷新令牌闲置有效期为 30 天，成功刷新后轮换续期；旧令牌保留原到期时间。请参阅 [Windows 登录自动启动方案](windows-login-autostart.md)。
过期、撤销、更换 `MCP_PUBLIC_URL`、更换 Windows 登录用户/凭据库，或 ChatGPT 侧主动断连时，
仍可能需要授权。临时审批文件与授权码故意不跨重启恢复。
