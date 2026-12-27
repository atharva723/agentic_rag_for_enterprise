"""The locked tables in Supabase: the audit trail (supabase/audit_schema.sql) and the evaluation runs (supabase/eval_schema.sql). With check.py, the
only place where the running server uses the secret key.

Why the secret key: the tables are locked. Row-level security is on and there is no policy, and the publishable key and every signed-in
user are refused, so no browser and no user can read or change them. Only our server, with the secret key, can add records, read the
evaluation runs back for the staff portal and delete audit records (once the retention period is over, or when a person deletes their
account). The key is used here only to call the tables below.

Every problem is an AuditStoreError. Its message is plain text and never holds a key. The caller (app/audit.py for the audit trail,
evals/results.py and app/control/evalruns.py for the evaluation runs) decides what to do: a record that cannot be sent just waits in its
local file and is sent later.
"""
from app.config import get_settings
from app.supabase.client import SupabaseError, configured, key_kind, request

TABLES = ("query_audit", "ingest_log")  # the audit tables: they are copied from data/audit.db, and cleaned up when old
EVAL_TABLE = "eval_runs"  # one row for each run of `python -m evals`: written by the evaluation tool, read by the staff portal
LOCKED = (*TABLES, EVAL_TABLE)  # the only tables this file will ever call


class AuditStoreError(RuntimeError):
    """Supabase did not take the call. `status` is the HTTP status, or 0 when Supabase could not be reached at all."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status

    @property
    def table_missing(self) -> bool:
        return self.status == 404

    @property
    def key_refused(self) -> bool:
        return self.status in (401, 403)

    @property
    def bad_rows(self) -> bool:
        """The records themselves were refused (a value the table does not accept), so sending the same ones again will fail again."""
        return self.status in (400, 409, 413, 422)


def enabled() -> bool:
    """True when records should be copied to Supabase: AUDIT_SYNC is on, accounts are set up, and there is a secret key.
    The one switch covers the audit trail and the evaluation runs."""
    settings = get_settings()
    return bool(settings.audit_sync and configured() and key_kind(settings.supabase_secret_key) == "secret")


def _why(reply) -> str:
    """The code and message Supabase gave for a refused call. Never its details or hint: those can quote a stored value."""
    try:
        body = reply.json()
    except ValueError:
        return ""
    return f"{body.get('code', '')} {body.get('message', '')}".strip()[:200] if isinstance(body, dict) else ""


def _call(method: str, table: str, **kwargs):
    if table not in LOCKED:
        raise ValueError(f"not one of our locked tables: {table}")
    secret = get_settings().supabase_secret_key
    if key_kind(secret) != "secret":  # request() would quietly use the publishable key instead, which these tables refuse
        raise AuditStoreError("SUPABASE_SECRET_KEY is missing or is not a secret key.")
    try:
        reply = request(method, f"/rest/v1/{table}", key=secret, **kwargs)
    except SupabaseError as exc:
        raise AuditStoreError(str(exc)) from exc
    if reply.status_code >= 300:
        raise AuditStoreError(f"Supabase answered HTTP {reply.status_code} {_why(reply)}".strip(), reply.status_code)
    return reply


def insert(table: str, rows: list[dict]) -> None:
    """Add records. A record whose id is already there is skipped, so sending the same record twice (after a reply that got lost) never
    doubles it. Every row must have the same keys."""
    _call("POST", table, json=rows, headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})


def select(table: str, params: dict) -> list[dict]:
    """Read records. `params` are PostgREST's own: select (the columns), order, limit, and filters such as {"id": "eq.agent-2025..."}."""
    reply = _call("GET", table, params=params)
    try:
        rows = reply.json()
    except ValueError:
        rows = None
    if not isinstance(rows, list):
        raise AuditStoreError("Supabase sent an answer that is not a list of records.")
    return rows


def delete_older_than(table: str, cutoff: str) -> None:
    """Delete the records made before `cutoff` (an ISO time): the retention period."""
    _call("DELETE", table, params={"created_at": f"lt.{cutoff}"}, headers={"Prefer": "return=minimal"})


def delete_person(user_id: str) -> None:
    """Delete one person's question records (account deletion). A table that was never made has nothing to delete."""
    try:
        _call("DELETE", "query_audit", params={"user_id": f"eq.{user_id}"}, headers={"Prefer": "return=minimal"})
    except AuditStoreError as exc:
        if not exc.table_missing:
            raise


def probe(table: str) -> str:
    """"" when the table can be read with the secret key, otherwise why not. For the check command."""
    try:
        _call("GET", table, params={"select": "id", "limit": 1})
    except AuditStoreError as exc:
        script = "eval_schema.sql" if table == EVAL_TABLE else "audit_schema.sql"
        return f"the table is missing: run supabase/{script} in the Supabase SQL editor" if exc.table_missing else str(exc)
    return ""
