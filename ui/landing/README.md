# landing/

The front page, shown at `/`. A retro collage on blue felt, with torn-paper section edges and floating stickers. The textures and torn edges are drawn in code (SVG filters at the top of `index.html`), so no texture images are needed. It is the one page that does not use `shared/base.css`.

- `index.html` - the page.
  - It opens with a headline, one "Open the Chat" button and a small retro window that types an example question and shows how it is answered. It cycles through three example paths (company documents, web search, fallback). These are fixed example texts, not live calls.
  - Below that it explains the agent flow, the knowledge base and the safety rules, with a "Decision Path Viewer" (▲ ▼) you can step through yourself.
  - The only link to the staff tools is a small, quiet "IT staff: open the Staff Portal" link in the footer. It opens the Overview, which asks for the admin key itself.
- `landing.css` - the styles of this page only.
- `landing.js` - the example window and the Decision Path Viewer.
- `flow.js` - draws the "How a question travels" window in the knowledge-base section: an animated map of the agent's real graph (`app/agent/graph.py`) with four routes to pick from (company answer, web fallback, not confirmed, just chat).
  - A glowing packet follows the route, nodes light up as it arrives, the grader shows a GOOD or WEAK verdict, and a caption names the function and the model (fast, answer, or none) used at each step.
  - The route texts are written by hand from what the graph does, so if `graph.py` changes, update the routes in `flow.js` too.
  - It uses no library, pauses when the section is off screen or the tab is hidden, and with "reduce motion" switched on it shows the whole route lit at once with every step written out.
