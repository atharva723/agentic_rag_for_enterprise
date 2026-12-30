# supabase/

The database side of accounts, saved chats and the audit trail. SQL only. The Python side is in `app/supabase/`.

- `schema.sql` - the two chat tables (`conversations` and `messages`), a small trigger that moves a chat to the top of the list when a message is saved, and the row-level security rules that keep each user's chats private. It is safe to run again.
- `access_schema.sql` - who may do what: the role table (`user_roles`), requests for staff access (`role_requests`), the history (`role_log`), the check that a sign-in is still live, and the functions staff and admins use. **Required**: the app refuses signed-in requests until it has run. Safe to run again. See "Roles, access requests and two-step sign-in" below.
- `audit_schema.sql` - the two audit tables (`query_audit` and `ingest_log`): a copy of the local audit file that you can read with SQL in the Supabase SQL editor. (The staff portal reads the local file, which is always complete.) They are locked: row-level security is on and there is no policy, so no browser and no signed-in user can read or change them. Only our server, with the secret key, can add records and delete expired ones. It is safe to run again, and **if you ran an older copy of it, run it once more**: it lets `ingest_log` hold the `deleted` records that the Knowledge Base page's Delete button writes. Until you do, a deletion still works, but Supabase refuses its record (the local file keeps it, System Health shows a warning that some records were refused, and the app sends it again each time it starts).

- `eval_schema.sql` - one table, `eval_runs`: one row for each run of the evaluation tool (`python -m evals`), with its headline numbers as columns so you can chart them with SQL, and the whole run (every question) as JSON. It is locked like the audit tables (row-level security on, no policy, the secret key can only select and insert). It is **optional**: without it each run is still saved as a file in `data/evals/`, and the Evaluation page reads those files. It is safe to run again.

## Set up (free)

1. Sign up at https://supabase.com and create a project. The free plan is enough. Pick the region nearest you. The database password is not used anywhere in this app.
2. Project Settings > API Keys: copy the Project URL, the publishable key (`sb_publishable_...`) and the secret key (`sb_secret_...`). Put them in `.env` as `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `SUPABASE_SECRET_KEY`. Use `.env`, not `.env.example`. Never paste a key into a chat or commit it. The secret key stays on the server: the pages never see it, and only the audit code, the account actions (suspend and delete) and the check command read it.
3. SQL Editor > New query: paste all of `schema.sql` and press Run. The result at the bottom shows both tables with `rls_on = true`. Then run all of `access_schema.sql` the same way (its result shows `rls_on = true` and `policies = 0`), and all of `audit_schema.sql`: its result shows `query_audit` and `ingest_log` with `rls_on = true` and `policies = 0`. Optional, for the evaluation history: the same with all of `eval_schema.sql` (its result shows `eval_runs` with `rls_on = true` and `policies = 0`), then `python -m evals --sync` copies the runs saved so far.
4. Check it: `python -m app.supabase.check` (quick and read-only: it also checks that our server can use the audit tables and that nobody else can read them), then `python -m app.supabase.check --full` (makes two test users and deletes them again. It proves that sign-in works, that our server accepts real login tokens and refuses forged ones, that saved chats work through our own routes, and that one user cannot see or change another's chats. It also sends one marker record through our own audit-copy code, checks that no user can read it, and deletes it. It spends no AI tokens).
5. The project must sign its login tokens with the new asymmetric keys (ES256 or RS256), which is the default for new projects. The quick check says so. If it complains, open Project Settings > JWT Keys and migrate.
6. Set the site address and the sign-up emails (next section). Until then, creating an account will not work.
7. Make yourself the first admin (see "Roles, access requests and two-step sign-in" below).

## Roles, access requests and two-step sign-in

| Role | How you get it | What it may do |
|---|---|---|
| user | every new account | chat, and manage own account |
| staff | asks, and an admin approves | the Staff Portal: review, add documents, run evaluations |
| admin | an admin gives it (the first by SQL) | also delete documents, publish agent changes, manage users |

- **First admin:** create your account in the app, then in the SQL editor: `insert into public.user_roles (user_id, role) select id, 'admin' from auth.users where email = 'you@example.com' on conflict (user_id) do update set role = excluded.role;`
- **Staff access:** an employee opens the portal and presses **Request staff access**. The admin sees a card on the Users page (`/staff/users/`, the menu shows how many wait) and approves or rejects it. Approving gives staff, never admin. One waiting request per person, and none for 7 days after a rejection or after access is taken away. The admin can also change a role directly in the list.
- **Nobody can promote themselves:** the role, request and history tables are closed to the API. Only database functions touch them, and each checks who is asking. Nobody can approve themselves or change their own role.
- **History:** every request and role change is kept in `role_log`, including changes made by hand in the SQL editor ("not through the app"). Admins see the newest 30 on the Users page.
- **Two-step sign-in** is for admins only. The first time an admin opens the portal they scan a QR code with an authenticator app. Authentication > Multi-Factor must allow authenticator apps (TOTP), which is the default.
- **Keep "Confirm email" on** (Authentication > Sign In / Providers). Without it anyone can sign up as `boss@yourcompany.com` and ask for access.
- **The database checks too.** Staff read chats and emails through functions that check the role and a live sign-in (and the two-step code for admins), so a mistake in the app cannot hand out more.
- **Lost authenticator:** another admin presses **Reset two-step** on the Users page. With no other admin, use the SQL line at the top of `access_schema.sql`.
- **Forgot password** on the login page emails a link (same email service as sign-up, and the redirect list above).
- **Deleting an account** (by its owner on `/account/`, or by an admin) removes the account, its chats and every audit record about it, here and in Supabase. The role history keeps only a bare id.

## Set up sign-up emails

Email confirmation is on in a new project: a person who creates an account must open the link in an email before they can sign in. That needs two settings in the Supabase dashboard (they are not in this repo):

1. **Site URL and Redirect URLs** (Authentication > URL Configuration).
   - Site URL: `http://127.0.0.1:8000`. A new project says `http://localhost:3000`, where nothing runs.
   - Redirect URLs: add `http://127.0.0.1:8000/**` and `http://localhost:8000/**` (use your own port if it is not 8000). The confirmation link opens the login page (`/login/`) on the address the person used to sign up, and Supabase only sends people to addresses on this list.
2. **Your own email service.** Supabase's built-in sender is only for testing: it mails nobody outside your Supabase team ("Email address not authorized"), at about 2 emails an hour. With Mailjet (free plan):
   1. In Mailjet: Account Settings > Senders & Domains > Add a domain or sender address > Add a sender address. Mailjet sends a link to that address: open it to confirm. This address is the "From" of every email.
   2. In Mailjet: Account Settings > API Key Management. Copy the API Key and the Secret Key. Use these, not your Mailjet login password.
   3. In Supabase: Authentication > SMTP (`https://supabase.com/dashboard/project/_/auth/smtp`). Turn on custom SMTP and fill in: Sender email = the address from step 1, Sender name = `Agentic RAG`, Host = `in-v3.mailjet.com`, Port = `587`, Username = the Mailjet API Key, Password = the Mailjet Secret Key. Save.
   4. Supabase now allows 30 emails an hour. Raise it under Authentication > Rate Limits if you need more.
   5. Try it: create an account in the app with an address you can read, then open the link in the email.
   6. Check that it is YOUR sender and not Supabase's built-in one: the email must come "From" the address in step 1, not `noreply@mail.app.supabase.io`. Another way: sign up with an address that is not in your Supabase team (for a Gmail inbox, `you+test@gmail.com` works, and the mail still arrives in your inbox). The built-in sender refuses that with "Email address not authorized". If sign-up succeeds, your own SMTP is in use.

The Mailjet keys live only in the Supabase dashboard, never in `.env` or in this repo. Mailjet uses one key pair for both email and its own API, so treat the Secret Key like a password.

The checks and the tests never send an email: `--full` makes its test users through the admin API, already confirmed. If a sign-up ever says "Error sending confirmation email", Supabase reached your SMTP settings but Mailjet refused the message: check that the sender address is confirmed in Mailjet, and that the API Key and Secret Key are the right way round.

## How the server knows who you are

1. The login page (`ui/login/`) signs the user in with Supabase, through the official library kept in `ui/shared/vendor/`, and gets a login token. It lasts about an hour, and the library renews it by itself. `ui/shared/auth.js` is the only file in the browser that talks to Supabase Auth. If a person follows the link in a confirmation email, the login page reads the token from the link and opens the chat.
2. The page sends it with every request: `Authorization: Bearer <login token>`.
3. Our server checks it itself, with Supabase's public keys. The checks are the signature, that it was issued by our project, that it is for a signed-in user, and that it has not expired. A forged or damaged token gets 401. Then it asks the database whether that sign-in is still live and what role the person has (kept for 10 seconds).
4. A route that needs a sign-in adds `user: User = Depends(current_user)`, and a staff or admin route `require_staff` or `require_admin` (see `app/api/account.py`). `GET /api/me` is the simplest one: it returns the user's id, email, role and two-step level.
5. When our server talks to the database for a user, it passes that user's token on, so the database applies that user's privacy rules. The server never uses the secret key for this.

`GET /api/config` gives the sign-in page the project address and the publishable key, so they live only in `.env`. It refuses to answer (503) if a secret key was pasted into `SUPABASE_PUBLISHABLE_KEY`, so a secret key is never handed to a visitor. If Supabase is not set up it answers `{"supabase": null}`, and the chat page says "Accounts are not set up" (the landing page still works).

Limits to know:
- A token lasts up to an hour, but signing out, suspending or deleting an account ends it here within 10 seconds, and in the database at once.
- When Supabase rotates its signing keys, a token signed with the new key can be refused for up to a minute, until our server looks at the key list again.
- Anonymous guests (Supabase's "anonymous sign-ins") are refused on purpose, so that per-user limits cannot be dodged by signing in again and again.
- The login is kept in the browser's local storage, which is the library's default. The pages only ever add text with `textContent`, never `innerHTML`, so text from an answer or from the web cannot run as script.
- **Sign out** ends the sign-in in that browser only. **Sign out everywhere** on the Account page ends all of them.

## How a saved chat works

1. The page creates a chat (`POST /api/conversations`) and asks in it (`POST /api/conversations/{id}/messages/stream`, the live version of `.../messages`). The routes are listed in `app/api/README.md`.
2. The server loads the chat's last few messages from the database, so a follow-up such as "what if it keeps dropping?" makes sense. The page never sends the history, so nobody can invent one. Because it lives in the database, it survives a new sign-in, another browser and a server restart. Each chat has its own history: a new chat starts blank.
3. The agent answers (see `app/agent/README.md`). The question and the answer are then saved together in one request, and the first question names the chat.
4. Every database call is made as the signed-in user, so the privacy rules apply to each one. Whether a chat is yours is checked before the agent runs, so someone else's chat costs no AI tokens.

Good to know:
- If the earlier messages cannot be loaded (a Supabase problem), the question is still answered, on its own, with a warning. If the answer cannot be saved, it is still returned, with a warning, but it is not in the chat history.
- A question is saved only after it was answered. If the page gives up waiting, **Try again** first looks for the saved answer, so the chat holds the question twice only if it is pressed while the answer is still being made.
- The login token is checked when a request arrives. If it runs out while the agent is still working (rare), the answer is shown but not saved.
- Reading a chat returns its newest 200 messages (500 at most), oldest first.
- The audit log is a local SQLite file (`data/audit.db`) that is also copied to Supabase (see "The audit trail" below). It records the user id and the chat id of every question asked in a saved chat, and keeps each row for `AUDIT_RETENTION_DAYS` (90 by default).
- Each person may ask 5 questions a minute and 20 in any 24 hours (`RATE_LIMIT_PER_MINUTE` and `RATE_LIMIT_PER_DAY` in `.env`), counted by their user id. This is counted in the server's memory, not in Supabase. See `app/api/limits.py`.

## How the privacy rules work

- Every chat and message has an owner (`user_id`). The database fills it in from the login token, so nobody can set it to someone else.
- Row-level security (RLS) is on for both tables. A signed-in user can read and change only their own rows. Someone who is not signed in gets no access at all.
- A saved message is never edited or deleted on its own. Deleting a chat deletes its messages, and deleting a user deletes their chats.
- The publishable key is safe to show in a browser, because these rules live in the database and not in our server. The secret key skips them, so it never leaves the server. Three files read it: `app/supabase/audit_store.py`, for the audit tables below; `app/supabase/accounts.py`, to suspend and delete accounts (after the database has checked the caller is an admin, or for your own account); and the check command.
- A signed-in user can call the database directly with their own token, so they can write their own messages in any words they like. They can never reach anyone else's.

## The audit trail

The audit tables work the other way round from the chat tables. Nobody owns a row, and nobody but our server may touch them.

- `query_audit` has one row per question: the question as typed, who asked and in which chat, the decision path, the result (`ok`, `busy` when the AI service said no, or `error`), how long it took, the tokens each model used, the router's decision, the time of each step, the evidence behind the answer, the sources cited, and whether the Web search button was on. It never holds the answer. `ingest_log` has one row per document upload attempt and per document deleted from the knowledge base. Its `status` is `ok`, `rejected` (refused before it was read: type or size), `failed` or `deleted`, with the reason when it failed.
- Row-level security is on and there is no policy. The publishable key and every signed-in user are refused, even for their own questions. The server uses the secret key, and `audit_schema.sql` gives that role only select, insert and delete. Nothing can update a record, so the trail is add-only. Old records are deleted when they pass `AUDIT_RETENTION_DAYS`, and when their person deletes their account.
- A record is saved to `data/audit.db` first and copied here in the background (`app/audit.py`). Each record has its own id, so copying it twice never doubles it. If Supabase cannot be reached, records wait in the local file. Free projects pause after a week without use: open the dashboard to wake it, and the waiting records are copied by themselves.
- `AUDIT_SYNC=False` in `.env` switches the copy off. The secret key is then used at run time only to suspend and delete accounts.

## The evaluation runs

`eval_runs` is locked the same way as the audit tables: no policy, no access for a browser or a signed-in user, and the secret key can only select and insert. Nothing here updates or deletes a run, so the history only grows (you can delete rows yourself in the SQL editor).

- A row is one run: its id (the file name without `.json`, for example `agent-20250601T123005Z`), the kind (`retrieval` or `agent`), when it started, how long it took, the note, and the headline numbers as columns: `recall_at_k`, `precision_at_k`, `mrr` for a search check, and `passed`, `right_path`, `right_files`, `facts_present`, `clean`, `tokens` and the AI judge's `faithfulness`, `relevance`, `correctness` and `hallucinated` for an agent check. The settings that decide quality (`config`), all the scores, every question (`cases`) and the ids of the questions that were not run are kept as JSON.
- The tool copies a run right after saving it, and `python -m evals --sync` copies any that are missing. Each run has its own id, so copying twice never doubles it. The same switch as the audit trail, `AUDIT_SYNC`, turns it off.
- Example, the score over time: `select started_at, recall_at_k, precision_at_k, mrr from eval_runs where kind = 'retrieval' order by started_at;`

## Good to know

- Email confirmation is on in a new project, and the built-in email sender is for testing only. See "Set up sign-up emails" above. For a quick demo with a few accounts you can also create users yourself in the dashboard (Authentication > Users), or switch confirmation off in the Authentication settings.
- Free plan: 500 MB of database, and a project that nobody uses for a week is paused. Open the dashboard to wake it.
- To change the tables or rules later, edit `schema.sql` (keep it safe to run again) and run it again in the SQL Editor.
