# Feishu MCP Bridge

在 Windows 上运行一个带 OAuth 保护的 MCP 服务，让 ChatGPT 直接读取、创建和编辑你授权的**飞书知识库**。已实测 Wiki / Docx 读写，以及在知识库中创建并读取 Base 多维表格和 Sheets 电子表格。

**普通用户直接安装 Windows 版，不需要 Python、Git 或命令行。**

- [下载 Windows 安装包（FeishuMCP-Setup.exe）](https://github.com/lingz-1/feishu-mcp-bridge/releases/tag/windows-preview)
- [便携版（FeishuMCP-Portable.zip）](https://github.com/lingz-1/feishu-mcp-bridge/releases/tag/windows-preview)
- [详细安装、迁移和授权排障](docs/windows-installer.md)

## 部署前准备

- Windows 10 / 11、飞书账号、支持自定义 MCP 连接的 ChatGPT 账号。
- 一个可以创建**企业自建应用**并访问目标知识库的飞书账号。
- 已安装的 [ngrok](https://ngrok.com/) 和 **两个不同的固定 HTTPS 域名**：一个用于 MCP，一个用于飞书 OAuth 回调。ngrok 不包含在安装包内。
- 电脑运行并联网时，ChatGPT 才能通过该本地服务访问飞书。

## 第 1 步：安装程序

1. 打开 [Releases](https://github.com/lingz-1/feishu-mcp-bridge/releases/tag/windows-preview)，下载 `FeishuMCP-Setup.exe` 并安装。
2. 从桌面或开始菜单打开 **飞书 MCP**；首次启动会出现配置向导。
3. 如果你是从旧版升级，**先停止旧服务**，保留原有 `.env`、`.secrets`、ngrok YAML 和 Windows 用户凭据。不要先删除旧数据。

## 第 2 步：创建飞书应用

1. 打开 [飞书开放平台](https://open.feishu.cn/) → 创建**企业自建应用**。
2. 在应用「凭证与基础信息」中找到 `App ID`、`App Secret`。
3. 在应用权限管理中申请并开通需要的**用户身份权限**，发布应用。知识库基本读写至少需要相应的 Wiki、Docx 读写权限和 `offline_access`；如需 Base / Sheets，再启用相应用户权限。
4. 在飞书应用的安全设置中登记**飞书 OAuth 回调地址**，格式为 `https://你的飞书回调固定域名/feishu/oauth/callback`。
5. 在目标飞书知识库中确认该用户能访问、编辑，并准备知识空间 ID（`space_id`）。

> 在开放平台开通权限后，仍需由用户在后面的 OAuth 授权步骤中实际同意。已有旧令牌不会因为后台新增了 Scope 就自动扩大权限。

## 第 3 步：配置两条 ngrok 隧道

1. 在 ngrok 控制台准备两个固定 HTTPS 域名：**MCP 域名**用于连接 ChatGPT，**飞书回调域名**用于完成用户授权。
2. 在本机分别创建以下两个文件。把 `YOUR_...` 占位符替换为对应 ngrok 账号的真实 authtoken。

`ngrok-mcp.yml`：

```yaml
version: 3
agent:
  authtoken: YOUR_MCP_NGROK_AUTHTOKEN
```

`ngrok-feishu.yml`：

```yaml
version: 3
agent:
  authtoken: YOUR_FEISHU_NGROK_AUTHTOKEN
```

两条域名如果属于不同的 ngrok 账号，**不能混用 authtoken**。请保留 `authtoken` 前面的两个半角空格。真实密钥只保存在本机，不要提交到 GitHub。

## 第 4 步：填写配置并启动

打开 **飞书 MCP → 配置 .env**（或首次配置向导），依次填入：

| 配置 | 填写内容 |
| --- | --- |
| 飞书 App ID / Secret | 第 2 步获取的凭证 |
| 允许访问的知识空间 ID | `FEISHU_ALLOWED_SPACE_IDS`，一个或多个 `space_id` |
| MCP 公网地址 | `MCP_PUBLIC_URL=https://你的MCP固定域名/mcp` |
| 飞书 OAuth 回调地址 | `FEISHU_OAUTH_REDIRECT_URI=https://你的飞书回调固定域名/feishu/oauth/callback` |
| MCP ngrok 配置 | `NGROK_MCP_CONFIG` 指向 `ngrok-mcp.yml` 的本机路径 |
| 飞书 ngrok 配置 | `NGROK_FEISHU_CONFIG` 指向 `ngrok-feishu.yml` 的本机路径 |

确认飞书功能和知识库写入已开启（对应 `FEISHU_ENABLED=true`、`FEISHU_MCP_WRITE_ENABLED=true`）。需要 Base、Sheets 等扩展云文档 API 时，再按需启用 **「允许 GPT 使用扩展云文档 API」**；这个模式可能访问所选知识空间之外、但用户本身有权限的云文档。

依次点击 **保存配置 → 启动 → 检查公网连接**。MCP 服务默认在本机 `127.0.0.1:8000` 运行，由管理界面启动和管理 ngrok；不要另外启动占用同一固定域名的隧道。

## 第 5 步：完成飞书和 ChatGPT 两套授权

1. 在飞书 MCP 管理界面点击 **重新授权飞书**，浏览器中按飞书官方页面完成用户授权。
2. 在 ChatGPT 中添加**自定义 MCP 连接**，服务器 URL 使用第 4 步填写的 `MCP_PUBLIC_URL`。
3. 认证方式选择 **OAuth**，**不要选择 No authentication / 匿名连接**。
4. 返回本机飞书 MCP 管理界面，点击 **确认新连接授权**，核对客户端和权限后批准。
5. 回到 ChatGPT，打开这个连接，确认能够发现 Wiki 读取、创建和编辑工具。

飞书用户 OAuth 和 ChatGPT→MCP 的 OAuth **是两套独立授权**。已有有效授权通常可跨重启保留；新增飞书权限、令牌被撤销或无法自动刷新时才需要重新授权。

## 第 6 步：在 ChatGPT 验证

在已连接的聊天中依次尝试：

1. 「检查飞书 MCP 状态，列出可访问的知识库。」
2. 「列出知识库页面，读取其中一篇测试文档。」
3. 「在指定知识库创建一篇测试页面，并读回内容。」

如需验证 Base 或 Sheets，可在**测试知识库或测试页面**中创建多维表格/电子表格，再读取其字段或单元格。不要在正式资料中做删除、覆盖或权限变更测试。

**完成以上步骤即可使用。** 之后可以在飞书 MCP 管理窗口启用 **「登录 Windows 后自动启动」**。电脑关机、睡眠或未登录时，本机服务不会持续在线。

## 常见问题

- **ngrok 域名冲突 / ERR_NGROK_334**：先在管理界面停止服务，再检查是否有旧版 MCP、另一个 ngrok 或第二个 Supervisor 占用相同域名。不要只反复结束 `ngrok.exe`，因为后台管理器可能自动拉起它。
- **ngrok 提示域名属于其他账号**：核对 `NGROK_MCP_CONFIG` / `NGROK_FEISHU_CONFIG` 是否分别指向域名所属账号的 YAML。
- **ChatGPT 报 Client ID not found**：升级或迁移后可使用管理界面的「恢复旧版 ChatGPT OAuth」；旧凭据已丢失或更换了 Windows 用户时通常需要重新连接。
- **知识库能连接但读不到页面**：检查飞书用户权限、知识空间 ID、知识库成员权限，再在 ChatGPT 中实际调用 `wiki_find_pages` / `wiki_read_page`；「检查公网连接」成功不等于飞书授权成功。
- **新增权限后不能调用**：飞书应用先发布新权限，再点击「重新授权飞书」，让新用户 OAuth Token 真正获得所需 Scope。

## 其他文档

- [Windows 安装、授权迁移与详细排障](docs/windows-installer.md)
- [知识空间模式与日常读写](docs/space-only-setup.md)
- [ChatGPT ↔ MCP 联调细节](docs/chatgpt-mcp-integration.md)
- [扩展云文档接口与已验证范围](docs/remaining-cloud-api-adapters.md)

此项目面向个人 Windows 开发/使用场景，尚未经过完整商业化安全审计。**不要公开 App Secret、ngrok authtoken、OAuth Token，也不要将携带真实飞书授权的 MCP 改成匿名公网服务。** 高风险删除和扩展 API 写入仍需按工具流程预览及独立确认。

欢迎通过 [Issues](https://github.com/lingz-1/feishu-mcp-bridge/issues) 反馈问题或通过 Pull Request 提交改进。
