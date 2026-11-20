## 目录读取权限（99991679 的排查）

**知识空间只配置 space_id，并不代表当前用户令牌已经获准读取整个知识库的目录。** 飞书的 `/wiki/v2/spaces/{space_id}/nodes` 接口要求用户身份具有 **`wiki:wiki:readonly`（查看知识库）或 `wiki:wiki`（查看、编辑和管理知识库）**。仅授权 `wiki:node:read` 可能能够解析单页，但不足以列出完整知识库目录。

先在本机执行：

```cmd
python -m scripts.full_preflight
```

核对输出的 **Saved token scope list**。如果缺少 `wiki:wiki:readonly` 和 `wiki:wiki`，先确认飞书开放平台**用户身份权限**中对应权限已开通、发布；然后把实际已开通的 Scope 添加到已有 `FEISHU_USER_SCOPES`，保留你的 Docx 编辑权限和 `offline_access`。例如，在已开通 `wiki:wiki` 的情况下：

```dotenv
FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access
```

**配置权限后需按原来的 8765 端口 OAuth 流程重新授权一次，旧令牌不能自行扩大 Scope：**

```cmd
ngrok http 8765
```

另一个终端：

```cmd
python -m scripts.oauth_login
python -m scripts.full_preflight
python -m scripts.workspace_check
```

如果你只开通了 `wiki:wiki:readonly`，应将该 Scope 添加进去；知识空间目录浏览与 Docx 正文修改能力是两类权限，**创建/重命名 Wiki 页面还需相应写入 Scope**。不必重新创建应用、重新查询文档 ID、修改知识空间 ID，也不必更换已有 7 天 `offline_access` 刷新机制。若只是 scope 重新授权，刷新凭证会由飞书重新签发并保存。

---

# 正式使用：读写一体（不是只读）

已验证用户身份下的 Wiki 目录浏览，以及空间模式下的真实页面创建、
追加、替换、读回后，正式 MCP 应保留完整的飞书用户读写 Scope。
**不要把 `FEISHU_USER_SCOPES` 配成 `docx:document:readonly wiki:wiki:readonly` 来启动编辑功能。**

```dotenv
FEISHU_ENABLED=true
FEISHU_ALLOWED_SPACE_IDS=你的知识空间ID
FEISHU_USER_SCOPES=docx:document wiki:wiki offline_access
FEISHU_MCP_WRITE_ENABLED=true
```

加上现有的 App ID / Secret、此前已经成功的用户 OAuth 回调设置，就构成
正式 Wiki 读写模式。`FEISHU_MCP_WRITE_ENABLED=true` **只配置一次**，
不需要为日常创建、追加、替换和重命名手动输入 `WRITE`。
`python -m scripts.workspace_check` 只是目录诊断命令，默认不修改已有页面；
其只读输出不代表 MCP 只能读取。明确运行 `--demo` 可自动执行一次独立测试页的创建/编辑/读回，亦不再询问 `WRITE`。

日常文档删除仍保留单独审批，防止不可逆误删；现有的
飞书用户 OAuth 和 ChatGPT MCP OAuth 不需要因本次改动重做，只在实际新增
权限范围、首次连接或凭证失效时按原有流程处理。

---

# 飞书 MCP：知识空间模式（推荐）

本模式面向“在 ChatGPT 里直接管理飞书面试问答知识库”。**仅授权知识空间，不为每篇文档配置 ID/URL，也不为普通修改逐次使用终端确认。**

## 一、只做一次的配置

复用已经成功的企业飞书用户 OAuth（`offline_access` 自动刷新）。在本地 `.env` 中，原有 App ID、Secret、用户 OAuth 参数保持不变。正式知识空间模式只需要设置以下**资源和行为**配置：

```dotenv
FEISHU_ENABLED=true
FEISHU_ALLOWED_SPACE_IDS=这里填写你允许 ChatGPT 管理的知识空间ID
FEISHU_MCP_WRITE_ENABLED=true
```

`FEISHU_ALLOWED_SPACE_IDS` 可以用逗号分隔多个知识空间；**不需要配置 `FEISHU_ALLOWED_DOCUMENT_IDS`、`FEISHU_DOC_URL`、`FEISHU_WRITE_TEST_DOC_URL` 或任何内部文档链接**。原先本地 `.env` 中有这些字段可以留着用于旧诊断脚本，但推荐的 Wiki 工具不会使用它们作为访问边界。

如果忘记空间 ID，可以使用以前已经成功的 `python -m scripts.inspect_wiki_link` 命令从一个 Wiki 链接只读查一次。之后再增加、删除、改名页面，不需要重新配置。

`FEISHU_MCP_WRITE_ENABLED=true` 是本地一次性开启“日常写入”的开关，不是授权绕过。实际写入仍必须来自：
- 受信任的本机 stdio MCP 客户端；或
- 已通过独立 OAuth 登录、且同时具有 `feishu:read` 与 `feishu:write` 作用域的 ChatGPT MCP 会话。

**不要**把持有真实飞书 Token 的 MCP 8000 端口用 No authentication 的 ngrok/Cloudflare 隧道直接暴露。正式远程接入必须先验证 ChatGPT OAuth，且这层身份验证独立于飞书用户 OAuth。

## 二、一次性检查知识空间

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.workspace_check
```

`workspace_check` 只做只读目录遍历，打印知识空间数量、页面数量和部分相对路径，不打印访问令牌，不修改任何文档。

需要验证“不配置文档 ID 的新建/追加/替换/读回”全流程时，可以选择在一个**专用测试知识空间**中运行：

```cmd
python -m scripts.workspace_check --demo
```

此命令**会创建真实的测试页面**。显式传入 `--demo` 就代表请求执行这次独立测试页的写入，**不会再要求输入 `WRITE`**；它不会修改已有页面。日常在已授权 MCP 中创建、追加、修改、重命名也不需要运行脚本或终端确认。删除段落仍保留独立的本机审批保护。

## 三、ChatGPT 里如何直接说

以下是典型请求，**都不需要提供文档 ID 或 Wiki URL**：

> 帮我找到飞书知识库里有关“线程池”的页面，列出其目录路径。

MCP 自动从你允许的知识空间遍历目录，包含嵌套页面；返回标题和完整相对路径。

> 读取“Java/并发/线程池”，帮我整理有哪些面试高频问题。

读取前重新获取当前 Wiki 节点元数据，校验该页面仍属于配置的知识空间，然后解析其真实 Docx ID。

> 在“Java/并发”下面新建一页“volatile”，并写入以下介绍……

自动定位父级页面 → 创建 Wiki Docx → 追加简单 Markdown 内容，一次工具调用完成；如果内容写入失败，会明确报告“页面可能已创建”，避免自动重复新建。

> 在“Java/并发/线程池”末尾补充一个“线程池拒绝策略”的二级标题和要点。

自动定位文档、读取当前修订号、追加块。你不需要提供 `document_id` 或 `revision_id`。

> 把“Java/并发/线程池”中“线程池可以复用线程”改成“线程池可以复用并管理工作线程”。

自动定位唯一匹配的简单文本块并执行带版本检查的替换，保留单个文本段落已有的基本文字样式。若内容出现多次或为复杂富文本，**拒绝猜测修改位置**。

> 将“Java/并发/线程池”改名为“线程池原理与实战”。

自动找到页面并修改知识库节点标题。

## 四、简化工具与安全规则

| MCP 工具 | 使用时要提供的内容 | 行为 |
|---|---|---|
| `wiki_find_pages` | 关键词，可留空浏览 | 自动遍历允许的知识空间 |
| `wiki_read_page` | 页面标题或路径 | 读取正文，自动解析底层 Docx |
| `wiki_read_page_blocks` | 页面标题或路径 | 获取结构化块用于定位/理解内容 |
| `wiki_create_page` | 标题、可选父级路径与内容 | 新建知识库页面并可写入正文 |
| `wiki_append_page` | 标题/路径、要追加的内容 | 直接追加 |
| `wiki_replace_text` | 标题/路径、原文、替换文字 | 唯一匹配后修改 |
| `wiki_rename_page` | 标题/路径、新标题 | 改名 |
| `wiki_preview_delete_paragraph` | 标题/路径、要删除的完整段落 | 仅准备删除计划，不立即删除 |
| `wiki_execute_approved_deletion` | 删除计划 ID（由工具产生） | 执行一次本机批准的删除 |

文档内**普通新增、追加、替换、改名都不需要每次在 CMD 中批准**。删除一个完整段落仍需要先在本机执行一次 `python -m scripts.approve_write`，以防模型误操作；完整文档/知识空间的批量删除没有开放。

**安全边界**：每次读写都必须从已批准的 Wiki 空间目录中找文档，随后再次 GET 当前节点校验所属空间和底层对象 ID；快捷方式不自动跳转；重名页面必须提供完整相对路径。改写操作自动使用当前文档修订号，版本冲突、复杂富文本混合块和不完整分页均拒绝执行。

**支持内容**：简单文本段落、一级到三级标题、无序列表、有序列表和引用；不承诺直接转换图片、表格、代码块、附件等完整富文本结构，避免损坏原始面试资料。飞书应用本身还须对指定知识空间和文档拥有实际编辑权。

## 五、MCP 服务启动

已经成功创建并测试过 ChatGPT OAuth 的用户可继续使用现有认证方式。**只在已启用并测试身份验证的环境**运行：

```cmd
python -m scripts.selfhosted_mcp
```

若采用开发阶段的自建 OAuth，启动前要在 `.env` 设置一次 `MCP_PUBLIC_URL=https://你的固定HTTPS地址/mcp`，并使用 TLS 隧道把它转发到本机 8000。启动时 `FEISHU_MCP_WRITE_ENABLED=true` 才会把 `feishu:write` 纳入**首次** ChatGPT MCP OAuth 同意范围；已存在的只读 MCP 会话不能升级权限，需重新连接一次。首次连接仍由本机 `python -m scripts.approve_mcp_login` 批准，**之后日常写入不再需要 CMD 批准**。

本仓库自建 OAuth 服务器目前仍是**开发验证用、单用户实现**：ChatGPT 客户端注册和未过期授权已使用 OS 凭据库密钥加密持久化，正常重启应恢复连接。仍需在真实 ChatGPT 客户端验证重启后无须再次批准；正式公网长期运行还需审计和端到端安全验证。不能仅凭本机 Feishu API 联调成功就宣布 ChatGPT 远程 MCP 已经联通。

最终使用目标：一次配置知识空间 + 一次账户连接，此后直接在 ChatGPT 中使用标题/路径管理其中的文档。
