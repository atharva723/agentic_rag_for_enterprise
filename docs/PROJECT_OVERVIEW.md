# 1. Project overview

## In one breath (your 30-second pitch)

> "I built an IT help assistant that answers employees from company documents first. It checks its own evidence, uses web search only when that falls short, and says so when it can't confirm something. It can also raise support tickets and check or write documents through two MCP servers, but only after the person confirms. There is a staff portal to watch quality and tune it, and a test set that scores it."

## The problem

NovaRetail (a made-up company, 3,000 employees) has good IT guides: VPN, passwords, MFA, laptops and more. Staff still raise the same tickets because they can't find the right guide. A search returns a pile of files. A plain chatbot may answer confidently without knowing the company's rules.

The customer's brief is in `BRD/`.

## What it does

1. Looks in the company documents first.
2. **Checks** whether what it found really answers the question.
3. Searches the public web only if not, and only for questions the web can answer.
4. Says "not confirmed" when it can't.
5. Shows sources and the steps it took.
6. **Does things:** raises and follows tickets, checks or writes documents. You confirm first.

This is **agentic RAG**. RAG means "find documents, then answer". Agentic means it also decides what to do next: search again, use the web, give up honestly, or take an action.

## A 3-minute demo

| Say this | What the interviewer sees |
|---|---|
| "How do I connect to the VPN from home?" | A company answer with its source and steps |
| "Is Microsoft Teams down today?" | The documents fall short, so it searches the web and says so |
| "What is the admin password for the store router?" | No web search and no password: it says it can't confirm |
| "VPN from home, and who supplies the coffee?" | Answers the VPN half, marks the other "Not confirmed" |
| "Our store's POS is down, log a ticket" | "Phone first", a P1 draft, then **Raise ticket** |
| Attach a weak password plan: "Does this follow our rules?" | Lists the rules it breaks |
| Open the Staff Portal | Numbers, each chat's trace, tickets, documents, Agent Studio, evaluation |

## Who uses it

- **Employees** chat, attach files and raise tickets.
- **IT staff** watch how questions go, work tickets, add documents and tune the agent.
- **Admins** also delete documents, publish agent changes and manage accounts.

## Words used here

| Word | Meaning |
|---|---|
| KB (knowledge base) | The 25 company IT documents, stored in Pinecone |
| Chunk | A small piece of a document (about 900 characters), searched on its own |
| Embedding | A list of numbers that captures what a text means, so search works by meaning |
| Step (node) | One small function of the agent |
| Grade | "Is this evidence good enough?" `good` or `weak` |
| Trace | The lines saying what the agent did |
| Fallback | The honest "I could not confirm this" answer |
| MCP | Model Context Protocol: a standard way for an AI app to use tools in another program |

Next: [how it works](SYSTEM_ARCHITECTURE.md).
