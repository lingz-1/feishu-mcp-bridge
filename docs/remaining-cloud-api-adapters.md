# 剩余云文档 API 适配进度（2026-11-21）

本次在原 `feishu-mcp-bridge` 上扩展，**不新建飞书应用，不重建 OAuth，也不对真实文档自动执行写操作**。

## 已接入工具（代码级）

- 具名 JSON API 共 **103** 个，其中本次新增 **48** 个（清单通过 `feishu_api_list_operations` 实时查看）。
- Wiki：创建/查询空间、节点查找/复制/移动、异步任务查询、现有文档纳入 Wiki、设置修改及成员增删（不提供官方未列出的成员更新/查询及设置读取接口）。
- Base：应用/表/视图/字段/记录的更多读取与批量操作。
- Sheets：工作表属性与结构批量更新。
- Drive：文件/文件夹管理（含 v1 复制、移动、删除）、异步导入导出任务创建及查询。
- Docs：纯文本及子块读取、嵌套块、批量更新、转换块；成员权限读取/修改/撤销、评论更新。
- Slides：使用新版 `/slides_ai/v1/xml_presentations` 及单页、截图 JSON 路由；大型 XML/截图仍受大小上限限制。
- 二进制：`feishu_drive_preview_file_upload` / `feishu_drive_execute_confirmed_file_upload` 支持 Base64 文件通过 multipart 上传，原 `feishu_media_preview_upload` 继续用于文档附件；`feishu_drive_download_export` 下载导出文件。

## GPT 调用举例

1. `feishu_drive_create_export_task`，传入目标文档的 `body_json`（飞书官方 schema），这里只生成写入计划。
2. **展示确切导出目标和参数，由用户另发消息批准后**，使用 `feishu_api_execute_confirmed_write(plan_id, confirmed=true)`。
3. 从返回值获取 ticket，调用 `feishu_drive_get_export_task(identifiers_json='{"ticket":"..."}')`。
4. 当任务状态完成且返回导出文件 token，调用 `feishu_drive_download_export(file_token='...')`。体积超过 512KB 的结果**不能**通过此 MCP 工具返回；改用受信任的流式客户端。

导入任务：先 `feishu_drive_preview_file_upload`（文件 <=2MB，文件夹 token）→ 用户另行确认并执行 → 拿到 file_token 后 `feishu_drive_create_import_task` 预览 → 用户确认并执行 → `feishu_drive_get_import_task` 轮询结果。此流程是**代码接口连接示例**，实际请求 body 必须按飞书当前接口说明填写，不能把“返回了 ticket”等同于文件已经成功转换。

Slides：`feishu_slides_create_presentation` 预览 → 用户确认 → `feishu_slides_add_slide` 预览 → 确认 → `feishu_slides_get_presentation` 读回。对 Wiki 中引用的 Slides，先通过 `feishu_wiki_node_by_token` 获得真实的 `obj_token`。对于 XML 和截图，受 50KB 请求 / 75KB 响应上限约束。

## 安全边界

- 通过现有 ChatGPT MCP OAuth 认证，仍要求 `feishu:read` / `feishu:write`；非 GET 操作仍使用 5 分钟一次性预览确认。执行失败不能无条件重试。
- `FEISHU_ADVANCED_API_ENABLED=true` 才能开启扩展接口；用户/tenant 身份分离，tenant 另需 `FEISHU_ADVANCED_TENANT_ENABLED=true`。上传/下载仅使用**用户身份**。
- 飞书开发者后台开通 API Scope ≠ 用户 OAuth 令牌已经含该 Scope ≠ 对具体文档有 ACL。任何一个缺失都会拒绝。
- 不读取本地路径、不支持任意网络 URL，不输出 OAuth 令牌。
- 文件上传小于等于 2MB；下载小于等于 512KB。批量分片、超大文件、复杂 HTML 导出、全量事件生态以及 Mindnote 暂未适配。
- **已进行部分真实飞书用户身份联调（2026-11-21）**；尚未进行全量逐接口验收。既有测试仍不能证明所有权限或接口可用。

## 2026-11-21 真实 API 联调记录

- 实际成功：`feishu_wiki_list_spaces`、`feishu_wiki_get_space`、`feishu_wiki_list_nodes`、`feishu_wiki_get_node`、`feishu_wiki_node_by_token`、`feishu_wiki_list_members`。
- 实际成功：`feishu_docx_get_document`、`feishu_docx_list_blocks`、`feishu_docx_get_block`、`feishu_docx_list_child_blocks`、`feishu_docx_get_raw_content`（使用独立联调 Docx）。
- 实际成功：`feishu_drive_get_root_folder`、`feishu_drive_list_files`（返回空目录）、`feishu_drive_list_folder`、`feishu_drive_get_statistics`、`feishu_docs_get_permission_settings`、`feishu_docs_list_permission_members`、`feishu_docs_list_comments`。
- 实际成功：通用 `feishu_api_read(GET /drive/v1/permissions/{token}/members/auth, {type:docx, action:view})` 返回 `auth_result=true`。
- **已纠正错误路由**（它们曾在真实调用时返回非 JSON，不能算通过）：
  - 移除未记录的 `GET /bitable/v1/apps`（所谓 `base_list_apps`）。替换为已记录的 `PUT /bitable/v1/apps/{app_token}`（`base_update_app`），只有明确获得用户确认后才会执行；已存在 `base_get_app` 可读取单个多维表格。
  - 将未经证实的 `GET /drive/v1/permissions/{token}/members/{member_id}`（`docs_get_permission_member`）替换为 `GET /drive/v1/permissions/{token}/members/auth`（`docs_check_permission`）。需要在 query 中传 `type` 和 `action`，并已在真实用户身份调用验证。
  - 将未经证实的 `GET /drive/v1/files/{file_token}/subscriptions`（`docs_list_comment_subscriptions`）替换为 `GET /drive/v1/files/{file_token}/subscriptions/{subscription_id}`（`docs_get_comment_subscription`）。尚无真实订阅 ID，未验证成功响应。
- 新增非 JSON HTTP 错误诊断：仅返回 HTTP 状态码和经筛选的响应媒体类型，**绝不回显响应正文或授权信息**。
- **未进行真实创建**：Base / Sheets / Slides 缺少现成可用的测试资源；对应创建接口已检查预览机制，但生成预览不等于远端执行。非 GET 实际执行必须逐项获得聊天中的额外明确同意。
- 租户身份扩展仍禁用。事件接收器未启用，因此事件相关工具不视为真实成功。

## 2026-11-21 Wiki 原生 Base / Sheets 实测补充

- 真实通过 Wiki API 在允许的知识空间内分别创建了 bitable、sheet 类型页面，并从 Wiki 树读回对应 obj_token。
- Base 实测成功：应用元数据、数据表列表、字段列表、视图列表、单个视图、记录列表、单个记录、文档权限。
- Sheets 实测成功：工作簿元数据、工作表列表、单表属性、单元格范围 A1:C5 读取、文档权限。
- Base 两条具名 GET 路由返回 HTTP 404 并查无官方对应接口，因此删除了 feishu_base_get_table 和 feishu_base_get_field。真实元数据可通过已验证的 feishu_base_list_tables、feishu_base_list_fields 根据 ID 过滤。
- 真正向 Base 写记录、向 Sheets 写单元格仍等待用户对具体写入请求的额外确认。预览成功不等于写入成功。

## 实机验证建议

在一份**可丢弃的测试知识库/测试文档**中，从只读和创建开始，逐类测试；删除、转移所有权、权限变更和批量覆盖必须逐次明确批准。不要用正式知识库做删除联调。

```cmd
git pull
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.mcp_connection_check --remote
```

参考：
- [Wiki API 概览](https://open.feishu.cn/document/server-docs/docs/wiki-v2/wiki-overview)
- [Drive 导入 API](https://open.feishu.cn/document/server-docs/docs/drive-v1/import_task/create)
- [Drive 导出 API](https://open.feishu.cn/document/server-docs/docs/drive-v1/export_task/create)
- [Drive 上传媒体 API](https://open.feishu.cn/document/server-docs/docs/drive-v1/media/upload_all)
