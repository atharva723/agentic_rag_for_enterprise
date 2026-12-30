# Known issues and limits

## Open problems

- The brief describes 3,000 employees. The free AI plan handles roughly 60 to 90 questions a day, so it needs a paid plan before real use.
- Web results can be old. Some "latest" searches only find pages from months ago; the answer says so with a "Heads up" line.
- The grader is a model's judgement. It can call good evidence weak (then the answer says "not confirmed").
- A question with three or more topics is split into two at most.
- A prompt published on Agent Studio wins over `app/agent/prompts.py`, so later code changes to that prompt don't apply until you restore the original.
- A crash (not a busy AI) still uses one of the person's 20 daily questions.
- The Docker image has not been test-built.

## Answers

- A question that needs facts from three different documents may only get part of them.
- Web answers are only as good as the search, which cannot show live status. For a "now" or "latest" question, the answer warns if the newest page is over a week old.
- No checker can tell look-alike names apart, so passwords, tickets, people, stores and equipment questions stay off the web. This is a model's judgement, not a guarantee.
- Only the steps are live. The answer's words arrive all at once, as plain text.
- If the connection drops while an answer is being made, the server still finishes and saves it. **Try again** first looks for the saved answer, so only a very quick press can ask twice.

## Accounts and security

- A sign-out or suspension takes up to 10 seconds to apply.
- Staff accounts are protected by their password only (admins also need a two-step code). A stolen staff password opens every person's chats until an admin removes the role. Approve only people you know.
- Keep "Confirm email" on in Supabase, or anyone can sign up as any address. Whoever first signs in to a new admin account sets up its authenticator.
- The optional emergency key (`ADMIN_API_KEY`) is one shared key with admin powers except managing accounts, with no two-step code and no limit on guesses. Leave it empty unless you need it, make it long, and use HTTPS.
- Sign-ups are open, so keep the app inside the company network before a real rollout.
- The question limits (5 a minute, 20 a day) are counted in the server's memory: a restart clears them, and several server processes would count separately.
- The page files in `ui/` are public, like any web page. The server and database protect the data. No request over 11 MB is taken in, and `.md` files are not served.
- There is no HSTS header: add it on the HTTPS proxy in front.

## Data and privacy

- The audit log keeps every question as typed, with who asked. Treat `data/audit.db` as private.
- Records older than `AUDIT_RETENTION_DAYS` (90) are deleted. Deleting a chat keeps its records until then. Deleting an account removes all of that person's records.
- Deleting a document on the Knowledge Base page removes it from Pinecone only, not the file in `data/uploads/` or `data/kb/`. `python -m app.rag.ingest` would load a `data/kb/` file again.
- Chats made in a browser before accounts existed stay only in that browser.

## Staff Portal

- The server's own log lines are not shown in the portal (left out on purpose).
- Overview and Sessions read the audit file of the server they run on, so two servers would each show their own questions, and "reviewed" marks stay on one server. A period that crosses a daylight-saving change can be an hour off at its edges. At most the newest 50,000 rows of a period are read.
- Staff see every chat, answer and email. The emergency key sees none. Deleted chats show questions without answers.
- Agent Studio versions are kept in `data/studio.db` on one server: a new container without it starts from the code again. **Publish** refuses a prompt that lost a safety line or `{blank}`, but cannot judge other wording: **Test draft** first. A test is a sample, not proof.
- The System Health page is not a live feed: a check is kept for 30 seconds (Tavily's credit count for 5 minutes). It checks that services answer, not that the agent works.
- The document list reads at most 20,000 chunks, and a file's "last updated" time is known only for files loaded since it was recorded.

## Evaluation

- The 37 questions were written together with the knowledge base, and the rule checks are plain text matches. The AI judge is the same model that writes answers, so read its reasons.
- **Run evaluation** spends Groq tokens (none, about 30,000 or about 40,000), asks first, runs one at a time and cannot be cancelled.

Something looks broken? See [troubleshooting.md](troubleshooting.md).
