# chat/

The chat page, `/chat/`: saved chats on the left, the conversation on the right. Signed-out visitors go to the login page.

- `index.html` - the page.
- `chat.js` - the chat list, drawing answers, live steps, draft cards, file attach and download.
- `chat.css` - styles for this page only.

## What it does

- Shows each step live while the agent works, then folds them into one line you can open.
- Source cards say **WEB** or **KB**; an answer using both says so.
- **Web search** button (off at first): lets the web be used for this question.
- **Paperclip** (if files are on): attach a pdf, docx, txt or md file up to 5 MB.
- **Draft cards** for tickets and documents: check, edit, then **Raise ticket** or **Save**. Download as Word or Markdown. Cards are lost on reload.
- A "not confirmed" answer has a **Raise a ticket** button.
- **Try again** looks for a saved answer before asking again.
