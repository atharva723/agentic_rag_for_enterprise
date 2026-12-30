# Project overview

## The problem

NovaRetail (a made-up company with 3,000 employees) has good IT guides: VPN, passwords, MFA, laptops and more. Employees still raise the same support tickets, because they can't find the right guide. A search gives a pile of documents. A normal chatbot may answer confidently without knowing the company's rules.

The full brief is in `BRD/FDE_Agentic_RAG_Problem_Statement.pdf`.

## What we built

An IT help assistant that gives answers the company can trust:

1. It looks in the company documents first.
2. It checks whether what it found is good enough.
3. It searches the public web only when that is not enough, and only for questions the web can answer.
4. If it still can't confirm something, it says so.
5. Every answer shows its sources and the steps it took.

This is called **agentic RAG**: RAG (retrieve documents, then answer) that also decides what to do next.

## Examples

| You ask | What happens |
|---|---|
| "How do I connect to the VPN from home?" | Answered from the company guide. |
| "Is Microsoft Teams down today?" | Not in the guides, so the web is searched. |
| "What is the manager's mobile number?" | Company information, so no web. It says it can't confirm. |
| "VPN from home, and who supplies the coffee?" | The VPN part is answered. The coffee part is marked "Not confirmed". |

## Who uses it

- **Employees** sign up and chat. Their chats are saved.
- **IT staff** use the Staff Portal: see how questions went, read chats, add documents, tune the agent, run tests.
- **Admins** also delete documents, publish agent changes and manage accounts.

## Words used in this project

- **KB (knowledge base):** the company's IT documents (`data/kb/`), cut into chunks and stored in Pinecone.
- **Chunk:** a small piece of a document (about 900 characters), searched on its own.
- **Step (node):** one small function of the agent: route, search, grade, rewrite or answer.
- **Part:** one of the (at most two) things a question asks for. Each has its own evidence.
- **Grade:** is a part's evidence good enough to answer from? `good` or `weak`.
- **Trace:** the lines the steps write about what they did, shown above each answer.
- **Fallback:** the honest "I could not confirm this" answer.
- **Outcome:** how a question ended: Company docs, Web, Chat only, Not confirmed, AI busy or Error.
- **Evaluation:** scoring the assistant with fixed questions.
