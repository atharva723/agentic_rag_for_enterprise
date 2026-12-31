# mcp_client/

The app's side of the two [MCP servers](../../mcp_servers/README.md). Nothing else in the app talks to them.

| File | What is in it |
|---|---|
| `connection.py` | How a call is made: the one-minute pass, errors, downloads. The only file that uses the MCP library |
| `tickets.py` | What can be asked of the tickets server: create, get, find, update, delete_all |
| `documents.py` | What can be asked of the documents server: create, upload, read, update, download, delete_all |

`McpRefused` means the server said no (its words are safe to show). `McpDown` means it is off or not running.

## Who uses it

| When | File |
|---|---|
| The assistant drafts a ticket or looks tickets up | [`agent/nodes/tickets.py`](../agent/nodes/tickets.py) |
| The assistant reads or writes a document | [`agent/nodes/files.py`](../agent/nodes/files.py) |
| A person presses Confirm, attaches or downloads a file; staff work on tickets | [`api/actions.py`](../api/actions.py) |
| An account is deleted or its data downloaded | [`api/account.py`](../api/account.py) |
