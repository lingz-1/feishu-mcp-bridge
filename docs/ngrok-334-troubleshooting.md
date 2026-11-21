# ngrok ERR_NGROK_334 and Feishu MCP restart

When the bridge log reports `ERR_NGROK_334`, the configured public URL is already online via another ngrok endpoint. Do **not** turn on `--pooling-enabled` for this single-user OAuth service.

## Restart behavior

The Windows GUI manages **only** its own supervisor and children. It must not blindly kill every `ngrok.exe` on the machine. Current versions wait for supervisor-owned ngrok children to terminate before restarting, then allow two seconds for remote deregistration. The GUI reports domain conflicts explicitly.

A manually launched ngrok process, another old application installation, a different Windows user's agent, or a remote device can still own the same endpoint. Restarting this installation cannot stop that other agent.

## Identify the conflicting endpoint safely

1. Stop the bridge in its GUI. Check the ngrok dashboard's Endpoints/Agents pages to see whether the **same MCP domain** remains online. Agent Endpoints are tied to their running agents.
2. On the Windows machine, inspect ngrok process command lines in PowerShell:

   ```powershell
   Get-CimInstance Win32_Process -Filter "Name = 'ngrok.exe'" |
       Select-Object ProcessId, CommandLine
   ```

   Confirm that the command line targets the MCP domain reported in the error and that it belongs to an old/duplicate instance. Only then may you stop **that exact process ID** with `Stop-Process -Id <verified_pid>`. Never use `taskkill /IM ngrok.exe /F` because it may terminate an unrelated Feishu OAuth callback or an unrelated tunnel. Do not post command output publicly; arguments may contain local paths or credentials.

3. If no matching process runs locally, check another computer/server and its ngrok agent. The local bridge cannot stop a remote agent.
4. Start the bridge once and verify that `ngrok_mcp` stays running. If the same error repeats, inspect the current ngrok log and connected endpoints instead of launching multiple parallel tunnels.

## Saved settings show true but MCP reports false

The GUI saves settings in `%LOCALAPPDATA%\\FeishuMCP\\.env`. The updated MCP loads that file with precedence over inherited environment variables, and the `feishu_api_capabilities` result reports a non-secret `config_alignment` section. A mismatch can mean the wrong installation/Windows account is running or an older MCP process is still connected.

Do not send API keys, authtokens, encrypted OAuth files, or the full .env to support.
