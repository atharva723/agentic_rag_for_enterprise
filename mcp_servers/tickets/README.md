# tickets/

An IT ticket server. Run: `python -m mcp_servers.tickets.server` (see [the folder above](../README.md)).

- `server.py` - the tools and the pass check.
- `store.py` - its database, one SQLite file.
- `test_tickets_server.py` - runs the real server on a free port.
- `requirements.txt` - what it needs.

## Tools

| Tool | What it does |
|---|---|
| `create_ticket` | New ticket. The same `request_id` sent twice gives one ticket |
| `get_ticket` | One ticket with its history |
| `list_tickets` | Your tickets; staff can ask for everyone's |
| `update_ticket` | Comment, or change status or priority |
| `delete_my_data` | Delete your tickets (used when an account is deleted) |

## Rules

- **Priority follows the company guide**, the server works it out: security or a whole site or many users = P1, a team = P2, one person with no other way to work = P3, with one = P4.
- **The person who raised it** can comment, close it, and reopen it once resolved or closed.
- **Staff** can set any status and priority.
- Someone else's ticket looks like it does not exist.

## Settings

`MCP_TICKETS_KEY` (required), `TICKETS_DB` (default `data/tickets.db`), `MCP_TICKETS_HOST`, `MCP_TICKETS_PORT` (8001).
