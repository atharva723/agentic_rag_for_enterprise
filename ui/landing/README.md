# landing/

The front page, `/`: a retro collage with torn-paper sections and stickers, drawn with CSS and SVG. It doesn't use `shared/base.css`.

- `index.html` - the page and its textures.
- `landing.css` - its styles.
- `landing.js` - three example questions (company answer, web, not confirmed). They are scripted, not live.
- `flow.js` - the animated "How a question travels" map. If `app/agent/graph.py` changes, update its routes.

Motion is added by script and switched off with "reduce motion". Keep the words true: the web can be used for a company question only when the person turns **Web search** on.
