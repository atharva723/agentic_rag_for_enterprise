# Current session

**Last updated:** 30 December 2026

## Where we stopped

Done and tested, **not committed**:

- Audit fixes: old admin-key wording, outdated doc lines, the evaluation tool's token setting.
- The agent now handles a two-part question part by part (`app/agent/`), and no longer sends the raw message to the web when the router returns a blank search.
- Four mixed questions added to the evaluation (37 in total).
- Docs reorganised: `docs/`, this file and `.github/copilot-instructions.md`.

Checks: all `pytest` tests pass, and four real two-part questions gave the right answers.

## Next steps

1. Look over the changes and commit them.
2. Optional: run `python -m evals --agent --all` to score all 37 questions. It uses a large part of one day's free Groq budget.
3. Optional ideas: show partly confirmed answers under "Needs attention" in the Staff Portal; give a crashed question back to the daily limit.

## Set-up reminders

If not done yet: run `supabase/access_schema.sql` again in Supabase and make your first admin (`supabase/README.md`).
