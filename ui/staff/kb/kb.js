// Knowledge Base: what the assistant can search, and how to change it. A click on a document shows the pieces (chunks) the assistant searches.
// Data: GET /api/staff/kb (the documents, read from Pinecone, and the record of uploads), GET /api/staff/kb/documents (one document's chunks),
// POST /api/ingest (add or replace a document) and DELETE /api/documents/{name}. See app/control/kb.py and app/api/admin.py.
// ?add=1&for=<question> (the chat view's "Add document") opens the upload box and shows the question.
// The page is hidden until the server accepts the admin key (staff.js).
// Text from the server goes in with textContent only (el() in common.js), so a file name cannot inject HTML.

const MAX_BYTES = 10 * 1024 * 1024; // same limit the server enforces
const SUPPORTED = ["pdf", "md", "docx", "txt"];
const PAGE_SIZE = 10;
const KIND_LABEL = { pdf: "PDF", md: "Markdown", docx: "Word", txt: "Text" };
const KIND_BADGE = { pdf: "PDF", md: "MD", docx: "DOC", txt: "TXT" };
const RESULTS = { ok: ["ok", "Added"], failed: ["error", "Failed"], rejected: ["busy", "Refused"], deleted: ["deleted", "Deleted"] }; // a record's status -> [badge, words]

localStorage.removeItem("rag.docs"); // the list of uploads kept in this browser is retired: the documents come from the server now

let report = null; // the last answer of GET /api/staff/kb
let page = 1;
const queue = []; // files waiting to go up: { file }
let active = null; // the upload in progress: { name, file, xhr, stage, progress }
const issues = []; // what went wrong with the files of the last batch
let uploadOpen = false; // the person asked for the upload box. It also shows while a file is going up, or has something to say
const sheet = $("chunks");

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
const showResult = (text, tone = "") => {
  Object.assign($("result"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
  showUploadPanel();
};

function showUploadPanel() {
  const needed = uploadOpen || Boolean(active) || queue.length > 0 || !$("result").hidden || issues.length > 0;
  $("upload-panel").hidden = !needed;
  $("header-upload-btn").setAttribute("aria-expanded", String(needed));
}

function openUpload() {
  uploadOpen = true;
  showUploadPanel();
}

function closeUpload() {
  uploadOpen = false;
  issues.length = 0;
  renderIssues();
  showResult("");
}

function renderIssues() {
  $("issues").replaceChildren(...issues.map((text) => el("li", text)));
  $("issues").hidden = issues.length === 0;
  showUploadPanel();
}

// ---- upload ----

function enqueue(file) {
  if (!SUPPORTED.includes(formatKind(file.name))) return issues.push(`${file.name}: unsupported file type. Use PDF, DOCX, Markdown or TXT.`);
  if (file.size > MAX_BYTES) return issues.push(`${file.name}: larger than 10 MB.`);
  if (active?.name === file.name || queue.some((waiting) => waiting.file.name === file.name)) return issues.push(`${file.name}: already on its way.`);
  queue.push({ file });
}

function addFiles(list) {
  const picked = [...list];
  if (!picked.length) return;
  issues.length = 0;
  showResult("");
  picked.forEach(enqueue);
  renderIssues();
  renderProgress();
  pump();
}

async function send(file) {
  const token = await Auth.token(); // "" with the emergency key: nobody is signed in then
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    active.xhr = xhr;
    xhr.open("POST", "/api/ingest");
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    if (adminKey.get()) xhr.setRequestHeader("X-Admin-Key", adminKey.get());
    xhr.timeout = UPLOAD_TIMEOUT_MS;
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      Object.assign(active, { progress: Math.round((event.loaded / event.total) * 100), stage: "Uploading" });
      renderProgress();
    };
    xhr.upload.onload = () => {
      Object.assign(active, { progress: null, stage: "Reading and embedding" }); // the server is now reading and embedding: no percentage to show
      renderProgress();
    };
    xhr.onload = () => {
      let body = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* a non-JSON error page */
      }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, body });
    };
    xhr.onerror = xhr.ontimeout = () => resolve({ ok: false, status: 0, body: {} });
    xhr.onabort = () => resolve({ aborted: true });
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

async function pump() {
  if (active || !queue.length || document.body.classList.contains("gated")) return; // while the page is locked the files wait
  const { file } = queue.shift();
  active = { name: file.name, file, xhr: null, stage: "Uploading", progress: 0 };
  renderProgress();
  const result = await send(file);
  active = null;
  if (result.aborted) {
    showResult(`${file.name} was cancelled.`);
  } else if (result.status === 401) {
    queue.unshift({ file }); // it goes up again once the key has been entered
    staff.lock("The admin key was not accepted. Enter it again to carry on.");
  } else if (result.ok) {
    showResult(`${file.name} was added: ${plural(result.body.chunks, "chunk")}.`, "good");
  } else {
    issues.push(`${file.name}: ${problem(result)}`);
    renderIssues();
    showResult(`${file.name} could not be added.`, "bad");
  }
  renderProgress();
  if (!queue.length) refresh(); // the list shows what the batch changed
  pump();
}

function cancelUploads() {
  queue.length = 0; // the files that were waiting
  active?.xhr?.abort();
  renderProgress();
}

function renderProgress() {
  const text = $("progress-text");
  $("progress-ctrl").hidden = !active;
  $("progress-dot").className = `status-dot${active ? " busy" : ""}`;
  showUploadPanel();
  if (!active) {
    text.replaceChildren("No uploads in progress. Added documents are available to the assistant right away.");
    return;
  }
  const waiting = queue.length ? ` · ${plural(queue.length, "more file")} waiting` : "";
  text.replaceChildren(
    el("b", "Currently indexing: "),
    el("span", active.name, { className: "name" }),
    el("span", `(Stage: ${active.stage}${active.progress != null ? ` • ${active.progress}%` : ""})${waiting}`, { className: "stage" }),
  );
  const bar = $("progress-bar");
  bar.classList.toggle("indeterminate", active.progress == null);
  bar.firstElementChild.style.width = `${active.progress ?? 40}%`;
}

// ---- delete ----

async function removeDocument(doc) {
  const words = `Delete “${doc.source}” from the knowledge base?\n\nIts ${plural(doc.chunks, "chunk")} leave the search, so the assistant can no longer answer from it or cite it. The original file is not deleted: upload it again to bring it back.`;
  if (!confirm(words)) return;
  const reply = await call(`/api/documents/${encodeURIComponent(doc.source)}`, { method: "DELETE", headers: adminHeaders() }, 60_000);
  if (reply.status === 401) return staff.lock("The admin key was not accepted. Enter it again to carry on.");
  if (reply.ok) showResult(`${doc.source} was deleted: ${plural(reply.body.chunks, "chunk")} removed.`, "good");
  else showResult(`${doc.source} could not be deleted: ${problem(reply)}`, "bad");
  refresh();
}

// ---- the documents ----

function visibleDocs() {
  const text = $("search").value.trim().toLowerCase();
  const kind = $("format-filter").value;
  return (report?.documents ?? []).filter((doc) => (!text || doc.source.toLowerCase().includes(text)) && (kind === "all" || formatKind(doc.source) === kind));
}

const lastUploadFailed = (doc) => ["failed", "rejected"].includes(doc.last_upload?.status);

// A second line only when something is wrong, or the document has a title of its own.
function detailLine(doc) {
  if (lastUploadFailed(doc)) return `Last upload failed: ${(doc.last_upload.error ?? "no reason recorded").replace(/\.$/, "")}. The earlier version is still in the knowledge base.`;
  return doc.title ?? "";
}

function row(doc, showUpdated) {
  const kind = formatKind(doc.source);
  const failed = lastUploadFailed(doc);
  const badge = el("span", KIND_BADGE[kind] ?? (kind.toUpperCase().slice(0, 4) || "FILE"), { className: `doc-icon ${failed ? "failed" : kind}` });
  const open = el("button", "", { type: "button", className: "link-cell", title: "See the chunks the assistant searches" });
  open.append(el("strong", doc.source));
  open.addEventListener("click", () => openChunks(doc));
  const name = el("div", "", { className: `doc-name${failed ? " failed" : ""}` });
  name.append(open, el("small", detailLine(doc)));
  const cell = el("div", "", { className: "doc-cell" });
  cell.append(badge, name);
  const remove = el("button", "", { type: "button", className: "icon-only danger admin-only", title: "Delete from the knowledge base" });
  remove.setAttribute("aria-label", `Delete ${doc.source}`);
  remove.append(icon("delete", "ms-base"));
  remove.addEventListener("click", () => removeDocument(doc));
  const actions = el("div", "", { className: "actions" });
  actions.append(remove);
  const first = el("td");
  first.append(cell);
  const last = el("td", "", { className: "right" });
  last.append(actions);
  const tr = el("tr", "", { className: "clickable" });
  tr.append(first, el("td", KIND_LABEL[kind] ?? (kind.toUpperCase() || "–"), { className: "mono-cell" }), el("td", portal.number(doc.chunks), { className: "mono-cell" }));
  if (showUpdated) tr.append(el("td", doc.updated_at ? friendlyDate(doc.updated_at) : "–", { className: "when" }));
  tr.append(last);
  tr.addEventListener("click", (event) => !event.target.closest("button, a") && openChunks(doc));
  return tr;
}

// ---- one document's chunks ----

function chunkCard(chunk) {
  const where = [`Chunk ${chunk.number}`, chunk.label, chunk.page == null ? "" : `page ${chunk.page}`].filter(Boolean).join(" · ");
  const card = el("li", "", { className: "chunk" });
  card.append(el("b", where), el("p", chunk.text));
  return card;
}

async function openChunks(doc) {
  $("chunks-title").textContent = doc.source;
  $("chunks-body").replaceChildren(portal.skeleton(8));
  if (!sheet.open) sheet.showModal();
  const reply = await portal.get("kb/documents", { name: doc.source });
  if (reply.status === 401) return sheet.close(); // the page is locked, and nothing may stay on screen
  if ($("chunks-title").textContent !== doc.source) return; // another document was opened meanwhile
  const body = reply.ok ? reply.body : { chunks: [], problem: problem(reply) };
  const list = el("ol", "", { className: "chunk-list" });
  list.append(...body.chunks.map(chunkCard));
  const notes = [body.problem, body.truncated ? `Only the first ${portal.number(body.chunks.length)} chunks are shown.` : null, !body.problem && !body.chunks.length ? "No chunks were found." : null];
  $("chunks-body").replaceChildren(...notes.filter(Boolean).map((text) => el("p", text, { className: "muted-line" })), list);
}

function pagerButtons(pages) {
  const make = (label, target, props = {}) => {
    const button = el("button", label, { type: "button", ...props });
    button.addEventListener("click", () => {
      page = target;
      renderDocs();
    });
    return button;
  };
  const numbers = [...new Set([1, 2, pages, page - 1, page, page + 1])].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
  const nodes = [make("Prev", page - 1, { disabled: page === 1 })];
  numbers.forEach((n, i) => {
    if (i && n - numbers[i - 1] > 1) nodes.push(el("span", "…", { className: "gap" }));
    const button = make(String(n), n);
    if (n === page) button.setAttribute("aria-current", "true");
    nodes.push(button);
  });
  nodes.push(make("Next", page + 1, { disabled: page === pages }));
  return nodes;
}

function renderDocs() {
  const list = visibleDocs();
  const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  page = Math.min(Math.max(page, 1), pages);
  const slice = list.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const showUpdated = (report?.documents ?? []).some((doc) => doc.updated_at); // a column of dashes says nothing
  $("col-updated").hidden = !showUpdated;
  $("doc-rows").replaceChildren(...slice.map((doc) => row(doc, showUpdated)));
  $("empty").hidden = list.length > 0;
  if (!list.length) {
    const unread = report?.documents == null;
    const filtering = !unread && report.documents.length > 0;
    $("empty-title").textContent = unread ? "The documents could not be read" : filtering ? "No matching documents" : "No documents yet";
    $("empty-text").textContent = unread
      ? "The reason is above. Once it is fixed, press Refresh."
      : filtering
        ? "Try a different search or clear the filters."
        : "Upload a PDF, Word, Markdown or text file and it will appear here once it is indexed.";
  }
  const from = list.length ? (page - 1) * PAGE_SIZE + 1 : 0;
  $("showing").replaceChildren(...(list.length ? ["Showing ", el("b", `${from} to ${from + slice.length - 1}`), " of ", el("b", String(list.length)), ` ${list.length === 1 ? "document" : "documents"}`] : ["Showing 0 documents"]));
  $("pager").replaceChildren(...(list.length > PAGE_SIZE ? pagerButtons(pages) : []));
}

function showKpis() {
  const { index, documents, problems } = report;
  $("kpi-documents").textContent = documents ? portal.number(documents.length) : "–";
  $("kpi-documents-sub").textContent = report.truncated ? "the list is cut: the index holds more chunks than it reads" : documents ? "the assistant can search" : "";
  $("kpi-chunks").textContent = index ? portal.number(index.chunks) : "–";
  $("kpi-chunks-sub").textContent = index && documents?.length ? `about ${portal.number(Math.round(index.chunks / documents.length))} per document` : "";
  $("kpi-index").textContent = index ? (index.ready ? "Ready" : index.state ?? "Not ready") : "–";
  $("kpi-index-sub").textContent = index ? (index.protected ? "protected from deletion" : "not protected from deletion") : "";
  $("kpi-problems").textContent = portal.number(problems);
  $("kpi-problems-sub").textContent = "failed or refused in the last 30 days";
}

// ---- the record of uploads and deletions ----

function resultBadge(status) {
  const [tone, words] = RESULTS[status] ?? ["error", status];
  const badge = el("span", "", { className: `status ${tone}` });
  badge.append(el("i"), words);
  return badge;
}

function renderRecord() {
  const rows = report.uploads.map((upload) => {
    const file = el("td");
    file.append(el("strong", upload.file), ...(Number.isFinite(upload.size_bytes) ? [el("small", formatSize(upload.size_bytes), { className: "file-size" })] : []));
    const result = el("td");
    result.append(resultBadge(upload.status));
    const tr = el("tr");
    tr.append(el("td", friendlyDate(upload.created_at), { className: "when" }), file, result, el("td", portal.number(upload.chunks), { className: "mono-cell right" }), el("td", upload.error ?? "", { className: "reason" }));
    return tr;
  });
  $("record-rows").replaceChildren(...rows);
  $("record-empty").hidden = rows.length > 0;
}

let reading = false; // a refresh is in progress
let readAgain = false; // something changed while it was: read once more when it ends

function showSkeletons() {
  $("kpis").classList.add("loading");
  $("doc-rows").replaceChildren(...portal.skeletonRows(4));
  $("record-rows").replaceChildren(...portal.skeletonRows(5, 3));
  $("showing").textContent = "Loading…";
}

async function refresh() {
  if (reading) {
    readAgain = true;
    return;
  }
  reading = true;
  setBusy("#refresh", true);
  if (!report) showSkeletons(); // reading Pinecone takes a few seconds
  const reply = await portal.get("kb");
  setBusy("#refresh", false);
  reading = false;
  $("kpis").classList.remove("loading");
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  if (reply.ok) {
    report = reply.body;
    showNote(report.problem ?? "", "bad");
    showKpis();
    renderDocs();
    renderRecord();
  } else {
    if (!report) {
      $("doc-rows").replaceChildren();
      $("record-rows").replaceChildren();
      $("showing").textContent = "";
    }
    showNote(problem(reply), "bad");
  }
  if (readAgain) {
    readAgain = false;
    refresh();
  }
}

// ---- wiring ----

const input = $("file-input");
const chooseFiles = () => input.click();
$("browse-btn").addEventListener("click", chooseFiles);
$("header-upload-btn").addEventListener("click", () => ($("upload-panel").hidden ? openUpload() : closeUpload()));
$("upload-close").addEventListener("click", closeUpload);
input.addEventListener("change", () => {
  addFiles(input.files);
  input.value = "";
});

// A file dragged onto the page opens the upload box, and a file dropped beside it does not make the browser leave the page.
const holdsFiles = (event) => event.dataTransfer?.types.includes("Files");
document.addEventListener("dragenter", (event) => holdsFiles(event) && openUpload());
for (const type of ["dragover", "drop"]) document.addEventListener(type, (event) => holdsFiles(event) && event.preventDefault());

const zone = $("dropzone");
["dragenter", "dragover"].forEach((type) =>
  zone.addEventListener(type, (event) => {
    event.preventDefault();
    zone.classList.add("over");
  }),
);
["dragleave", "drop"].forEach((type) => zone.addEventListener(type, () => zone.classList.remove("over")));
zone.addEventListener("drop", (event) => {
  event.preventDefault();
  addFiles(event.dataTransfer.files);
});

$("cancel-btn").addEventListener("click", cancelUploads);
$("refresh").addEventListener("click", refresh);
["search", "format-filter"].forEach((id) =>
  $(id).addEventListener("input", () => {
    page = 1;
    if (report) renderDocs();
  }),
);

renderProgress();

const asked = new URLSearchParams(location.search);
if (asked.get("add")) {
  openUpload();
  if (asked.get("for")) {
    $("for-note").textContent = `Add a document that answers: “${asked.get("for")}”`;
    $("for-note").hidden = false;
  }
}
$("chunks-close").addEventListener("click", () => sheet.close());
sheet.addEventListener("click", (event) => event.target === sheet && sheet.close()); // a click on the dimmed page behind it

// The page stays hidden until staff.js has checked who is signed in. It loads itself each time it opens, and files that waited go up.
staff.guard(() => {
  refresh();
  pump();
});
