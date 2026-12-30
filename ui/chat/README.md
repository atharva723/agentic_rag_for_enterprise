# chat/

The chat workspace, at `/chat/`: a sidebar of your saved chats (with your email and **Sign out** at the bottom), a "new chat" view with suggested questions, and an active thread with the answer, its source cards and a one-line summary of the steps the agent took. **Rename** and **Delete** are the two buttons in the open chat's header. Nothing shows until the sign-in is checked: a signed-out visitor is sent to the login page, and if accounts are not set up the page says so. The question boxes have no upload button: documents are added only by staff, on the Knowledge Base page. The two **Staff Portal** buttons (top bar and sidebar) open the Overview, where an employee can ask for access. The picture at the top and **Account** open `/account/`.

- `index.html` - the page. It loads `/shared/vendor/supabase.js`, `common.js` and `auth.js`, then `chat.js`.
- `chat.js` - everything the page does: the list of chats, drawing a thread, asking a question and showing its steps live.
- `chat.css` - the styles of this page only: the workspace, the new-chat view, the thread, and the steps the AI shows while it works. The shared pieces (buttons, header, gate card) are in `shared/base.css`.

## What the chat does

- It uses the saved-chat routes under `/api/conversations`.
  - While a question runs, the send buttons ignore clicks (so one question is never sent twice), and a screen reader hears the step that is running, then which source answered.
  - The steps show live: each finished step appears as a ticked line ("Router → KB (search: vpn)"), and the step running now shows its plain-words status with a pulsing dot ("Searching the company documents…", then "Not enough in the company documents, searching the public web…").
  - When the answer arrives, the steps fold into one quiet line above it ("Searched company documents · 4 steps · 6.3s ›"). Click it, or press Enter or Space on it, to open the list. The line says "Searched company documents", "Searched company documents, then the web", "Searched, but could not confirm" or "Replied without searching". An older chat shows the same line from its saved decision path and time.
  - If the question fails part-way, the line says "Stopped after N steps" and the steps that did run are listed. If the person is over their question limit, the answer card shows the server's plain message ("You are asking too fast. The limit is 5 questions a minute. Please wait 29 seconds and ask again."), and nothing is saved.
  - The "Decision Path" chip hides these lines: it hides the finished steps while a question runs (the running step stays) and the summary line after it.
  - Web sources are links. Company documents show their title and file name. Each source card says WEB or KB, and an answer that used both says "From company documents and public web pages".
  - The **Web search** button (a globe) sits in the new-chat box and in the follow-up bar. They are one setting, off at first. Turn it on and each question is sent with `web: true`, so the web may be used even for a question the router thinks is company-only. The step list then says "Web search turned on by you". The choice is remembered in this browser. On a phone the button shows only its icon.
- **Saved chats** live on the server for the signed-in person, so they follow them to any browser.
  - The list comes from `GET /api/conversations`, a chat's messages are fetched when it is opened, and a question goes to `POST /api/conversations/{id}/messages/stream` (the live version of `.../messages`, see `app/api/README.md`).
  - The page sends only the question: the server loads the chat's earlier messages itself, so a follow-up works and nobody can invent a history. The first question of a new chat creates the chat, and the server names it.
  - If an answer could not be saved, its card says so. If the connection drops while an answer is being made, the server still finishes and saves it, but the page says no reply came back. **Try again** first looks for the saved answer and only asks again when there is none, so only a very quick press can ask twice.
  - Rename and Delete (which asks first) work on the open chat. A chat deleted on another device is dropped from the list the next time it is used.
- A login the server refuses (401) signs the person out of this browser and opens the login page with "Your sign-in ended". Chats made in this browser before accounts existed are not shown. They stay in this browser's local storage (`rag.threads`) until the site data is cleared.
