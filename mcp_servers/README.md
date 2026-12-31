# mcp_servers/

Two small [MCP](https://modelcontextprotocol.io) servers (a standard way for an AI app to use tools). Each runs on its own, keeps its own data and uses **no AI**. The app is only a client: [`app/mcp_client/`](../app/mcp_client/README.md). Neither folder imports the app, and the app imports neither.

| Server | What it does | Port |
|---|---|---|
| [`tickets/`](tickets/README.md) | Raise, look up and update IT support tickets | 8001 |
| [`documents/`](documents/README.md) | Keep, read and revise a person's files; hand them out as Word or Markdown | 8002 |

## How the app proves who is asking

- For every call, the app makes a **pass**: a token signed with a key that only the app and that one server know. It holds the person's id and role, and lasts one minute.
- The server refuses any other token: another server's, an expired one or a forged one.
- The person's sign-in token is never passed on (the MCP standard forbids it).

The servers check ownership themselves. The model never calls a tool: it writes a draft, and the app calls the tool only after the person presses **Confirm**.

## Run them

Put two keys in `.env` (make each with `python -c "import secrets; print(secrets.token_urlsafe(48))"`):

```
MCP_TICKETS_KEY=...
MCP_DOCUMENTS_KEY=...
```

Then, from the project folder, in two terminals:

```
python -m mcp_servers.tickets.server
python -m mcp_servers.documents.server
```

Leave a key empty and that feature is simply off. They listen only on this computer (`127.0.0.1`).

To run one elsewhere, install its `requirements.txt` and set its variables there. Other MCP clients can't connect yet: that needs a full sign-in setup (OAuth).
