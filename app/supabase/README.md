# supabase/ (the Python side)

All code that talks to Supabase. The SQL is in [`supabase/`](../../supabase/README.md).

| File | What it does |
|---|---|
| `client.py` | The one place that calls Supabase over HTTP |
| `auth.py` | Checks a login token with Supabase's public keys (no call needed) |
| `access.py` | Is this sign-in still live, and what role? Asked of the database, kept 10 seconds |
| `conversations.py` | Saved chats, always as the signed-in user so privacy rules apply |
| `accounts.py` | Suspend, reset two-step, delete accounts (uses the secret key) |
| `staff_reads.py` | What staff may see of other people's chats and emails, through role-checking database functions |
| `audit_store.py` | The locked audit and evaluation tables (uses the secret key) |
| `health.py` | Is the project working? For the Health page |
| `check.py` | `python -m app.supabase.check [--full]`: proves the set-up works with real test users |

Only `audit_store.py`, `accounts.py` and `check.py` may read the secret key; a test enforces it.
