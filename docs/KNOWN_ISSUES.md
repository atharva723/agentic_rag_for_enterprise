# 5. Known issues and next steps

Be open about these in an interview, then say how you would fix them.

## Scale and cost

- The free AI plan handles about 60 to 90 questions a day. 3,000 employees would need a paid plan.
- Question limits are counted in the server's memory, and SQLite files live on one machine. Several servers would need a shared database (for example Redis or Postgres).

## Answer quality

- The grader and router are models: they can be wrong. Good evidence is sometimes called weak.
- A question with three or more topics is split into two at most.
- Web results can be old. For "latest" questions the answer warns if the newest page is over a week old.
- The model can get a fact wrong in a ticket or document draft. Read it before confirming.
- The test questions were written alongside the documents, so they catch breakage more than real-world quality.

## Tickets and files

- A draft's Confirm card is lost on reload: ask again.
- Downloads are Word or Markdown, not PDF. Scanned PDFs can't be read.
- You can't compare two files: one file is attached at a time.
- A ticket's title and description can't be edited. Add a comment instead.
- Only about the first 12,000 characters of a long file are read; files over about 8,000 can't be rewritten.
- Only this app can use the MCP servers. Other MCP clients (VS Code, Claude) need a full sign-in setup (OAuth).

## Security

- Sign-ups are open. Before real use, close them and add people by hand.
- Staff accounts use a password only (admins also need a code).
- A web page about a look-alike product can't be spotted for sure, so sensitive topics stay off the web by the router's judgement.
- Use HTTPS in front, with HSTS. The emergency key has no guess limit: leave it off.
- The Docker image has not been test-built, and nothing is deployed.

## Data

- The audit log keeps questions as typed for 90 days. Deleting an account removes that person's records.
- Deleting a document removes it from search, not the original file.
- Saved answers stay as written, even after a document changes.

## What I would do next

1. Deploy it with HTTPS, closed sign-ups and a paid model.
2. Hybrid search (meaning plus exact words) and a re-ranker.
3. PDF downloads and keeping drafts after a reload.
4. OAuth so other MCP clients can use the servers.
5. Real questions from real employees as the test set.

Next: [how it was built](DEVELOPMENT_PROGRESS.md).
