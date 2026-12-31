# tools/

What the agent can use besides the company documents.

- `web_search.py` - Tavily web search. `search(query)` returns results in the same shape as document search. `usage()` reads your credit count.

## Set up Tavily (free)

1. Sign up at https://app.tavily.com and copy your key (`tvly-...`).
2. Put it in `.env` as `TAVILY_API_KEY=...`
3. Try it: `python -m app.tools.web_search "latest Microsoft Teams outage"` (1 credit)

## Good to know

- The free plan gives 1,000 searches a month. The web is used only when the documents fall short.
- Only the search phrase is sent. Social media and video sites are skipped.
- A failed search is noted in the trace and the answer carries on without it.
- A new source (HR docs, SQL) would be a new file here with a `search(query)` function.
