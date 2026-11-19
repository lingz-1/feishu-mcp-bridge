# 用户身份授权联调（Windows / Python MCP SDK 2.x）

这一阶段只验证 **浏览器授权 → user_access_token → 读取单篇飞书文档**。
不调用任何飞书写入接口，不通过无鉴权 MCP 暴露文档。

## 0. 需要的飞书权限

飞书后台 → 权限管理 → **用户身份权限**：至少具有真实读取测试文档所需的 Wiki/Docx scope。
建议另外开启 **offline_access**（离线访问已授权数据），并按飞书后台要求重新发布，让后续自动刷新有意义。不开通也可以首次授权，但约 2 小时过期后须再次登录。

请不要把 App Secret、授权链接中的 state、code 或 token 发送到聊天。

## 1. 运行环境

在本地仓库开发分支（ZIP 下载请重新下载新版本并保留本地 `.env`）：

```cmd
python -m pip install -r requirements.txt
python -m pytest -q
```

在 `.env` 中保留：

```dotenv
FEISHU_APP_ID=你的AppID
FEISHU_APP_SECRET=你的AppSecret
FEISHU_ENABLED=true
FEISHU_DOC_URL=https://你的飞书域名/wiki/测试文档节点Token
FEISHU_USER_SCOPES=docx:document:readonly wiki:node:read offline_access
FEISHU_OAUTH_CALLBACK_PORT=8765
```

注意：`FEISHU_USER_SCOPES` 中的每一项必须是你的应用 **已开通、已发布且支持用户身份** 的 scope。若还没开 `offline_access`，先删除这一项即可完成一次性登录测试。不要复制不能确认已开通的权限。

## 2. 只公开 OAuth 回调端口（不是 MCP 端口）

开启独立 CMD：

```cmd
cloudflared tunnel --url http://127.0.0.1:8765 --http-host-header 127.0.0.1:8765
```

会得到临时公网域名，例如 `https://something.trycloudflare.com`。实际域名必须以终端输出为准。

飞书开发者后台 → **开发配置 → 安全设置 → 重定向 URL**，新增：

```
https://something.trycloudflare.com/feishu/oauth/callback
```

在本地 `.env` 中加入同一个**完整地址**：

```dotenv
FEISHU_OAUTH_REDIRECT_URI=https://something.trycloudflare.com/feishu/oauth/callback
```

该 URL 必须与飞书后台完全一致；如果飞书要求发布新版本/审批，先完成后再授权。

## 3. 执行一次浏览器授权

在第二个 CMD（项目目录）：

```cmd
python -m scripts.oauth_login
```

这个脚本只监听本地 `127.0.0.1:8765` 的 `/feishu/oauth/callback`，不会启动 MCP 服务器。它会打印一个飞书登录授权 URL，在**你自己的浏览器**中打开并同意授权。

预期成功：

```
PASS: Feishu user authorization. Token stored in OS credential manager.
```

实际令牌以 **Windows 凭据管理器中的加密密钥 + 本地 `.secrets/*.enc` 加密文件**保存，没有明文令牌提交到 GitHub。授权码只允许用一次、只在 5 分钟内有效、严格匹配 state 和 PKCE。

**完成后关闭 Cloudflare Tunnel。** 临时域名发生变化时需要同步更换飞书后台重定向 URL 和 `.env`。

## 4. 验证用户身份读取已有文档

```cmd
python -m scripts.user_read_smoke
```

示例输出：

```
PASS: authorized user token loaded/refreshed.
PASS: User-authorized Docx read; first page has 3 blocks.
Has more pages: no
No document content, codes, or tokens printed.
```

如果报 Wiki 节点无权访问，可先将 `FEISHU_DOC_URL` 设置为可直接打开的 `/docx/` 链接，再定位具体 Wiki scope。只使用测试文档，避免读取其他笔记。

## 关于 ChatGPT 直接读写

本次暂不把这个服务接入 ChatGPT。之前临时 Cloudflare Quick Tunnel 使用的是 **无身份验证** MCP；不能将真实飞书凭证或者用户令牌暴露到该接口。本项目的 `main.py` 已添加 fail-closed 阻断：`FEISHU_ENABLED=true` 时不能启动未认证 MCP。

真正接入 ChatGPT 前，还需要完成 **ChatGPT → MCP 的独立身份验证、资源白名单、编辑确认与版本检查**。用户飞书 OAuth 不能代替这层安全措施。

官方 API 资料：
- https://open.feishu.cn/document/common-capabilities/sso/api/obtain-oauth-code
- https://open.larkenterprise.com/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/get-user-access-token-v3
- https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/refresh-user-access-token-v3


## OAuth 回调显示 Authorization exchange failed 时

这个网页提示只表示回调已被收到、但还没成功保存用户令牌。原因可能是飞书 token endpoint 拒绝（应用凭证、单次 code、PKCE、redirect_uri 等），也可能是 **飞书发出了 token 但 Windows 本地加密存储失败**。二者不能混为一谈。

1. 更新当前开发分支代码，执行 `python -m pytest -q`。
2. 不启动 Cloudflare、不连接飞书，先执行 `python -m scripts.oauth_preflight`。它仅以伪令牌检查 Windows Credential Manager 和本地加密存储，可提前发现密钥库不支持或文件写入权限错误。
3. 如果上一步显示 `PASS`，保持原 Cloudflare 隧道端口 8765，再执行 `python -m scripts.oauth_login`，在浏览器打开**新生成**的授权 URL。授权码是一次性、5 分钟有效，不要刷新之前失败的回调页。
4. 授权失败后只复制终端中的 `FAIL:` 一行，**不要复制完整授权 URL、浏览器回调 URL、code、state、access_token、refresh_token 或 App Secret**。
5. 如 `FAIL: User OAuth failed: HTTP ..., code=20071`，检查 `FEISHU_OAUTH_REDIRECT_URI` 是否和发起授权时及飞书后台所登记的值完全一致；如 `code=20049`，检查 PKCE；如 `code=20002`，检查当前企业应用的 App Secret；如出现 `Feishu token was issued, but local secure storage failed`，排查 Windows 凭据管理器和本地目录权限。

源码参考：https://open.larkenterprise.com/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/get-user-access-token-v3


## 错误码 20049：PKCE code challenge failed（飞书官方确认）

`HTTP 400 / invalid_grant / code=20049` 的确切含义是 PKCE challenge 校验失败。这与云文档 Scope、知识库可见性和本地令牌储存不同。

当前代码在默认 `FEISHU_USER_OAUTH_MODE=pkce_s256` 下使用标准
`BASE64URL(SHA256(ASCII(code_verifier)))`，交换令牌时把同一会话中的
`code_verifier` 发给飞书，已有模拟端到端测试核对授权和 token 请求的配对。

如果持续出现 20049，可在**你自己创建的保密客户端（企业自建应用且持有 App Secret）**使用显式对照模式：

```dotenv
FEISHU_USER_OAUTH_MODE=confidential_no_pkce
```

必须重新启动 `python -m scripts.oauth_login` 并在浏览器打开**全新**的授权链接。请先从本地终端确认 `OAuth grant mode: confidential_no_pkce`。此模式不会在授权请求中携带 `code_challenge`，也不会在 token 请求中携带 `code_verifier`；仍发送 `client_secret` 并强制校验一次性 `state`、HTTPS `redirect_uri` 和单次授权码。这是官方允许的 **confidential client** 授权码流程，用来隔离飞书 PKCE 报错，**安全性低于默认 PKCE 方案，不可当作自动降级**。不要用这个选项在浏览器或脚本里保存 App Secret，也不应将它用于 public client。

如果无 PKCE 对照模式成功，可继续运行 `python -m scripts.user_read_smoke` 验证用户文档读取；记下结论，在正式部署前优先恢复 PKCE 或排查飞书的适配问题。需要重新使用 PKCE 时改回：

```dotenv
FEISHU_USER_OAUTH_MODE=pkce_s256
```

不要刷新失败回调或重复使用旧授权码（code 仅 5 分钟有效且只能使用一次）。不同模式的授权 URL 不能相互混用。

文档依据：
- https://open.larkenterprise.com/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/get-user-access-token-v3
- https://open.feishu.cn/document/common-capabilities/sso/api/obtain-oauth-code
