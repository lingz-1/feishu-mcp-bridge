# Windows 登录自动启动飞书 MCP（单用户）

目标：当前 Windows 用户**登录后**，自动启动已授权的 MCP Server 和固定域名 ngrok 隧道；异常退出后监督程序尝试重新启动。平时不需要手动打开两个 CMD，不需要每次重新连接 ChatGPT。

> 不会在关机、睡眠或用户尚未登录时继续提供在线服务；需要 24×7 远程访问必须迁移到可信的常驻主机。本方案不安装 SYSTEM/管理员服务，因为 OAuth 密钥保存在当前 Windows 用户的凭据管理器中。

## 一次安装（必须在当前稳定分支）

在目前可以正常运行飞书 MCP 的仓库目录执行：

```cmd
git switch feat/chat-confirmed-wiki-deletion
git pull origin feat/chat-confirmed-wiki-deletion
python -m pip install -r requirements.txt
python -m pytest -q tests
```

保留现有的 `.env`、`.secrets`、Windows 凭据管理器和当前的固定 `MCP_PUBLIC_URL`，不要删除任何授权数据库。确保 `ngrok` 已在 PATH，且当前用户的 ngrok 配置已经可以使用该固定域名。

- 若原来的 `ngrok http 8000 --url=你的固定域名` 依赖当前 Windows 用户的默认 ngrok 配置：**无需新增任何配置变量**，后台启动也将使用默认配置。
- 若 MCP 和飞书 OAuth 回调分别使用两个 ngrok 账号，需要把**MCP 账号**实际有效的配置文件路径设置为 `NGROK_MCP_CONFIG`，否则后台 ngrok 可能读错账号。
- `FEISHU_CALLBACK_TUNNEL_ALWAYS_ON` 默认关闭。常规知识库读写不需要常驻飞书重新登录回调隧道；只有明确有此需求时才配置对应独立账号及回调 URL。
- 若同时存在旧版本 supervisor、手动 MCP 或手动 ngrok，**先停止旧进程**。新脚本发现端口被其他进程占用会拒绝接管，不会强制结束或转发到未知程序。

先安装 Windows 当前用户的登录启动项和四个桌面快捷控制脚本：

```cmd
python -m scripts.install_autostart
```

它只创建当前用户 `Startup` 入口及四个桌面 `.cmd` 快捷控制脚本，不需要管理员权限，不会马上停止任何进程。

确认原先两个手动运行窗口的 MCP/ngrok 已停止后，**无需注销即可先试运行**：

```cmd
python -m scripts.manage_service start
python -m scripts.manage_service status
python -m scripts.mcp_connection_check --remote
```

真正验收时，再正常重启电脑、登录相同的 Windows 用户，然后执行：

```cmd
python -m scripts.manage_service status
python -m scripts.check_mcp_oauth_state
python -m scripts.mcp_connection_check --remote
```

最后在 ChatGPT **原有飞书 MCP 连接**中直接调用 `wiki_status`、`wiki_read_page`，不删除连接、不重新授权。以上全部通过才代表“登录自动启动 + 重启免重复授权”完成验收。

## 日常操作

- 登录 Windows：自动尝试启动 MCP + ngrok，正常情况下无需操作。
- 双击桌面 `Start-Feishu-MCP.cmd`：一键启动（已经运行则不重复启动）。
- 双击 `Stop-Feishu-MCP.cmd`：停止经过身份校验、属于本仓库的后台监督程序以及它启动的子进程。
- 双击 `Restart-Feishu-MCP.cmd`：一键重启。
- 双击 `Status-Feishu-MCP.cmd`：查看本地运行状态。

等价 CMD：

```cmd
python -m scripts.manage_service start
python -m scripts.manage_service stop
python -m scripts.manage_service restart
python -m scripts.manage_service status
```

诊断：`.secrets/service_status.json`，`.secrets/logs/mcp.log`，`.secrets/logs/ngrok_mcp.log` 和 `.secrets/logs/supervisor.log`。日志只留本机；分享时先去除敏感字段。

**注意：** 这套管理器仅控制它自己创建的 supervisor 和子进程。不会运行 `taskkill /IM python.exe`、`taskkill /IM ngrok.exe`，也不会自动终止你手动打开的进程。遇到 `port_conflict` 请确认原先 MCP CMD 是否仍运行；遇到 ngrok endpoint/domain conflict，请确认旧 ngrok 隧道是否仍在线。

## 授权为何不会每天重做

- ChatGPT MCP OAuth：注册客户端、未过期 Access/Refresh Token 已经加密落盘，并用当前 Windows 用户的系统凭据库存储密钥。
- MCP Refresh Token：新签发/轮换后有 **30 天闲置有效期**，每次成功刷新都会轮换并延长；已有的旧令牌仍按它先前保存的到期时间，下一次成功刷新才采用新期限。
- 飞书用户 OAuth：仍通过项目原有的 Token Manager 自动刷新，受飞书平台自身有效期、撤销等限制。
- 不变更 `MCP_PUBLIC_URL`、Windows 用户、系统密钥和 OAuth 授权范围；更换这些条件可能需要重新授权。长时间不使用超出 Refresh Token 的有效期，也可能需要重新授权一次。

**不要通过公开匿名 MCP、保存令牌到 .cmd、关闭 OAuth 或跳过删除确认来实现免登录。**

## 取消自动登录启动

```cmd
python -m scripts.install_autostart --uninstall
```

该命令只移除当前 Windows 用户的 Startup 入口，不删除授权或配置，也不停止正在运行的后台进程；如需停止再运行 `python -m scripts.manage_service stop`。
