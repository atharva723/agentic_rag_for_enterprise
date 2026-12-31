"""What the app asks the tickets server (mcp_servers/tickets): one function for each of its tools.
The server itself decides, from the pass, who may see or change a ticket."""
from app.mcp_client import connection

SERVER = "tickets"


def create(user, **ticket) -> dict:
    """ticket: request_id, title, description, category, affected, workaround, security. The server sets the priority."""
    return connection.call_tool(SERVER, user, "create_ticket", **ticket)


def get(user, number: int) -> dict:
    """One ticket with its history."""
    return connection.call_tool(SERVER, user, "get_ticket", number=number)


def find(user, *, everyone: bool = False, status: str | None = None, limit: int = 20) -> list[dict]:
    """This person's tickets, or everyone's (staff only), the most recently changed first."""
    only = {"status": status} if status else {}
    return connection.call_tool(SERVER, user, "list_tickets", everyone=everyone, limit=limit, **only)["tickets"]


def update(user, number: int, **change) -> dict:
    """change: status, priority, comment. What is allowed depends on the person's role."""
    return connection.call_tool(SERVER, user, "update_ticket", number=number, **change)


def delete_all(user) -> None:
    """Every ticket this person raised."""
    connection.call_tool(SERVER, user, "delete_my_data")
