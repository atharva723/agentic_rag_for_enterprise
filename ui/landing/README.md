# landing/

The front page, shown at `/`. A retro collage on blue felt, with torn-paper section edges and floating stickers. The textures and torn edges are drawn in code (SVG filters at the top of `index.html`), so no texture images are needed. It is the one page that does not use `shared/base.css`.

- `index.html` - the page.
  - It opens with a headline, **Open the Chat** (with a note that you sign in first), a **See how it works** link and a small retro window that types an example question, shows how it is answered and stamps the result. While it "searches", paper sheets for the documents are dealt and scanned, then highlighted (found), crossed out (not enough) or covered by web pages. It cycles through three fixed examples (company documents, web, not confirmed), not live calls. **Pause** stops it.
  - Below that it explains the agent flow, the knowledge base and the safety rules, with a "Decision Path Viewer" (▲ ▼) you can step through yourself.
  - Each way an answer can end has one colour everywhere: green for company documents, blue for the web, red for not confirmed.
  - The only link to the staff tools is a small, quiet "IT staff: open the Staff Portal" link in the footer. It opens the Overview, which asks for a staff sign-in itself.
- `landing.css` - the styles of this page only.
- `landing.js` - the three examples (shared by the hero window and the Decision Path Viewer), the things that happen the first time they are seen (the lower stickers slap on and the knowledge-base screen powers on), and resting the floating stickers while their section is off screen. All three hero examples are laid out at once, hidden, so the window never changes height and the page does not jump. If you edit an example, check `.win-body`'s `min-height` in `landing.css` still covers it (there is one for wide screens, one for narrower ones and one for phones), and keep each document name in `docs` short enough for one line on a sheet.
- Motion rules: it is all CSS, switched on by the script. Nothing is hidden unless the script runs, and with "reduce motion" switched on the page shows the finished state.
- `flow.js` - draws the "How a question travels" window in the knowledge-base section: an animated map of the agent's real graph (`app/agent/graph.py`) with four routes to pick from (company answer, web fallback, not confirmed, just chat).
  - A glowing packet follows the route, nodes light up as it arrives, the grader shows a GOOD or WEAK verdict, and a caption names the function and the model (fast, answer, or none) used at each step.
  - The route texts are written by hand from what the graph does, so if `graph.py` changes, update the routes in `flow.js` too.
  - It uses no library, pauses when the section is off screen or the tab is hidden, and with "reduce motion" switched on it shows the whole route lit at once with every step written out.

The words on the page must stay true. The web can be used for a company question when the person turns **Web search** on, and "never show passwords" is an instruction to the AI, not a check in code.
