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
