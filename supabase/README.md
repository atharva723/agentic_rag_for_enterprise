# supabase/

The database: accounts, saved chats, roles and locked logs. SQL only; the Python is in [`app/supabase/`](../app/supabase/README.md).

| File | Creates |
|---|---|
| `schema.sql` | Chats and messages, with rules so each person sees only their own |
| `access_schema.sql` | Roles, staff requests, history, and role-checking functions. **Required** |
| `audit_schema.sql` | Locked copies of the audit log |
| `eval_schema.sql` | Evaluation history (optional) |

All are safe to run again.

## Set up (free)

1. Create a project at https://supabase.com.
2. Project Settings → API Keys: put the Project URL, publishable key and secret key in `.env` as `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`. Never commit them.
3. SQL Editor: run `schema.sql`, `access_schema.sql`, `audit_schema.sql`, then optionally `eval_schema.sql`.
4. Set up emails (below).
5. Check: `python -m app.supabase.check`, then `--full`.
6. Make yourself admin, after creating your account in the app:

```sql
insert into public.user_roles (user_id, role) select id, 'admin' from auth.users where email = 'you@example.com'
on conflict (user_id) do update set role = excluded.role;
```

If tokens are rejected, switch to the new signing keys under Project Settings → JWT Keys.

## Sign-up emails

1. Authentication → URL Configuration: Site URL `http://127.0.0.1:8000`; add redirect URLs `http://127.0.0.1:8000/**` and `http://localhost:8000/**`.
2. The built-in sender only mails your own team. Add your own, for example Mailjet (free): confirm a sender address, then in Authentication → SMTP use host `in-v3.mailjet.com`, port `587`, your Mailjet API key and secret.
3. Keep **Confirm email** on, or anyone can sign up as any address.

## Roles

| Role | How | May |
|---|---|---|
| user | every new account | chat, raise tickets, manage own account |
| staff | asks, an admin approves | the Staff Portal |
| admin | an admin (the first by SQL) | also delete documents, publish changes, manage users; needs two-step sign-in |

Nobody can promote themselves: the role tables are closed and only checked functions change them. Lost authenticator: another admin presses **Reset two-step**.

## Privacy

- Row-level security: people read only their own chats. The publishable key is safe in a browser.
- The secret key skips these rules, so it stays on the server.
- Audit and evaluation tables are locked: only the server can add and read. Nothing can update them.
- Free projects pause after a week unused: open the dashboard to wake them.
