# Decisions

The important choices and why. Add a short entry when you make a new one.

## Agent

- **LangGraph with small steps.** Each step does one job, and the routing rules fit on one screen (`graph.py`).
- **Company documents first, web only when needed.** The company's own rules matter more than the internet.
- **Company questions never go to the web.** A live test once returned a stranger's admin password for a look-alike product.
- **Each part of a question is graded on its own** (Dec 2026). With one grade for the whole question, a weak half threw away the good half, or web pages replaced company steps.
- **At most two parts.** It covers most real questions and keeps token use low.
- **Two models.** The small one makes decisions, the big one writes. Each has its own free daily limit.
- **Strict JSON for decisions**, with a safe default when the reply can't be read.
- **Notices are added by code, not the model** ("from the web", "not confirmed"), so they can't be forgotten.

## Data and privacy

- **The audit log never stores answers**, only a fingerprint. Staff read answers from the saved chat.
- **The audit log is written locally first**, then copied to Supabase, so a Supabase outage loses nothing.
- **Embeddings run on your computer** (free, and documents don't go to another service to be embedded).

## Access and security

- **Roles: user, staff, admin.** New accounts are users. Staff access is requested in the app and approved by an admin.
- **Two-step sign-in for admins only.** It keeps things simple for everyone else.
- **The database checks roles too**, so a bug in the app can't hand out more.
- **The emergency admin key is off unless set**, for when accounts can't be used.

## Pages and tools

- **No front-end framework and no build step.** Fewer moving parts.
- **No Supabase or Tavily SDK in Python.** A few plain HTTP calls are enough.
- **The evaluation runs as its own process**, so a long run can't block the web server.
