// Knowledge Base: what the assistant can search, and how to change it.
// Data: GET /api/staff/kb (the documents, read from Pinecone, and the record of uploads), POST /api/ingest (add or replace a document) and
// DELETE /api/documents/{name}. See app/control/kb.py and app/api/admin.py.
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

const showNote = (text, tone = "") => Object.assign($("note"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });
const showResult = (text, tone = "") => Object.assign($("result"), { textContent: text, className: `form-note ${tone}`.trim(), hidden: !text });

function renderIssues() {
  $("issues").replaceChildren(...issues.map((text) => el("li", text)));
  $("issues").hidden = issues.length === 0;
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

function send(file) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    active.xhr = xhr;
    xhr.open("POST", "/api/ingest");
    xhr.setRequestHeader("X-Admin-Key", adminKey.get());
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
  if (active || !queue.length || !adminKey.get()) return; // while the page is locked the files wait, and go on once the key is entered again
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

function statusBadge(doc) {
  const failed = lastUploadFailed(doc);
  const badge = el("span", "", { className: `status ${failed ? "failed" : "ready"}` });
  badge.append(el("i"), failed ? "Last upload failed" : "Indexed");
  return badge;
}

function detailLine(doc) {
  if (lastUploadFailed(doc)) return `Last upload failed: ${(doc.last_upload.error ?? "no reason recorded").replace(/\.$/, "")}. The earlier version is still in the knowledge base.`;
  return doc.title ?? "";
}

function row(doc) {
  const kind = formatKind(doc.source);
  const failed = lastUploadFailed(doc);
  const badge = el("span", KIND_BADGE[kind] ?? (kind.toUpperCase().slice(0, 4) || "FILE"), { className: `doc-icon ${failed ? "failed" : kind}` });
  const name = el("div", "", { className: `doc-name${failed ? " failed" : ""}` });
  name.append(el("strong", doc.source), el("small", detailLine(doc)));
  const cell = el("div", "", { className: "doc-cell" });
  cell.append(badge, name);
  const remove = el("button", "", { type: "button", className: "icon-only danger", title: "Delete from the knowledge base" });
  remove.setAttribute("aria-label", `Delete ${doc.source}`);
  remove.append(icon("delete", "ms-base"));
  remove.addEventListener("click", () => removeDocument(doc));
  const actions = el("div", "", { className: "actions" });
  actions.append(remove);
  const cells = [el("td"), el("td", KIND_LABEL[kind] ?? (kind.toUpperCase() || "–"), { className: "mono-cell" }), el("td", portal.number(doc.chunks), { className: "mono-cell" }),
    el("td", doc.updated_at ? friendlyDate(doc.updated_at) : "Not recorded", { className: "when" }), el("td"), el("td", "", { className: "right" })];
  cells[0].append(cell);
  cells[4].append(statusBadge(doc));
  cells[5].append(actions);
  const tr = el("tr");
  tr.append(...cells);
  return tr;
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
  $("doc-rows").replaceChildren(...slice.map(row));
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
  $("kpi-index-sub").textContent = index ? `${index.dimension} numbers per vector · ${index.protected ? "deletion protected" : "not deletion protected"}` : "";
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

async function refresh() {
  if (reading) {
    readAgain = true;
    return;
  }
  reading = true;
  setBusy("#refresh", true);
  const reply = await portal.get("kb");
  setBusy("#refresh", false);
  reading = false;
  if (reply.status === 401) return; // the key was refused: the page is locked, and asks for it again
  if (reply.ok) {
    report = reply.body;
    showNote(report.problem ?? "", "bad");
    showKpis();
    renderDocs();
    renderRecord();
  } else {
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
$("header-upload-btn").addEventListener("click", chooseFiles);
input.addEventListener("change", () => {
  addFiles(input.files);
  input.value = "";
});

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
$("lock-btn").addEventListener("click", () => staff.lock("The Knowledge Base is locked. Enter the admin key to open it again."));
["search", "format-filter"].forEach((id) =>
  $(id).addEventListener("input", () => {
    page = 1;
    if (report) renderDocs();
  }),
);

renderProgress();
// The page stays hidden until the server accepts the admin key. It loads itself each time it opens, and files that waited for the key go up.
staff.guard(() => {
  refresh();
  pump();
});
