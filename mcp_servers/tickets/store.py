"""Where tickets are kept: one SQLite file (a database in a single file). Each call opens its own connection."""
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
create table if not exists tickets (
  id integer primary key autoincrement,
  owner text not null,
  request_id text not null,  -- the same request sent twice gives one ticket
  title text not null,
  description text not null,
  category text not null,
  affected text not null,
  workaround integer not null,
  security integer not null,
  priority text not null,
  status text not null default 'open',
  created_at text not null,
  updated_at text not null,
  unique (owner, request_id)
);
create table if not exists events (  -- the history of a ticket: who did what, and when
  id integer primary key autoincrement,
  ticket_id integer not null references tickets (id) on delete cascade,
  at text not null,
  author text not null,
  role text not null,
  kind text not null,
  text text not null
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as con, con:
            con.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("pragma foreign_keys = on")
        return con

    def create(self, owner: str, role: str, request_id: str, fields: dict, priority: str) -> int:
        with closing(self._connect()) as con, con:
            moment = now()
            row = {**fields, "owner": owner, "request_id": request_id, "priority": priority, "created_at": moment, "updated_at": moment}
            added = con.execute(f"insert or ignore into tickets ({', '.join(row)}) values ({', '.join('?' * len(row))})", list(row.values()))
            if not added.rowcount:  # this request already made its ticket
                return con.execute("select id from tickets where owner = ? and request_id = ?", (owner, request_id)).fetchone()["id"]
            self._event(con, added.lastrowid, owner, role, "created", f"Raised with priority {priority}")
            return added.lastrowid

    def get(self, number: int) -> dict | None:
        with closing(self._connect()) as con:
            row = con.execute("select * from tickets where id = ?", (number,)).fetchone()
            if row is None:
                return None
            events = con.execute("select at, author, role, kind, text from events where ticket_id = ? order by id", (number,)).fetchall()
        return {**_ticket(row), "events": [dict(event) for event in events]}

    def find(self, owner: str | None, status: str | None, limit: int) -> list[dict]:
        where, values = ["1 = 1"], []
        if owner is not None:
            where.append("owner = ?")
            values.append(owner)
        if status:
            where.append("status = ?")
            values.append(status)
        with closing(self._connect()) as con:
            rows = con.execute(f"select * from tickets where {' and '.join(where)} order by updated_at desc, id desc limit ?", [*values, limit]).fetchall()
        return [_ticket(row) for row in rows]

    def change(self, number: int, author: str, role: str, fields: dict, events: list[tuple[str, str]]) -> None:
        with closing(self._connect()) as con, con:
            row = {**fields, "updated_at": now()}
            con.execute(f"update tickets set {', '.join(f'{name} = ?' for name in row)} where id = ?", [*row.values(), number])
            for kind, text in events:
                self._event(con, number, author, role, kind, text)

    def forget(self, owner: str) -> int:
        """Delete this person's tickets. What they wrote on other people's tickets stays, without their id."""
        with closing(self._connect()) as con, con:
            con.execute("pragma secure_delete = on")  # overwrite the deleted text, not only unlink it
            removed = con.execute("delete from tickets where owner = ?", (owner,)).rowcount
            con.execute("update events set author = '' where author = ?", (owner,))
            return removed

    @staticmethod
    def _event(con, number: int, author: str, role: str, kind: str, text: str) -> None:
        con.execute("insert into events (ticket_id, at, author, role, kind, text) values (?, ?, ?, ?, ?, ?)", (number, now(), author, role, kind, text))


def _ticket(row: sqlite3.Row) -> dict:
    ticket = dict(row)
    ticket.pop("request_id")
    ticket["number"] = ticket.pop("id")
    ticket["workaround"], ticket["security"] = bool(ticket["workaround"]), bool(ticket["security"])
    return ticket
