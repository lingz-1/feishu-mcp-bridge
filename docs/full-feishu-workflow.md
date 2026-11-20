# 飞书知识库 MCP Bridge · 读写功能集成联调

## 当前事实与本轮目标

已由用户实测：企业账号飞书用户 OAuth 成功，`python -m scripts.user_read_smoke` 真实读取成功。当前新增的多种写入、知识库管理能力只进行了代码与模拟用例准备，**不是线上写入已经通过**。

**本轮不重建飞书应用，不重做 ChatGPT OAuth。** 用户已在飞书后台开通云文档权限，下一步只检查保存在本机的**用户令牌是否也包含新增的写入 Scope**。应用后台开通权限与用户授权过的令牌是两回事；如果令牌仍为 `docx:document:readonly`，只需重新完成**一次**飞书用户授权。

## 功能清单

| 功能 | MCP 工具 | 所需资源范围 |
|---|---|---|
| 查看连接 | `connection_status` | 已授权的 MCP 会话 |
| 读取固定测试文档 | `read_test_document` | 本地 `FEISHU_DOC_URL` |
| 获取知识空间 | `list_wikis` | `FEISHU_ALLOWED_SPACE_IDS` |
| 浏览知识库目录 | `list_wiki_nodes` | 指定空间的节点 |
| 搜索知识库 | `search_wiki` | 搜索后过滤至允许的空间 |
| 解析 Wiki 链接 | `resolve_wiki_doc` | 经过空间归属校验的节点 |
| Wiki 文档纯文本/块 | `read_wiki_text`, `read_wiki_blocks` | 允许的空间 |
| 查看 Docx 元信息 | `get_document_info` | 文档 ID 白名单或已验证 Wiki 文档 |
| 查看 Docx 正文 | `read_document`, `read_document_text` | 同上 |
| 查看块内容 | `get_document_block` | 同上 |
| 创建普通文档 | `preview_create_document` | 允许的 Drive 文件夹 |
| 创建 Wiki 文档 | `preview_create_wiki_document` | 允许的知识空间 |
| 追加多块 | `preview_append_blocks` | 允许的 Docx、版本号 |
| 追加简单 Markdown | `preview_append_markdown` | 允许的 Docx、版本号 |
| 替换一块文本 | `preview_replace_block` | 原文本匹配、版本号 |
| 批量替换文本 | `preview_batch_replace` | 最多 20 块、原文本匹配 |
| 删除文档块 | `preview_delete_blocks` | 最多 10 个连续一级块 |
| 修改知识库标题 | `preview_rename_wiki_node` | 允许的知识空间 |
| 执行已批准操作 | `execute_approved_write` | 本机一次性批准 |

所有写入在 MCP 上都先**生成不可变写入计划**；云端不接受“直接写入”而绕过批准。本机用户执行 `python -m scripts.approve_write`，核对计划并输入 `APPROVE`，再由 MCP 执行一次。超过 15 分钟过期，修改计划内容、修订号改变、重复执行均拒绝。真实写入无自动重试。

目前只实现**纯文本块和简单 Markdown**：paragraph、heading1~3、bullet、ordered、quote；不自动迁移飞书富文本、图片、表格、评论、嵌入代码等复杂结构。富文本块替换若有混合元素会拒绝，防止格式被覆盖。超长文章应按每批最多 30 块处理。

## 1. 一次性检查权限和本地环境

在 Git 克隆的项目目录：

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.full_preflight
```

`full_preflight` 不执行飞书网络请求，也不修改文档，只检查已保存令牌、Scopes 和白名单。**不要把 App Secret、令牌、完整 OAuth 链接复制到聊天。**

如果输出 `Saved token scope list` 仍只有 `docx:document:readonly`，需要在 `.env` 中将 `FEISHU_USER_SCOPES` 改为飞书后台**实际已经开通并发布**的用户身份 Scope，例如：

```dotenv
FEISHU_USER_SCOPES=docx:document wiki:node:read wiki:node:create
FEISHU_USER_OAUTH_MODE=confidential_no_pkce
```

如实际后台有不同 Scope 名称，请以后台为准，**不要填没有开通的 Scope**。原先已验证的 confidential 模式可沿用。

随后临时使用 ngrok 8765（分别在两个 CMD 窗口运行）：

```cmd
ngrok http 8765
python -m scripts.oauth_login
```

飞书后台登记的 `FEISHU_OAUTH_REDIRECT_URI` 必须和 ngrok 当前域名一致。成功出现 `PASS: Feishu user authorization` 后，关闭 ngrok。不需要第二次更换飞书应用。

如果当前令牌已含 `docx:document`，则**跳过以上重新授权**。

## 2. 设置知识库与文档的边界

本机 `.env` 仅追加/调整：

```dotenv
FEISHU_ENABLED=true
FEISHU_ALLOWED_SPACE_IDS=你要操作的知识空间ID
FEISHU_ALLOWED_DOCUMENT_IDS=你允许读写的Docx文档ID,测试文档ID
# 普通文档创建位置，可选；无文件夹需求就留空
FEISHU_ALLOWED_FOLDER_TOKENS=
# 单独的可丢弃测试文档，支持直接 /docx/ 或知识库 /wiki/ 分享链接
FEISHU_WRITE_TEST_DOC_URL=https://你企业的域名.feishu.cn/wiki/测试节点Token?fromScene=spaceOverview
# MCP 写操作额外开关，第一次联调可先保持 false
FEISHU_MCP_WRITE_ENABLED=false
```

允许的知识空间 ID 可以在 Wiki 管理页面或开发者接口获取。Wiki 的 `node_token` **不等于**内部 Docx 的 `document_id`：MCP 先通过 `resolve_wiki_doc` 校验节点属于允许的空间，才允许继续访问/编辑对应的 Docx。

**不要把正式面试知识库中的页面作为删除、更新测试对象。**

## 3. 集中进行真实读写联调

如果你的测试文档链接是 /wiki/，可以先执行以下**只读**命令自动获得真正的知识空间 ID（space_id）和底层新版文档 ID（document_id），不用另建普通 Docx：

```cmd
python -m scripts.inspect_wiki_link
```

把输出的 `Wiki space_id` 配置到 `FEISHU_ALLOWED_SPACE_IDS`。**不能把 /wiki/ 后面的 token 填到 `FEISHU_ALLOWED_DOCUMENT_IDS` 充当 Docx ID**。如果使用 /wiki/ 测试，只需把所属空间加入白名单；在实际执行时脚本会先验证节点属于该空间，再访问底层 Docx。文档仍必须属于你可随意更改的独立测试页面。

先执行不联网写入的预览：

```cmd
python -m scripts.full_write_smoke
```

它只检查配置，不会创建或更改文档。确认目标是独立测试文档后：

```cmd
python -m scripts.full_preflight --live
python -m scripts.full_write_smoke --execute
```

在本机输入 `WRITE` 才会执行一次完整流程：

1. 读取最新文档修订号。
2. 追加两个随机标记段落。
3. 读取新块，验证实际内容。
4. 在最新修订号上修改第一个新增块，再读回验证。
5. 删除第二个新增块，再验证它已从根块子列表消失。
6. **保留第一个已经修改的测试段落**，方便在飞书网页人工核对。

所有修改均基于新建的测试内容，不会编辑/删除原文档中已有的块。若某阶段异常，脚本不会自动重复或回滚，因为网络报错时上次修改可能已经生效，必须先人工检查测试文档。

预期最终输出：

```text
PASS: FULL FEISHU USER DOCUMENT READ/WRITE SMOKE.
```

完成后，该企业用户的 Docx API 读、追加、改、删除链路就能确证。Wiki 创建单独使用 `preview_create_wiki_document` 做受控测试。

## 4. 接入现有 MCP（不要再搭新 OAuth）

本次已经把完整工具集接入以下**已有入口**：

- `python -m scripts.local_user_mcp` —— 本机受信任 stdio MCP 客户端。
- `python -m scripts.authenticated_mcp` —— 原独立 OAuth/JWT 保护的 HTTP 入口。
- `python -m scripts.selfhosted_mcp` —— 原实验性本机批准 OAuth HTTP 入口。

**不修改飞书用户授权链路；原匿名 `main.py` 在启用飞书数据时仍拒绝启动。** 注意真实 HTTP OAuth 接入尚需端到端验证，不应将已通过的本地 Feishu API 测试等同于 ChatGPT 插件已经可用。

待对外 MCP 的身份认证确认正常后，才能用 ngrok 转发它的端口 8000；千万别把真实 `user_access_token` 所在服务以 `No authentication` 暴露到公网。

完成 ChatGPT 连接时，写入体验如下：

1. 让 ChatGPT 读取指定知识库，生成修改方案。
2. 用户同意后，ChatGPT 调用 `preview_append_markdown` 等工具生成写入计划。
3. 你在**自己电脑**执行 `python -m scripts.approve_write`，看到完整文本，确认后输入 `APPROVE`。
4. ChatGPT 调用 `execute_approved_write(plan_id)`，读回核对结果。

`FEISHU_MCP_WRITE_ENABLED=true` **只会打开准备/执行接口，不能代替本机批准**。关闭后对外服务只能读取；这和飞书后台的写入 Scope 是两个安全层。

## API 来源

- [飞书新版文档概述](https://open.feishu.cn/document/ukTMukTMukTM/uUDN04SN0QjL1QDN/docs)
- [创建块](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document-block/create)
- [更新块](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document-block/patch)
- [删除块](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document-block/batch_delete)
- [知识库节点创建](https://open.feishu.cn/document/server-docs/docs/wiki-v2/space-node/create)
