# 飞书 MCP：Windows 图形化管理

**日常只使用一个界面，不用分别操作 MCP/ngrok 或四个命令行脚本。**

## 首次打开

在原来的项目目录更新并运行一次：

```cmd
git switch feat/chat-confirmed-wiki-deletion
git pull origin feat/chat-confirmed-wiki-deletion
python -m pip install -r requirements.txt
python -m pytest -q tests
python -m scripts.feishu_mcp_gui
```

打开后点击 **安装应用快捷方式**。安装后可从桌面或开始菜单的 **Feishu MCP** 图标打开，也可以右键固定到任务栏；不会出现 CMD 黑框。该入口是 Windows 原生 `.lnk` 应用快捷方式，仍依赖原项目目录和 Python 环境，并非独立打包的 `.exe`。

## 窗口功能

| 界面操作 | 效果 |
|---|---|
| **启动** | 启动经过身份检查的后台 MCP 和 ngrok |
| **停止** | 安全停止这个管理器启动的进程，不影响其他 Python/ngrok |
| **重启** | 安全重启 MCP 和 ngrok，保留本机 OAuth 持久化凭据 |
| **登录 Windows 后自动启动** | 勾选才安装启动项，取消勾选立即卸载启动项 |
| **检查公网连接** | 只读检查 OAuth 公共资源发现，无需暴露令牌 |
| **刷新状态** | 显示进程、端口冲突及加密 OAuth 授权状态 |
| **打开日志** | 打开本地日志目录，用于排查错误 |
| **安装应用快捷方式** | 创建桌面及开始菜单的 Windows 应用入口，并安全清理已识别的旧桌面 CMD 入口 |

新建 ChatGPT MCP 连接时，窗口会提示“待确认授权”。点击 **确认新连接授权**，核对客户端、回调地址与 `feishu:read` / `feishu:write` 权限，然后在弹窗中明确确认。**无需再执行 `python -m scripts.approve_mcp_login`**；正常已授权连接和普通文档读写都不需要再次批准。登录请求仅有短时有效期，过期请重新发起。

窗口的“运行中”只证明 MCP/ngrok 进程存在，不等于已完成端到端验证。首次使用或者重启电脑后，仍可点击**检查公网连接**，并在 ChatGPT 原有 MCP 连接中调用 `wiki_status`。

## 避免与以前的手动运行冲突

第一次按**启动**之前，请先在原 CMD 窗口自行停止以前手动运行的 MCP 和 ngrok。GUI **不会强制杀掉**任何无关进程。看到 8000 端口冲突时先关闭旧 MCP；看到 ngrok 域名冲突时先关闭旧隧道。

后台将使用当前 Windows 用户已经配置的默认 ngrok 账号。若固定域名属于另一个 ngrok 账号，请确保本地 `.env` 的 `NGROK_MCP_CONFIG` 指向对应配置文件，不要改动 `MCP_PUBLIC_URL`。

`.env`、`.secrets`、Windows 凭据管理器密钥、ChatGPT 注册 ID 和既有飞书读写授权保持不变。后台进程意外退出后会尝试重启，不会再要求用户每天打开两个 CMD。

## 授权和在线时间

ChatGPT OAuth 客户端注册、Access/Refresh Token 均加密持久化。新签发的 MCP Refresh Token 有 **30 天闲置有效期**，成功刷新时自动轮换续期；旧令牌维持先前已保存的到期时间。过期、主动撤销、更换域名或 Windows 用户仍可能要求重新授权。飞书用户的 OAuth Token 另有其平台自身有效期。

勾选登录自启动后会使用无命令行窗口的 Windows 启动快捷方式。已有旧版自启动 `.cmd` 会在确认属于本项目后安全迁移，不会修改 OAuth 凭据。

这个部署在**Windows 登录后**提供服务；电脑关机、睡眠或尚未登录时暂时离线。需要全天候访问应换为可信的常驻主机，不能靠跳过 OAuth 来解决。

程序日志在 `.secrets/logs/`；不要把访问令牌或未脱敏日志上传到公开仓库。
