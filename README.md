## 飞书 MCP 云文档功能覆盖（开发预览）

- `feishu_api_list_operations`：列出当前已封装的具名 JSON API 工具，包含请求方法、路径、Scope 提示和风险级别。
- `feishu_api_scope_coverage`：逐个列出全部预设用户 Scope，区分具名工具、通用 OpenAPI、媒体传输、事件回调及暂不支持；不把“后台开通权限”当作“OAuth Token 已获授权”。
- `feishu_media_download`、`feishu_media_preview_upload`、`feishu_media_execute_confirmed_upload`：二进制媒体传输（小文件，严格限制大小，不读取本地任意路径）。上传必须先预览再单独确认。
- 新增 48 个具名 JSON API（目前合计 105 个），重点覆盖 Wiki 管理、Base 记录/视图、Sheets、Drive 导入导出任务、文档共享，以及新版 `slides_ai` XML 演示文稿。POST 即使是查询用途，也走预览+单独确认。
- `feishu_drive_preview_file_upload`、`feishu_drive_execute_confirmed_file_upload`：云盘普通文件小体积 multipart 上传（最多 2MB，上传到已授权文件夹）；`feishu_drive_download_export`：已完成导出任务的小文件二进制读取（最多 512KB）。
- `feishu_drive_create_import_task` / `feishu_drive_get_import_task`、`feishu_drive_create_export_task` / `feishu_drive_get_export_task`：异步任务创建需额外确认、查询任务结果无需确认；文件上传/下载由独立二进制工具处理。完整示例见 [剩余云文档接口适配说明](docs/remaining-cloud-api-adapters.md)。
- `feishu_event_recent`：读取内存缓存中的最近飞书文档事件。开启 `FEISHU_EVENT_RECEIVER_ENABLED=true`，配置 Encrypt Key、Verification Token，并在飞书开放平台设置 `https://MCP域名/feishu/events` 作为事件回调后才能接收。事件签名校验、AES 解密、限时与重放保护默认开启；事件不会自动修改任何文档。
- 飞书账户权限与资源 ACL 仍适用。本次仅包含具名 JSON 路由和**小文件**上传/导出下载；超过大小限制的分片传输、HTML 发布/下载、Slides 大型截图与全部事件场景**尚未完成真实飞书端到端验证**。思维笔记暂无已确认的公开可用服务端 API。

扩展 API 默认关闭。**不要**在多人可访问的实例中无保护地开启应用身份广域权限。若不需要完整权限，仍建议使用原有白名单知识库工具。

---

## 扩展云文档 API（可选，用户明确启用）

飞书应用后台开通的 Scope 不会自动变成 ChatGPT MCP 工具；也不等于已有用户 OAuth Token 已授权全部 Scope。

新版 MCP 增加以下工具：

- `feishu_api_capabilities`：查看扩展 API 本机开关和配置的用户 OAuth Scope。
- `feishu_api_read`：以用户身份或额外允许的应用身份对云文档 OpenAPI **GET** 请求。
- `feishu_api_preview_write`：预览对云文档的 POST/PUT/PATCH/DELETE 调用，**不立即执行**。
- `feishu_api_execute_confirmed_write`：在用户针对该操作单独明确确认后，一次性执行预览操作。

支持接口家族：`docx`、`docs`、`wiki`、`drive`、`sheets`、`bitable`、`slides`、`slides_ai`、`board`、`mindnote`、`space`、`ccm`。**这是文档 API 的受限通道，并非逐个 API 已验证的保证。** 操作还受真实用户或应用令牌权限以及资源 ACL 限制。工具只接收相对路径，不允许外部 URL。

在 Windows GUI 的「配置 .env」中选择「允许 GPT 使用扩展云文档 API」，可选「填入完整权限」预设并执行「重新授权飞书」。新增用户 Scope 必须经过官方 OAuth 授权。应用身份访问需单独开启高级选项。

**风险：** 扩展模式的访问范围比原知识库白名单更大，可能读写该用户可访问的其他云文档。应用身份授权的范围也可能不同。扩展模式默认关闭，建议只在个人可信环境启用，重要的共享、删除和权限变更必须在对话中独立确认，且按权限前先检查范围。所有写入可能有不确定结果，失败后不要自动重试。

---

# 推荐：飞书知识空间模式（无需文档 ID）

已完成用户 OAuth 和测试文档读写后，**正式模式就是知识库读写一体**。
在 `.env` 配置一次知识空间和已开通的飞书用户读写权限即可：

```dotenv
FEISHU_ENABLED=true
FEISHU_ALLOWED_SPACE_IDS=你的知识空间ID
FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access
FEISHU_MCP_WRITE_ENABLED=true
```

`wiki_create_page`、`wiki_append_page`、`wiki_replace_text`、
`wiki_rename_page` 均已在正式 MCP 注册；日常写入无须输入 `WRITE`，
也不需要运行测试脚本。`workspace_check` 无参数时仅浏览目录，
它的“READ ONLY”只描述**该次诊断动作**，不代表正式 MCP 是只读。
删除操作仍沿用单独的保护机制。

内部文档的标题、目录路径、底层 Docx ID 和版本号均由服务自动发现与校验；
不需要再填写 `FEISHU_ALLOWED_DOCUMENT_IDS` 或每篇文档的 URL。
查看 **[完整的简化配置和使用说明](docs/space-only-setup.md)**。

完成飞书端实测后，直接按 **[ChatGPT ↔ MCP 读写联调](docs/chatgpt-mcp-integration.md)**
执行：`ngrok http 8000` → 设置 `MCP_PUBLIC_URL` →
`python -m scripts.selfhosted_mcp` →
`python -m scripts.mcp_connection_check --remote`。
只有账号允许完整 MCP 写工具时，才能从 ChatGPT 端真正修改飞书文档。

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.workspace_check
```

已有文档读写联调结果不会受影响。本模式通过授权知识库内的目录自动
查找文件，同名页面要求完整路径；普通编辑无需再次用 CMD 批准，
删除则必须经本机一次性确认。真实公网 MCP 必须使用独立 OAuth，
不能暴露匿名服务。远程 ChatGPT 插件端到端连接仍需实机验证。

---

# Feishu MCP Bridge — Python SDK 2.x

**Legacy prototype notes (not the current Wiki workspace).** The old tenant-token read-only tools and direct document allowlists described below are retained for reference, but they are NOT the recommended application entrypoint. Use `scripts.selfhosted_mcp` for authenticated HTTP access or `scripts.local_user_mcp` for a trusted local stdio client. The modern space-scoped toolbox is read-write.

## Run locally (Windows CMD)

```cmd
git clone https://github.com/lingz-1/feishu-mcp-bridge.git
cd feishu-mcp-bridge
git switch feat/feishu-readonly-mcp
python -m pip install -r requirements.txt
copy .env.example .env
python -m pytest -q
python main.py
```

Edit the **local** `.env` with your Feishu App ID/Secret, target `FEISHU_ALLOWED_DOCUMENT_IDS` (underlying Docx `obj_token`, not Wiki `node_token`) and `FEISHU_ALLOWED_SPACE_IDS`. `FEISHU_ENABLED=false` by default; enable only after configuring the allowlists and verifying a trusted local client.

Server endpoint: `http://127.0.0.1:8000/mcp`.

**IMPORTANT SECURITY RESTRICTION:** This prototype does not implement MCP client authentication. **Never expose it through public Cloudflare Tunnel with `FEISHU_ENABLED=true`.** Loopback binding is not a safeguard once forwarded by a tunnel. ChatGPT's “No authentication” connection does not secure the backend. Keep real credentials in a local `.env`, never GitHub. Future deployment requires OAuth-compatible MCP client authentication and approved edit workflows.

The Feishu app's API scopes and resource-specific collaboration permissions are separate. A single shared document does not necessarily grant the app Wiki listing access.

References:
- https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/tenant_access_token
- https://open.feishu.cn/document/server-docs/docs/wiki-v2/wiki-overview
- https://py.sdk.modelcontextprotocol.io/run/

## Live Feishu test — local only

1. **Close all Cloudflare quick tunnels** and stop any other MCP server on port 8000 before entering secrets. This diagnostic only makes outbound HTTPS requests: no inbound server or tunnel required.
2. `git pull` on `feat/feishu-readonly-mcp`, then `copy .env.example .env` (only if `.env` does not exist; never overwrite credentials). Populate `FEISHU_APP_ID`, `FEISHU_APP_SECRET`, and `FEISHU_DOC_URL=https://<your-tenant>.feishu.cn/wiki/<node-token>` (or a `/docx/` link). Set `FEISHU_ENABLED=true` **only for this local diagnostic**. The selected document must have been granted to the app and must be a modern Docx document.
3. Run `python -m pytest -q`, then `python -m scripts.feishu_smoke`.
4. Successful output shows `PASS: Feishu app authentication.` and `PASS: Docx read` with a block count, without printing content or token values.
5. Set `FEISHU_ENABLED=false` again after diagnosis until an authenticated public MCP gateway is ready.

For a Wiki link the script calls `GET /wiki/v2/spaces/get_node?token=...` to resolve its underlying Docx ID. A 403/permission error means the app may have document collaboration rights but lack Wiki node access. No Feishu write requests are sent.


## Diagnostic: OAuth v3 invalid_scope

If `python -m scripts.feishu_smoke` returns `HTTP 400, error=invalid_scope`, Feishu's latest OAuth v3 endpoint is rejecting the token scope set. The bridge **does not send any explicit `scope`**, so don't invent one or re-create your app before diagnosis.

For a single local-only comparison, close any public tunnel, then set `FEISHU_AUTH_MODE=legacy` in local `.env` (retain `FEISHU_ENABLED=true`, app credentials and test document URL). Run `python -m scripts.feishu_smoke`. This chooses the separately documented internal-custom-app endpoint `POST https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal`, using JSON `app_id` and `app_secret`. It expects `tenant_access_token` and `expire`, unlike OAuth v3's `access_token` and `expires_in`.

This is a *diagnostic compatibility mode*, not a claim that invalid_scope is fixed or that newer OAuth is unsupported. If this succeeds, proceed to document-access validation; if it fails, record the safe error code and check the app's published application-identity scopes and installed/active status in the developer console. Do not paste secrets or raw authentication responses into chat. Keep the server unexposed and return `FEISHU_ENABLED=false` after testing.

Official references:
- https://open.feishu.cn/document/server-docs/docs/docs-overview
- https://open.feishu.cn/document/server-docs/search-v2/open-search/common-template-intergration-handbook


## Feishu user OAuth (recommended for your own knowledge base)

The recommended path for personal Feishu documents is **user_access_token**.
For Windows step-by-step instructions, see [docs/user-oauth.md](docs/user-oauth.md).
The dedicated callback-only login server receives a PKCE + state-protected redirect
and saves encrypted user credentials locally; **it does not expose the MCP tools**.

After authorizing locally, verify with:

```cmd
python -m scripts.user_read_smoke
```

The unauthenticated MCP server intentionally refuses startup while
`FEISHU_ENABLED=true`. OAuth authorization of your Feishu account and secure
authentication of ChatGPT to your MCP service are different problems.


## 已通过飞书用户授权：下一阶段只读 MCP

使用已经成功获取的飞书企业账号用户令牌，不需要再次登录飞书。
项目新增的本机 stdio MCP 服务与对外 OAuth 保护的 HTTP MCP 服务说明见：

**[docs/mcp-connection.md](docs/mcp-connection.md)**

先在项目目录执行：

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
```

如需本地可信 MCP 客户端直连，可以启动 `python -m scripts.local_user_mcp`。
不要通过之前的 `No authentication` Cloudflare/ngrok HTTP 连接访问真实云文档。
启用对外 MCP 前必须配置独立 OAuth 认证提供方及白名单。


## 推荐下一步：ChatGPT OAuth 直接连接（无需第三方 IdP）

你已经完成飞书 OAuth 与真实 Docx 读取。新增了一个**单用户、本机人工批准、OAuth DCR + PKCE** 的只读 MCP 开发模式，无需 Auth0 或 OpenAI Platform API：

[docs/selfhosted-chatgpt-oauth.md](docs/selfhosted-chatgpt-oauth.md)

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
```

填写本机 `MCP_PUBLIC_URL=https://你的固定ngrok域名/mcp`，将 ngrok 转发到端口 8000，运行 `python -m scripts.selfhosted_mcp`，然后通过 ChatGPT 插件 OAuth 连接。首次授权必须在本机运行 `python -m scripts.approve_mcp_login` 并输入 `APPROVE`。

这是单用户开发部署方案：ChatGPT MCP 客户端注册和未过期授权使用 Windows 凭据管理器密钥加密保存到 `.secrets/mcp_oauth.sqlite3`，正常重启可恢复连接；临时审批和授权码不会持久化。首次切换到持久化实现仍可能需要重新完成一次 MCP 授权。可用 `python -m scripts.check_mcp_oauth_state` 在本机查看安全的客户端/授权数量。绝不使用匿名 Cloudflare/ngrok MCP 转发读取真实飞书文档。


## 当前优先级：飞书文档写入联调

**飞书用户 OAuth 和真实读取已成功，不需要再重建应用。** 下一步按
[docs/write-smoke.md](docs/write-smoke.md)
开通 `docx:document` 用户身份权限、重新授权新增 scope，并在**独立可丢弃测试文档**中执行本地追加段落和读回验证。

```cmd
git pull
python -m pytest -q tests
python -m scripts.user_write_smoke
```

默认预览，不写入；确认无误后运行 `python -m scripts.user_write_smoke --execute`，本地输入 `WRITE` 才执行一次追加。无需额外 ChatGPT/MCP OAuth 来做飞书的本地写入测试。


## 最新：飞书知识库完整读写联调（统一版本）

已接入 Wiki 目录/搜索、Docx 读取、创建新文档、批量追加、Markdown、文本修改、批量替换、指定块删除和 Wiki 标题修改；所有 MCP 写入必须本机批准。**不要重新搭建飞书应用或 MCP OAuth。**

请直接按 **[docs/full-feishu-workflow.md](docs/full-feishu-workflow.md)** 中的集中流程运行：

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.full_preflight
python -m scripts.full_write_smoke
```

如果 Scope 变更后仍是旧只读用户令牌，再执行一次原本已经成功的飞书 OAuth；如果令牌已含写入 Scope，则不必重新授权。

只有在设置**独立可丢弃**的 `FEISHU_WRITE_TEST_DOC_URL` 和文档 ID 白名单后，才能手工执行：

```cmd
python -m scripts.full_preflight --live
python -m scripts.full_write_smoke --execute
```

该脚本仅在本机输入 `WRITE` 后修改测试文档，连续验证追加、更新、删除和读回；失败不会自动重试。

## Windows 安装版（无需 Python）

**直接下载 [Feishu MCP Windows 安装包](https://github.com/lingz-1/feishu-mcp-bridge/releases/tag/windows-preview)**：选择 `FeishuMCP-Setup.exe`（推荐）或 `FeishuMCP-Portable.zip`（便携版，解压后运行 `FeishuMCP.exe`）。

首次打开自动提示配置，填写飞书应用 ID/Secret、知识空间、固定 MCP HTTPS 域名及 ngrok 路径；也可点击「导入原项目配置」保留旧的加密 OAuth 记录。用户配置仅保存在本机 `%LOCALAPPDATA%\FeishuMCP\.env`，不会随升级被覆盖。

**不需要 Python、pip 或 CMD 来启动 MCP。** ngrok 仍需独立安装并配置自己的账号/固定域名，飞书用户授权与官方回调设置同样需要完成。详情见 [Windows 安装版和配置向导](docs/windows-installer.md)。`git clone` 用于下载源代码，直接使用软件请下载 Release 安装包。

---

### Windows 日常使用：一个图形化管理窗口

Windows 当前用户登录后可自动启动本地 MCP + 固定域名 ngrok 隧道，MCP/隧道意外退出会尝试重启。**默认不强制开启自启动，由 GUI 开关控制。**

首次运行：

```cmd
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.feishu_mcp_gui
```

新建 ChatGPT MCP 连接时，在窗口点击**确认新连接授权**，核对客户端/权限并点击确认；不必再打开 CMD 执行 `approve_mcp_login`。已有有效授权不需要重复确认。

在窗口点击 **安装应用快捷方式**，程序会在桌面和 Windows 开始菜单创建 **Feishu MCP** 应用入口（`.lnk`，直接启动 `pythonw.exe`，不再弹出 CMD）。以后可双击图标、从开始菜单搜索或固定到任务栏。所有启停、重启、检查状态和授权确认仍在同一窗口内。

切换到后台管理前，先自行关闭原先手动运行的 MCP/ngrok 窗口，避免 8000 端口和 ngrok 域名冲突；程序不会结束无关进程，不会更改 OAuth 数据。

参阅 [飞书 MCP 图形化管理与登录自启动](docs/windows-login-autostart.md)。
