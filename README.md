# Feishu MCP Bridge — Python SDK 2.x

Private **read-only** prototype for accessing selected Feishu Wiki/Docx content from MCP. Current tools: `ping`, `list_wikis`, `list_wiki_nodes`, and `read_document`. OAuth v3 `tenant_access_token` is cached; Wiki/document IDs must be explicitly allowlisted. No editing is enabled yet.

## Run locally (Windows CMD)

```cmd
git clone https://github.com/lingz-1/feishu-mcp-bridge.git
cd feishu-mcp-bridge
git switch feat/feishu-readonly-mcp
python -m pip install -r requirements.txt
copy .env.example .env
python -m pytest -q
python main.py
```

Edit the **local** `.env` with your Feishu App ID/Secret, target `FEISHU_ALLOWED_DOCUMENT_IDS` (underlying Docx `obj_token`, not Wiki `node_token`) and `FEISHU_ALLOWED_SPACE_IDS`. `FEISHU_ENABLED=false` by default; enable only after configuring the allowlists and verifying a trusted local client.

Server endpoint: `http://127.0.0.1:8000/mcp`.

**IMPORTANT SECURITY RESTRICTION:** This prototype does not implement MCP client authentication. **Never expose it through public Cloudflare Tunnel with `FEISHU_ENABLED=true`.** Loopback binding is not a safeguard once forwarded by a tunnel. ChatGPT's “No authentication” connection does not secure the backend. Keep real credentials in a local `.env`, never GitHub. Future deployment requires OAuth-compatible MCP client authentication and approved edit workflows.

The Feishu app's API scopes and resource-specific collaboration permissions are separate. A single shared document does not necessarily grant the app Wiki listing access.

References:
- https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/authentication-management/access-token/tenant_access_token
- https://open.feishu.cn/document/server-docs/docs/wiki-v2/wiki-overview
- https://py.sdk.modelcontextprotocol.io/run/
