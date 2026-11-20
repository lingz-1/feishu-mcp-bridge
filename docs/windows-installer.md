# Windows 安装包与首次配置

这个版本会由 GitHub Actions 在 Windows 环境构建 **FeishuMCP-Setup.exe**（安装版）和 **FeishuMCP-Portable.zip**（便携版，包含可直接运行的 FeishuMCP.exe 和依赖目录）。

**推荐普通用户下载安装包，而不是 git clone 后执行 Python 命令**：

- [GitHub Releases：Windows 安装包（预览版）](https://github.com/lingz-1/feishu-mcp-bridge/releases/tag/windows-preview)
- [GitHub Actions：安装包自动构建记录](https://github.com/lingz-1/feishu-mcp-bridge/actions/workflows/build-windows-app.yml)

## 新用户

1. 下载并运行 **FeishuMCP-Setup.exe**，不需要安装 Python、pip、Git，也不需要运行 `.cmd`。
2. 从桌面或开始菜单打开 **Feishu MCP**。**首次打开自动弹出配置向导**，若关闭可随时在窗口点击「配置 .env」。
3. 填写飞书应用 ID、Secret、允许访问的 Wiki 空间 ID、固定 MCP HTTPS 地址等信息。分别选择 **MCP 域名对应的 ngrok 配置文件**（必填）和**飞书 OAuth 回调域名对应的 ngrok 配置文件**（回调隧道常驻时必填），避免两个账号或固定域名错用同一份默认配置。ngrok.exe 路径可选（已配置到 PATH 可留空）。点击保存会检查文件是否存在，配置不会上传。
4. 根据引导在飞书开放平台设置应用权限及用户授权；ngrok 账号、固定域名也必须在 ngrok 官方工具中配置完毕。**ngrok 未内置于安装包**，没有 ngrok 时不能启动公网隧道。
5. 配置和授权就绪后，在 GUI 点击「启动」，再在 ChatGPT 连接固定的 `MCP_PUBLIC_URL` 并按图形界面确认新连接授权。

其中第 4 步使用的飞书用户 OAuth 授权需要已有的回调隧道及飞书开放平台配置；**配置向导不等于自动获取飞书用户授权**。安装包仅替代 Python 环境、启动脚本与手动编辑 .env，不能绕过第三方官方授权流程。

## GUI 窗口显示和两套 ngrok 配置

管理界面和首次配置向导都支持鼠标滚轮、触控板、右侧滚动条，并会根据屏幕高度调整默认窗口尺寸。配置向导的「保存配置」「取消」始终位于可见底栏。

如果 ngrok 报 `ERR_NGROK_320`（domain is reserved for another account），检查 **`NGROK_MCP_CONFIG`** 是否指向拥有该 MCP 固定域名的账号配置文件，而不是当前用户的 ngrok 默认配置。**`NGROK_FEISHU_CONFIG`** 用于另一条飞书授权回调隧道，可以是不同账号。只有启用 `FEISHU_CALLBACK_TUNNEL_ALWAYS_ON=true` 才会让回调隧道随 MCP 一同常驻运行；正常读取知识库不需要常驻回调隧道。

文件选择框只保存本地 YAML 路径，不复制或上传其中的 authtoken。调整 ngrok 配置文件路径不会重置 ChatGPT/飞书 OAuth 授权，已有有效的固定 MCP URL 应保留原样。

## 旧版 Python 用户迁移（保留授权）

**不要删除原来项目中的 `.env`、`.secrets` 或 Windows Credential Manager 凭据。**

1. 先在旧版 GUI 中停止旧 MCP 和 ngrok 后台服务，避免端口和 ngrok 固定域名冲突。
2. 安装并打开 EXE；在首次配置窗口点击「导入原项目配置」，选择旧仓库的 `.env`。
3. 应用按用户确认，复制原 `.env`、MCP 加密 OAuth 数据库和飞书加密授权文件，**不会复制令牌明文，也不会删除原件**。目标已有配置/授权时拒绝覆盖。
4. 使用**同一个 Windows 登录用户**和**相同的固定 MCP 域名**启动新版，核对 OAuth 授权和 `wiki_status`。

若迁移时原服务正在写 OAuth SQLite，先停止旧服务再导入；不要强行复制正在更新的凭据。OAuth 的 Windows 凭据管理器密钥不能凭安装包迁移到其他 Windows 用户或电脑。

## ChatGPT 报 Client ID not found 的恢复方法

如果 EXE 显示「尚无已注册 ChatGPT OAuth 客户端」，但此前在 Python 版已经连接成功，通常是**新旧软件的数据目录不同**。旧版注册保存在原仓库 `.secrets/mcp_oauth.sqlite3`，新版位于 `%LOCALAPPDATA%\\FeishuMCP\\.secrets\\mcp_oauth.sqlite3`。

**不要清空 ChatGPT 连接或手动删除数据库。** 应用提供单独的「恢复旧版 ChatGPT OAuth」，即使新版 `.env` 已经配置好也可以使用：

1. 在新版管理窗口点击「停止」，确认后台和旧版 MCP 都已停止。
2. 点击「恢复旧版 ChatGPT OAuth」，选择原 Python 项目的 `.env` 文件。
3. 程序验证原版与新版的 `MCP_PUBLIC_URL` 完全一致，并使用**同一个 Windows 登录用户**的系统凭据读取旧数据库。只显示恢复数量，不显示 Client ID 或令牌。
4. 确认恢复。**新版已有任何已注册客户端、Access Token 或 Refresh Token 时自动拒绝覆盖**；原 `.env`、新版 `.env` 和旧数据库都不修改。
5. 完成后点击「启动」，等待状态显示原有客户端，然后重新测试 ChatGPT 连接。

如果旧数据库丢失、Windows 凭据管理器的原密钥无法访问，或已经更换 MCP 固定域名，原 Client ID 无法凭空恢复。这时必须通过 ChatGPT 重新建立连接并完成新的本地授权。不要手工伪造 Client ID 或修改加密数据库。

## 飞书用户 OAuth 授权迁移（与 ChatGPT OAuth 独立）

如果可以运行 `wiki_status`，但 `wiki_find_pages` 返回 `No authorized Feishu user found`，新版可能缺少旧版的加密飞书用户授权文件。这和上面的 ChatGPT Client ID 恢复是**两种不同的数据**。

在最新版 GUI，点击「停止」，然后选择 **「恢复旧版飞书用户授权」**。选择旧项目**文件夹**（其中应有 `.env` 和 `.secrets`），不用手动输入路径，也不用翻找隐藏的 `.env`。程序自动根据旧版 `FEISHU_APP_ID` 推导对应的 `user-oauth_<hash>.enc` 文件，并验证与新版 App ID 一致，且当前 Windows 用户的系统密钥确实可以解密。得到确认后才执行恢复。

该操作：

- 只迁移对应的加密用户授权文件；**不会修改任何 .env、ngrok 配置、ChatGPT OAuth 数据库或旧文件**。
- 拒绝覆盖目标已有的授权文件；必须先停止旧/新版服务，且 MCP 端口空闲。
- 不写死桌面、项目目录、Windows 用户名或盘符：旧文件在选择的文件夹内相对查找，新文件落在当前 Windows 用户的 `%LOCALAPPDATA%\\FeishuMCP\\.secrets`。
- Windows 凭据管理器的加密密钥**不会复制**。不同 Windows 登录用户、重装系统或更换电脑无法仅凭 .enc 恢复，必须重新完成飞书官方授权。
- `oauth_boot_status.json` 不参与当前认证实现；不是飞书令牌文件，迁移不依赖它，不能用它代替 `user-oauth_*.enc`。

恢复后点击「启动」，重新尝试 `wiki_find_pages` 或 `wiki_read_page`；仅看 `wiki_status` 不能验证飞书用户令牌可用。

## EXE 内直接重新授权飞书（Refresh Token 到期或失效）

**不再需要运行 `python -m scripts.oauth_login`，也不需要重新安装或删除 `.enc`。**

1. 打开 Feishu MCP 管理界面，查看「飞书用户授权」状态。若 Refresh Token 过期、缺失，或调用知识库提示飞书授权无效，点击 **「重新授权飞书」**。
2. 程序会检查 **`FEISHU_OAUTH_REDIRECT_URI`** 与 **`NGROK_FEISHU_CONFIG`**。两者分别代表飞书 OAuth 固定回调地址和该域名所属 ngrok 账号配置。还需保证回调地址已经登记到飞书开放平台且有相应用户读写权限。
3. 若 `FEISHU_CALLBACK_TUNNEL_ALWAYS_ON=false`，程序仅为本次授权启动一个临时的飞书回调 ngrok 子进程；如果配置为 true，会在校验本项目后台确实运行的情况下使用其常驻回调隧道，不重复占用域名。
4. 程序在 `127.0.0.1` 上监听回调端口，验证公网回调是否真正抵达本机，然后打开默认浏览器。用户在飞书完成授权（最长 5 分钟）；系统完成 PKCE/state 校验与一次性授权码换取。
5. 新 Access Token 和 Refresh Token 用当前 Windows 用户的安全凭据加密后保存到 `%LOCALAPPDATA%\\FeishuMCP\\.secrets`，继续使用原 `.env`、MCP 域名、ChatGPT OAuth，不需要手动复制。
6. 成功、失败、超时或点击 **「取消飞书授权」** 都会关闭本次创建的回调监听及 ngrok 子进程。不会结束 MCP 后台或清空现有授权。

如果只是 Access Token 到期、Refresh Token 仍有效，正常知识库请求会自动刷新，无需点击重新授权。**如果 Refresh Token 已被飞书服务端撤销，本地到期时间可能仍显示有效；以实际知识库请求结果为准。**

**注意：** ChatGPT 到 MCP 的 OAuth 是另一套授权。它的刷新授权失效时，需要在 ChatGPT 中重新连接并在图形界面点击「确认新连接授权」；飞书按钮不会修改 ChatGPT OAuth。调试授权时不要将完整浏览器 URL（含 state/授权码）、ngrok YAML authtoken 或加密令牌发送给别人。

## 飞书授权报 20049（PKCE code challenge failed）

错误 `HTTP 400, error=invalid_grant, code=20049` 是飞书 OAuth v3 返回的 **PKCE 校验失败**。官方文档要求使用 PKCE 时，换取令牌的 `code_verifier` 必须对应生成授权地址时的 `code_challenge`。它不是 ngrok 域名冲突，也不是 ChatGPT OAuth Client ID 丢失。

1. 在 GUI 点击「配置 .env」，找到 **「飞书 OAuth 授权模式」**；默认保持 `pkce_s256`（推荐）。
2. 若已经遇到 20049，并确认当前使用的是**含 App Secret 的飞书机密客户端**，可**手动**选择 `confidential_no_pkce`。保存时程序会再次要求确认；此模式继续提交 App Secret 和一次性 `state`，但不发送 PKCE challenge/verifier。请遵循应用官方配置和安全政策；不应对公共客户端这样做。
3. 重新点击「重新授权飞书」，**必须打开新授权页面完成新授权**。不能刷新之前含有 `code` 的回调页面、不能复用旧授权码，也不会自动更换模式或重试已提交的 code。
4. 当提示成功时，在 ChatGPT 中调用 `wiki_find_pages` 和 `wiki_read_page`，确认新授权真正生效。
5. 若两种模式均失败，保留脱敏后的 HTTP 状态/飞书数字错误码即可。**不要发出带有 `code`、`state` 的浏览器 URL、App Secret、ngrok YAML 或授权令牌**。

提示：20049 是服务端拒绝校验的结果；配置替代模式**并不能保证**解决所有实际应用环境中的异常。本工具默认不会取消 PKCE，必须由用户明确选择且适用机密客户端。原有 ChatGPT 注册及飞书加密授权文件不会被错误处理流程删除。

## 配置及数据路径

安装版程序位于当前用户目录的 `%LOCALAPPDATA%\Programs\FeishuMCP\`；配置、加密授权、状态和日志存储在**独立**的 `%LOCALAPPDATA%\FeishuMCP\`：

- `%LOCALAPPDATA%\FeishuMCP\.env`
- `%LOCALAPPDATA%\FeishuMCP\.secrets\`

安装/升级/卸载不主动删除用户配置与加密授权，也不提交到 Git。应用不需要管理员权限。便携版 EXE 仍使用同样的配置目录。

**安全注意**：`.env` 中包含飞书 App Secret，不要发给别人、提交 GitHub 或上传未经脱敏的诊断日志。

## 对源码开发者

`git clone` 获得的是源代码，不会把每次构建的几十或数百 MB 二进制文件写入 Git 历史。每次推送到 `feat/chat-confirmed-wiki-deletion` 会构建 Windows EXE 和安装包，自动测试后上传 GitHub Actions 构建产物，并尝试更新 `windows-preview` 预发布版本。

如果直接运行仓库里的 Python 开发版，原有仓库根目录的 `.env` 和 `.secrets` 路径不变，不影响旧版配置；只有**打包版**使用 `%LOCALAPPDATA%\FeishuMCP`。
