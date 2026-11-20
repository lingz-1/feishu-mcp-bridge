# 飞书 MCP 长期运行：OAuth 持久化与 Windows 开机自启动

目标：**安装一次，之后登录 Windows 自动恢复 MCP（8000）和 MCP ngrok 隧道**。
无需每天重复 `git pull`、设置 Token、启动 CMD、重新注册插件。

## 现有服务关系（勿混用）

- `8000`：ChatGPT 的 OAuth 保护 MCP Server；必须持续运行。
- `8567`（或本地现有 `FEISHU_OAUTH_CALLBACK_PORT`）：飞书用户 OAuth *重新授权时* 使用的回调端口。普通知识库读写使用之前加密保存的 Feishu Token，并自动刷新，不需要每日启动回调登录程序。
- 两个 ngrok 免费账号的域名和配置要分离。MCP 使用新账号固定域名，飞书回调使用旧账号固定域名。**不能使用同一域名**。

## 唯一一次的部署操作（CMD）

在当前已连通的仓库目录执行，每条命令单独回车：

```cmd
git fetch origin
git switch feat/p0-p1-config-port-hardening
git pull origin feat/p0-p1-config-port-hardening
python -m pip install -r requirements.txt
python -m pytest -q tests
```

测试通过后，保留本地 `.env` 中已经验证可用的：
`FEISHU_ENABLED=true`、`FEISHU_MCP_WRITE_ENABLED=true`、
`MCP_PUBLIC_URL=https://新账号固定域名/mcp`、
`MCP_HOST=127.0.0.1`、`MCP_PORT=8000`、
`FEISHU_OAUTH_REDIRECT_URI` 和飞书凭据等原值。
**不要覆盖 .env，也不要提交 .secrets。**

假设新账号 ngrok 的配置在之前创建的文件
`%USERPROFILE%\ngrok-mcp.yml`，可不加任何新设置。
如果不是该路径，在本地 `.env` 增加：

```dotenv
NGROK_MCP_CONFIG=C:\Users\你的用户名\实际路径\ngrok-mcp.yml
```

若想让**旧账号的飞书回调 ngrok 域名**也在每次 Windows 登录后保持在线（非默认，普通读写不需要），
可选增加（只指向旧账号配置文件，不能使用新账号配置文件）：

```dotenv
NGROK_FEISHU_CONFIG=C:\Users\你的用户名\AppData\Local\ngrok\ngrok.yml
FEISHU_CALLBACK_TUNNEL_ALWAYS_ON=true
```

程序会从现有 `FEISHU_OAUTH_REDIRECT_URI` 推导旧域名，从
`FEISHU_OAUTH_CALLBACK_PORT` 读取回调端口（请保留你实际的 `8567`）。
单独填写 NGROK_FEISHU_CONFIG 并不会自动启动隧道，只有显式设置 FEISHU_CALLBACK_TUNNEL_ALWAYS_ON=true 才会常驻。自动启动此**隧道**不等于自动执行交互式飞书登录；
以后真正需要重新授权时再启动 OAuth 回调监听器。

运行唯一一次安装：

```cmd
python -m scripts.install_autostart
```

它会创建当前 Windows 用户的启动项（不要求管理员权限），
启动程序每次运行时读取本地 `.env`，不再单独保存端口配置快照。
随后只要正常登录该 Windows 用户，后台监督程序就会启动 MCP 和 ngrok，
如果进程意外退出也会等待至少 30 秒后重试。

首次迁移前，请**先关闭原来手动打开的 MCP/对应 ngrok 进程**，
避免抢占 MCP_PORT 配置端口或 ngrok 域名。如检测到 MCP_PORT 已被其他进程占用，后台程序不会结束对方进程，也不会把 ngrok 指向未知程序；诊断状态保存在 `.secrets/service_status.json`。你可以注销再登录来完成首次启动，
不需要每日重复。不要关闭或覆盖已有的 Feishu 凭据。

## 验收

开机登录后，CMD 执行（仅验收时需要，不是日常操作）：

```cmd
netstat -ano | findstr :8000
python -m scripts.mcp_connection_check --remote
```

记录日志在 `.secrets/logs/mcp.log` 和 `.secrets/logs/ngrok_mcp.log`，
不要把含有敏感信息的完整日志公开。

ChatGPT MCP 仍必须选择 **OAuth**，不是 No Authentication。
部署这个版本后，第一次 ChatGPT 连接可能需要**最后一次重新注册/授权**：
之前旧内存模式产生的 Client ID/Refresh Token 无法从已结束进程恢复。
此后只要同一个 Windows 用户、相同固定域名、有效的 Refresh Token、
同一套 Windows 凭据管理器密钥，重启通常无需重新配置插件。

**边界**：用户注销或电脑关机时本地 MCP 不在线，只有 Windows 登录后才会自动启动；
Windows 睡眠/断网时外网调用也会暂时不可用。
本实现不是 24×7 云服务。Refresh Token 仍有有效期（当前 7 天，
如在过期前使用则轮换续期），过久不使用可能需要再次授权。
更换域名、Windows 账号或丢失凭据管理器密钥也需要明确迁移/重新授权，
不会自动回退到匿名模式。

## 取消自启动

```cmd
python -m scripts.install_autostart --uninstall
```

这仅移除登录启动项，不删除 OAuth Token、飞书凭据或当前运行的进程。
