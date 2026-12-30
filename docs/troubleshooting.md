# Troubleshooting

## Setting up

- **`PyTorch >= 2.6 is required but found 2.5.0`, then `NameError: name 'nn' is not defined`:** the environment is empty or shares packages with another project. Check which Python runs with `python -c "import sys; print(sys.executable)"` (it must be inside your environment), then run `pip install -r requirements.txt` again.
- **"Accounts are not set up":** the Supabase keys are missing in `.env`, or `SUPABASE_PUBLISHABLE_KEY` holds a secret key. Follow [`supabase/README.md`](../supabase/README.md), then restart the app.
- **"Sign-in is not fully set up":** run `supabase/access_schema.sql` in the Supabase SQL editor.
- **Sign-up says "Emails can only go to the project's team members" or "Too many emails were sent":** Supabase's built-in email sender is only for testing. Add your own email service (Mailjet steps in `supabase/README.md`), or make the users in the Supabase dashboard under Authentication > Users.
- **The link in the confirmation email opens `localhost:3000`:** set the Site URL and Redirect URLs in Supabase (see `supabase/README.md`).

## Chat

- **"You are asking too fast" or "You have asked N questions in the last 24 hours":** the question limit per person (`RATE_LIMIT_PER_MINUTE` and `RATE_LIMIT_PER_DAY` in `.env`, 0 = no limit). The message says how long to wait. A restart clears the counts.
- **"The AI service is busy or its daily limit is used up":** Groq's free limit (8,000 tokens a minute and 200,000 a day, per model). Wait a minute. For the daily limit, wait until tomorrow, or point the busy model's setting (`GROQ_MODEL` or `GROQ_FAST_MODEL`) at the other `openai/gpt-oss-*` model. Only those two give the strict JSON replies the decisions need.
- **Every answer comes from the web, or says it could not confirm anything:** the knowledge base is empty, or ingest and chat use different index names. `python -m app.rag.store` shows how many chunks are stored.
- **A public question (a share price, a product) ends with "I could not confirm this", and the steps say "company-only question":** the router took it for a company question. Turn on **Web search** in the chat box and ask again.
- **The steps appear all at once, after the answer:** a proxy, firewall or antivirus is holding the reply back. If you run nginx in front, set `proxy_buffering off;` for `/api/`.

## Pages

- **The page looks old or broken after an update:** press Ctrl+F5 once.
- **Icons show as words (`add_circle`) and fonts look plain:** the browser cannot reach `fonts.googleapis.com`. Everything still works.
- **A new script, font, image or link does nothing, and the console says "violates the following Content Security Policy":** pages may only load their own files, Google Fonts and your Supabase project (`app/headers.py`). Put the file in `ui/`, or add the host on purpose.

## Staff Portal

- **"Your account is an employee account":** press **Request staff access**, then an admin approves it on the Users page. The first admin uses the SQL line in `supabase/README.md`.
- **"The emergency admin key is switched off":** `ADMIN_API_KEY` is empty in `.env`. That is normal: sign in with a staff account.
- **Lost your authenticator app:** another admin presses **Reset two-step** on the Users page, or follow the SQL line at the top of `supabase/access_schema.sql`.
- **System Health shows Problem, Needs attention or Not set up:** the sentence says what to change, usually a key in `.env` (then restart). A service that does not answer in 10 seconds shows "No answer within 10 seconds". A paused free Supabase project shows as unreachable: open its dashboard to wake it.
- **"Tavily's credits could not be counted":** Tavily allows that count to be read only 10 times in 10 minutes. Searches are not affected. Wait a few minutes.
- **Knowledge Base says "The documents could not be read":** the note says why, usually `PINECONE_API_KEY` or the index name. Fix it, then press **Refresh**.
- **A chat view shows no answers, or a person shows as a short id:** the note says why. Usually `SUPABASE_SECRET_KEY` is missing (restart after adding it), or the owner deleted the chat.

## Audit log and evaluation

- **`data/audit.db` is missing:** it is made when the first question is asked. It is a SQLite file: read it on the Overview and Sessions pages.
- **Overview and Sessions show fewer questions than you expect:** they read the `data/audit.db` of this server (`AUDIT_DB`), not the Supabase copy. Older questions show "Not recorded" for time and tokens, and failed ones have no tokens.
- **"Audit copy to Supabase is paused":** records wait safely in `data/audit.db`. The message says why: the tables are missing (run `supabase/audit_schema.sql`), the secret key was refused, or Supabase is unreachable. They are copied by themselves once it works, and `python -m app.supabase.check` shows how many wait.
- **"1 record refused by Supabase" after a delete:** run `supabase/audit_schema.sql` once more, then restart. The record is sent again.
- **"The history table (eval_runs) does not exist":** run `supabase/eval_schema.sql`, then press **Sync now**.
- **"An evaluation is already running":** only one goes at a time. If it was killed, wait 10 minutes.
- **An evaluation ends with "stopped":** a Groq limit or an error ended it early. The answers so far are kept. Wait for the limit to reset and run it again.
