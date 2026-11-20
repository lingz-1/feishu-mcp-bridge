# 飞书 OAuth 保持 5 天可用：offline_access + 自动刷新

**不要也不能手工把 access_token 的时间戳改成 5 天。** 飞书 OAuth v3 签发的 `user_access_token` 通常仅约 2 小时，期限由飞书的响应 `expires_in` 决定。

要在 5 天后依然能继续运行 `python -m scripts.inspect_wiki_link`，需要：
1. 在飞书开发者控制台的**用户身份权限**启用 `offline_access`（「离线访问已授权数据」）。
2. 查看开发配置 → 安全设置里的「刷新 user_access_token」开关；如显示则开启，否则按照官方说明默认为开启。发布应用变更。
3. 在本机 `.env` 的原有 `FEISHU_USER_SCOPES` 末尾增加 `offline_access`，保留所有已开通的 Docx/Wiki 读写范围。例如：
   ```dotenv
   FEISHU_USER_SCOPES=docx:document wiki:node:read offline_access
   FEISHU_USER_OAUTH_MODE=confidential_no_pkce
   ```
4. 因为此前的旧令牌不能凭空升级到 offline_access，需要按照**之前已成功的原授权方法**重做一次飞书用户授权：`ngrok http 8765`（一个 CMD），`python -m scripts.oauth_login`（另一个 CMD），用新授权 URL 登录。
5. 终端应该出现 `PASS: refresh_token stored; automatic renewal is available.`
6. 运行 `python -m scripts.token_status`，仅输出访问令牌剩余时间、是否存在刷新令牌、刷新令牌剩余天数，以及 5 天可行性。它不会输出任何密钥或访问令牌。
7. 再运行 `python -m scripts.inspect_wiki_link`，继续 Wiki 节点 ID 查询与读写联调。

**刷新令牌有效期不是固定 5 天或 30 天。** 飞书官方 v3 示例为 604800 秒（7 天），也可能有别的实际值，必须以 `refresh_token_expires_in` 为准。当前 `UserTokenManager` 在每次需要使用过期 access_token 时会自动通过 `grant_type=refresh_token` 换取一对新的凭证，并在本机加密保存轮换后的 refresh_token；因此 5 天后再启动脚本也可以按需刷新，前提是它仍然有效、授权未撤销、原 App/账号一致。

如果程序连续运行超过刷新令牌最大有效期且一直没有调用飞书 API，可能需要再次授权；如希望长期稳定运行，可将自动检查/刷新放在**本地受控进程**内，但这不是随意延长飞书凭证寿命。本项目没有为了避免重授权而伪造过期时间，也不在 GitHub/日志公开真实令牌。

飞书官方：
- https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/refresh-user-access-token-v3
- https://open.larkenterprise.com/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/get-user-access-token-v3
