"""Where documents are kept: one SQLite file. Every change is a new version. A document is forgotten some hours after its last change."""
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
create table if not exists documents (
  id text primary key,
  owner text not null,
  request_id text,  -- the same request sent twice gives one document
  changed_at text not null,
  unique (owner, request_id)
);
create table if not exists versions (
  document_id text not null references documents (id) on delete cascade,
  version integer not null,
  title text not null,
  content text not null,
  created_at text not null,
  primary key (document_id, version)
);
"""


class Store:
    def __init__(self, path: str | Path, hours: float):
        self.path, self.keep = Path(path), timedelta(hours=hours)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as con, con:
            con.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("pragma foreign_keys = on")
        con.execute("pragma secure_delete = on")  # a forgotten document is overwritten, not only unlinked
        return con

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def purge(self) -> None:
        cutoff = (datetime.now(timezone.utc) - self.keep).isoformat()
        with closing(self._connect()) as con, con:
            con.execute("delete from documents where changed_at < ?", (cutoff,))

    def create(self, owner: str, request_id: str | None, title: str, content: str) -> str:
        document_id = secrets.token_urlsafe(12)
        with closing(self._connect()) as con, con:
            added = con.execute("insert or ignore into documents (id, owner, request_id, changed_at) values (?, ?, ?, ?)", (document_id, owner, request_id, self._now()))
            if not added.rowcount:  # this request already made its document
                return con.execute("select id from documents where owner = ? and request_id = ?", (owner, request_id)).fetchone()["id"]
            self._add_version(con, document_id, 1, title, content)
        return document_id

    def get(self, document_id: str, owner: str, version: int | None = None) -> dict | None:
        """The newest version (or the one asked for) of this person's document, or None."""
        which = "" if version is None else " and v.version = ?"
        with closing(self._connect()) as con:
            row = con.execute(
                "select d.id as document_id, v.version, v.title, v.content from documents d join versions v on v.document_id = d.id"
                f" where d.id = ? and d.owner = ?{which} order by v.version desc limit 1",
                [document_id, owner, *([] if version is None else [version])],
            ).fetchone()
        return dict(row) if row else None

    def update(self, document_id: str, title: str, content: str) -> int:
        with closing(self._connect()) as con, con:
            con.execute("begin immediate")  # two changes at once must not both take the same version number
            version = con.execute("select max(version) from versions where document_id = ?", (document_id,)).fetchone()[0] + 1
            self._add_version(con, document_id, version, title, content)
            con.execute("update documents set changed_at = ? where id = ?", (self._now(), document_id))
        return version

    def forget(self, owner: str) -> int:
        with closing(self._connect()) as con, con:
            return con.execute("delete from documents where owner = ?", (owner,)).rowcount

    def _add_version(self, con, document_id: str, version: int, title: str, content: str) -> None:
        con.execute("insert into versions (document_id, version, title, content, created_at) values (?, ?, ?, ?, ?)", (document_id, version, title, content, self._now()))
