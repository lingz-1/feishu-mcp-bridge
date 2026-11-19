# 下一步：优先完成飞书写入联调（不需要 ChatGPT 侧新 OAuth）

当前已经确认：
- 企业飞书用户 OAuth 授权成功，token 已加密保存。
- `python -m scripts.user_read_smoke` 已能读取真实 Docx。
- 与 ChatGPT 的匿名 MCP Ping 在过去测试中已连通，但真实文档不得通过匿名 MCP 暴露。

因此最短顺序是：**开通文档编辑 Scope → 更新一次飞书用户授权 → 测试文档本地追加 → 读回验证 → 再接回 ChatGPT MCP**。本阶段不需要 Auth0、自建 MCP OAuth 或重新创建应用。

## 1. 新企业应用开通用户身份写权限

飞书开放平台 → 你的企业自建应用 → 权限管理 → 用户身份权限。

添加 **创建及编辑新版文档**（Scope: `docx:document`），保留知识库节点读取权限 `wiki:node:read`；按飞书后台要求发布新版并让当前企业账号在可用范围内。

用户本身还必须拥有测试文档的**编辑权限**，仅有 API scope 不足以覆盖文档协作者访问控制。

本地 `.env`：

```dotenv
FEISHU_USER_SCOPES=docx:document wiki:node:read
FEISHU_USER_OAUTH_MODE=confidential_no_pkce
```

如果你的应用也已开通 `offline_access`，可按此前实际验证的配置保留它；不要申请未发布或未授权的 Scope。

**只因本次新增用户写入权限，需要重新授权飞书一次。** 旧令牌只读能力不会自动提升。临时使用 ngrok **8765**，确认 `FEISHU_OAUTH_REDIRECT_URI` 与后台的回调地址一致，执行：

```cmd
ngrok http 8765
python -m scripts.oauth_login
```

（分别在两个 CMD 窗口运行）。成功见到 PASS 即可关闭 ngrok。

## 2. 准备完全独立、可丢弃的 Docx 测试文档

不要拿正式面试知识库或此前的真实文档测试写入。新企业账号在云文档新建一篇空白 Docx，复制**直接的** `https://xxx.feishu.cn/docx/<文档ID>` 链接（不是 `/wiki/<节点Token>`），作为新环境变量：

```dotenv
FEISHU_WRITE_TEST_DOC_URL=https://你的飞书域名/docx/全新测试文档ID
FEISHU_ALLOWED_DOCUMENT_IDS=全新测试文档ID
FEISHU_ENABLED=true
```

这次本地写入脚本严格要求文档 ID 在白名单中、只接受 /docx/ 直接链接。

## 3. 更新代码、预览和执行

```cmd
git pull
python -m pytest -q tests
python -m scripts.user_write_smoke
```

首次默认 `DRY RUN`，不会发起写请求。

确认显示的目标是**独立测试文档**后，执行：

```cmd
python -m scripts.user_write_smoke --execute
```

在 CMD 中输入 `WRITE` 才执行一次真实写入。脚本调用飞书 Docx 创建子块接口，使用写入前最新 `revision_id` 作为保护、唯一 `client_token`，在根块末尾添加一段短文本，然后 GET 新块核验内容一致性。

预期成功：

```text
PASS: appended exactly one paragraph and read-back matches.
Document revision before: <数字>
Document revision after: <数字>
```

如果接口返回 `1770032` 或类似权限错误，先检查新增的用户 Scope 是否**发布并重新授权**，以及目标文档是否对这个账号可编辑。如果网络请求超时，请**不要直接重复 --execute**：上一次可能已经写入，应先在飞书文档内检查。

## 4. 后续：安全地接入 ChatGPT

待上面的写入链路完成，先复用既有 MCP 调用验证 ChatGPT 读回；真实文档对公网必须采用身份验证，不能因以前 Ping 连通就把持有飞书 token 的接口设为匿名。随后增加受控的写入工具：仅白名单、预览差异、用户确认、修订冲突检测。OAuth 边界不必每开发一个飞书写入功能就重做。

官方 API：
- https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document-block/create
- https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document/get
