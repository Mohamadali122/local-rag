"use strict";
// All file-derived text goes through textContent / createTextNode. No innerHTML with data, ever.
const $ = (s) => document.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v; else if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else e[k] = v;
  }
  for (const c of kids) if (c != null) e.append(typeof c === "string" ? document.createTextNode(c) : c);
  return e;
};
const api = async (path, opts = {}) => {
  const r = await fetch(path, { ...opts, headers: { "X-RAG-Client": "1", ...(opts.body ? { "Content-Type": "application/json" } : {}) } });
  if (!r.ok) throw new Error((await r.text()).slice(0, 300));
  return r.json();
};
const loc = (s) => [s.root + "/" + s.path,
  s.page ? (s.method === "pptx" ? "slide " : "p.") + s.page : null,
  s.line_start ? (s.method === "xlsx" ? "rows " : "L") + s.line_start + "-" + s.line_end : null,
  s.method === "pdf-ocr" || s.method === "image-ocr" ? "OCR" : null].filter(Boolean).join(" · ");
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "");

// ---- tabs ----
document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("active"));
  b.classList.add("active"); $("#tab-" + b.dataset.tab).classList.add("active");
  if (b.dataset.tab === "docs") loadDocs();
  if (b.dataset.tab === "status") loadStatus();
  if (b.dataset.tab === "settings") loadSettings();
}));

// ---- preview ----
async function preview(chunkId) {
  const d = await api("/api/chunks/" + chunkId);
  $("#pv-title").textContent = loc(d);
  const body = $("#pv-body"); body.replaceChildren();
  if (d.heading) body.append(el("p", { class: "muted" }, "Section: " + d.heading));
  for (const c of d.context) body.append(el("div", { class: "excerpt " + (c.id === d.chunk_id ? "hit" : "ctx") }, c.text));
  body.append(el("p", { class: "muted" }, "Extraction: " + d.method));
  $("#preview").showModal();
}
$("#pv-close").addEventListener("click", () => $("#preview").close());

// ---- chat ----
let history = [];
function renderAnswer(node, text, sources) {
  node.replaceChildren();
  const byLabel = Object.fromEntries(sources.map((s) => [s.label, s]));
  const re = /\[(S\d+(?:\s*[,;]\s*S\d+)*)\]/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    node.append(text.slice(last, m.index));
    node.append("[");
    m[1].split(/\s*[,;]\s*/).forEach((lab, i) => {
      if (i) node.append(", ");
      const s = byLabel[lab];
      node.append(s ? el("span", { class: "cite", title: loc(s), on: { click: () => preview(s.chunk_id) } }, lab) : lab);
    });
    node.append("]");
    last = re.lastIndex;
  }
  node.append(text.slice(last));
}

$("#question").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); } });
$("#reset").addEventListener("click", () => { history = []; $("#messages").replaceChildren(); });
$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#question").value.trim(); if (!q) return;
  $("#question").value = ""; $("#send").disabled = true;
  $("#messages").append(el("div", { class: "msg user" }, q));
  const box = el("div", { class: "msg" }); const text = el("div", {}, "…"); box.append(text); $("#messages").append(box);
  let answer = "", sources = [];
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json", "X-RAG-Client": "1" },
      body: JSON.stringify({ question: q, history, root: $("#chat-root").value || null }) });
    if (!r.ok) throw new Error(await r.text());
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2);
        if (!line.startsWith("data: ")) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.type === "token") { answer += ev.text; renderAnswer(text, answer, sources); }
        else if (ev.type === "sources") sources = ev.sources;
        else if (ev.type === "warning") box.append(el("div", { class: "note warn" }, "⚠ " + ev.message));
        else if (ev.type === "error") box.append(el("div", { class: "note bad" }, "Error: " + ev.message));
        else if (ev.type === "done") {
          answer = ev.clean_answer || answer; renderAnswer(text, answer, sources);
          if (ev.invalid && ev.invalid.length) box.append(el("div", { class: "note bad" }, "Removed citations to non-existent sources: S" + ev.invalid.join(", S")));
          if (ev.no_citations && !ev.insufficient_evidence) box.append(el("div", { class: "note warn" }, "This answer cites no sources. Treat it as unsupported."));
          if (ev.timing) box.append(el("div", { class: "muted" }, "first token " + ev.timing.first_token_s + "s · total " + ev.timing.total_s + "s"));
        }
      }
    }
    if (sources.length) {
      const sbox = el("div", { class: "sources" }, el("div", { class: "muted" }, "Evidence used:"));
      for (const s of sources) sbox.append(el("details", { class: "src" },
        el("summary", {}, s.label + " — " + loc(s) + (s.method && s.method !== "text" ? " (" + s.method + ")" : "")),
        el("div", { class: "excerpt" }, s.excerpt),
        el("button", { class: "secondary", on: { click: () => preview(s.chunk_id) } }, "Open in context")));
      box.append(sbox);
    }
    history.push({ role: "user", content: q }, { role: "assistant", content: answer });
    history = history.slice(-12);
  } catch (err) {
    box.append(el("div", { class: "note bad" }, "Request failed: " + err.message));
  } finally { $("#send").disabled = false; }
});

// ---- search ----
$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const p = new URLSearchParams({ q: $("#sq").value, mode: $("#smode").value, k: "20", rerank: $("#srerank").checked ? "true" : "false" });
  if ($("#sroot").value) p.set("root", $("#sroot").value);
  if ($("#sext").value.trim()) p.set("ext", $("#sext").value.trim());
  const res = $("#results"); res.replaceChildren();
  try {
    const d = await api("/api/search?" + p);
    $("#search-meta").textContent = d.results.length + " results in " + d.ms + " ms" + (d.warnings.length ? " — " + d.warnings.join("; ") : "");
    for (const h of d.results) res.append(el("div", { class: "result" },
      el("div", { class: "loc", on: { click: () => preview(h.chunk_id) } }, loc(h)),
      el("div", { class: "muted" }, (h.rerank_score != null ? "mLateOn " + h.rerank_score + " · " : "") + "rrf " + h.score + (h.keyword_rank ? " · keyword #" + h.keyword_rank : "") + (h.dense_score != null ? " · cosine " + h.dense_score : "") + (h.heading ? " · " + h.heading : "")),
      el("div", { class: "excerpt" }, h.excerpt)));
  } catch (err) { $("#search-meta").textContent = "Search failed: " + err.message; }
});

// ---- documents ----
async function loadDocs() {
  const [roots, sels] = await Promise.all([api("/api/roots"), api("/api/selections")]);
  $("#roots").replaceChildren(...roots.map((r) => {
    const n = (sels[r.name] || []).length;
    return el("div", { class: "root" },
      el("strong", {}, r.name === "uploads" ? "uploads (copies)" : r.name),
      el("div", { class: "muted" }, r.documents + " files · " + r.chunks + " chunks · " + r.errors + " errors"),
      el("div", { class: "muted" }, n ? "Indexing " + n + " selected item" + (n > 1 ? "s" : "") : "Indexing whole folder"),
      el("button", { class: "secondary small", on: { click: () => openPicker(r.name) } }, "Choose what to index…"));
  }));
  if (!roots.length) $("#roots").append(el("p", { class: "note warn" }, "No sources yet. Upload files below, or approve a folder that stays in sync."));
  const p = new URLSearchParams(); if ($("#dq").value) p.set("q", $("#dq").value); if ($("#dstatus").value) p.set("status", $("#dstatus").value);
  const docs = await api("/api/documents?" + p);
  $("#doclist").replaceChildren(...docs.map((d) => el("tr", {},
    el("td", {}, d.root), el("td", {}, d.rel_path), el("td", { class: d.status === "error" ? "err" : "" }, d.status + (d.error ? ": " + d.error : "")),
    el("td", {}, String(d.n_chunks)), el("td", {}, when(d.indexed_at)),
    el("td", {}, d.root === "uploads" ? el("button", { class: "secondary small", on: { click: () => removeUpload(d.rel_path) } }, "Remove") : null))));
}
async function removeUpload(path) {
  if (!confirm("Remove the uploaded copy " + path + " from the app? (Your original file is not touched.)")) return;
  await api("/api/uploads?" + new URLSearchParams({ path }), { method: "DELETE" });
  setTimeout(loadDocs, 1500);
}

// ---- choose what to index (tree picker) ----
let pick = { root: null, sel: new Set() };
const covered = (p) => [...pick.sel].some((s) => p === s || p.startsWith(s + "/"));
async function openPicker(root) {
  const sels = await api("/api/selections");
  pick = { root, sel: new Set(sels[root] || []) };
  $("#pk-title").textContent = "Choose what to index in " + root;
  $("#pk-tree").replaceChildren(el("p", { class: "muted" }, "Loading…"));
  $("#picker").showModal();
  try { $("#pk-tree").replaceChildren(await treeLevel("")); } catch (e) { $("#pk-tree").replaceChildren(el("p", { class: "note bad" }, e.message)); }
  refreshPicker();
}
async function treeLevel(path) {
  const d = await api("/api/browse?" + new URLSearchParams({ root: pick.root, path }));
  const ul = el("ul", { class: "tree" });
  for (const e of d.entries) {
    const p = (path ? path + "/" : "") + e.name;
    const cb = el("input", { type: "checkbox", on: { change: () => togglePick(p, cb.checked) } });
    cb.dataset.path = p; cb.dataset.unsupported = e.type === "file" && !e.supported ? "1" : "";
    if (e.type === "dir") {
      const det = el("details", {}, el("summary", {}, cb, " " + e.name + "/"));
      det.addEventListener("toggle", async () => {
        if (!det.open || det.dataset.loaded) return;
        det.dataset.loaded = "1";
        try { det.append(await treeLevel(p)); } catch (err) { det.append(el("p", { class: "note bad" }, err.message)); }
        refreshPicker();
      });
      ul.append(el("li", {}, det));
    } else {
      ul.append(el("li", {}, el("label", { class: e.supported ? "" : "muted" }, cb, " " + e.name + (e.supported ? "" : "  (type not supported yet)"))));
    }
  }
  if (!d.entries.length) ul.append(el("li", { class: "muted" }, "(empty)"));
  if (d.truncated) ul.append(el("li", { class: "muted" }, "… more items not shown"));
  return ul;
}
function togglePick(p, on) {
  if (on) { for (const s of [...pick.sel]) if (s.startsWith(p + "/")) pick.sel.delete(s); pick.sel.add(p); }
  else pick.sel.delete(p);
  refreshPicker();
}
function refreshPicker() {
  for (const cb of document.querySelectorAll("#pk-tree input[type=checkbox]")) {
    const p = cb.dataset.path, viaParent = covered(p) && !pick.sel.has(p);
    cb.checked = covered(p);
    cb.disabled = !!cb.dataset.unsupported || viaParent;  // to untick a child, untick its parent folder first
  }
  const n = pick.sel.size;
  $("#pk-summary").textContent = n ? n + " item" + (n > 1 ? "s" : "") + " selected" : "Nothing ticked: the whole folder is indexed";
}
async function savePicker(paths) {
  await api("/api/selections", { method: "PUT", body: JSON.stringify({ root: pick.root, paths }) });
  $("#picker").close();
  setTimeout(loadDocs, 1500);
}
$("#pk-save").addEventListener("click", () => savePicker([...pick.sel]));
$("#pk-all").addEventListener("click", () => savePicker([]));
$("#pk-cancel").addEventListener("click", () => $("#picker").close());

// ---- upload files / folders (copies stored in the app) ----
let uploadInfo = null;
async function fileOfEntry(entry) { return new Promise((res, rej) => entry.file(res, rej)); }
async function readEntry(entry, prefix) {
  if (entry.isFile) return [{ file: await fileOfEntry(entry), path: prefix + entry.name }];
  const reader = entry.createReader(), out = [];
  for (;;) {
    const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
    if (!batch.length) return out;
    for (const e of batch) out.push(...await readEntry(e, prefix + entry.name + "/"));
  }
}
async function uploadItems(items) {
  if (!uploadInfo) uploadInfo = (await api("/api/health")).upload;
  const exts = new Set(uploadInfo.extensions), skipDirs = new Set(uploadInfo.excluded_dirs), max = uploadInfo.max_file_mb * 1024 * 1024;
  const skipped = { type: 0, size: 0, hidden: 0 }, todo = [];
  for (const it of items) {
    const parts = it.path.split("/"), name = parts[parts.length - 1], dot = name.lastIndexOf(".");
    if (parts.some((s) => s.startsWith(".") || s.startsWith("~$") || skipDirs.has(s))) skipped.hidden++;
    else if (dot < 0 || !exts.has(name.slice(dot).toLowerCase())) skipped.type++;
    else if (it.file.size > max) skipped.size++;
    else todo.push(it);
  }
  const st = $("#up-status"); let done = 0, failed = [];
  const show = () => { st.className = "note"; st.textContent = "Uploading " + done + " / " + todo.length + "…"; };
  show();
  const queue = todo.slice();
  await Promise.all([0, 1, 2].map(async () => {
    for (let it; (it = queue.shift());) {
      try {
        const r = await fetch("/api/uploads?" + new URLSearchParams({ path: it.path }),
          { method: "PUT", headers: { "X-RAG-Client": "1", "Content-Type": "application/octet-stream" }, body: it.file });
        if (!r.ok) throw new Error((await r.text()).slice(0, 120));
        done++;
      } catch (e) { failed.push(it.path + ": " + e.message); }
      show();
    }
  }));
  if (done) await api("/api/scan", { method: "POST" });
  const notes = [];
  if (skipped.type) notes.push(skipped.type + " skipped (file type not supported yet)");
  if (skipped.size) notes.push(skipped.size + " skipped (over " + uploadInfo.max_file_mb + " MB)");
  if (skipped.hidden) notes.push(skipped.hidden + " skipped (hidden/system folders)");
  if (failed.length) notes.push(failed.length + " failed: " + failed.slice(0, 3).join("; "));
  st.className = "note" + (failed.length ? " bad" : notes.length ? " warn" : "");
  st.textContent = "Uploaded " + done + " file" + (done === 1 ? "" : "s") + (done ? " — indexing now." : ".") + (notes.length ? " " + notes.join(" · ") : "");
  setTimeout(loadDocs, 2500);
}
const pickFiles = (input) => { const items = [...input.files].map((f) => ({ file: f, path: f.webkitRelativePath || f.name })); input.value = ""; if (items.length) uploadItems(items); };
$("#up-files-btn").addEventListener("click", () => $("#up-files").click());
$("#up-dir-btn").addEventListener("click", () => $("#up-dir").click());
$("#up-files").addEventListener("change", (e) => pickFiles(e.target));
$("#up-dir").addEventListener("change", (e) => pickFiles(e.target));
const dz = $("#dropzone");
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
dz.addEventListener("dragleave", () => dz.classList.remove("over"));
dz.addEventListener("drop", async (e) => {
  e.preventDefault(); dz.classList.remove("over");
  const entries = [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  const items = [];
  for (const en of entries) items.push(...await readEntry(en, ""));
  if (items.length) uploadItems(items);
});
$("#dq").addEventListener("input", () => loadDocs()); $("#dstatus").addEventListener("change", () => loadDocs());
$("#rescan").addEventListener("click", async () => { await api("/api/scan", { method: "POST" }); $("#rescan").textContent = "Scan queued"; setTimeout(() => { $("#rescan").textContent = "Rescan now"; loadDocs(); }, 3000); });

// ---- status dashboard (container-side; GPU/VRAM is reported on the host by discover.ps1) ----
const mb = (b) => (b == null ? "–" : b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(1) + " MB");
const sec = (s) => (s == null ? "–" : s < 1 ? Math.round(s * 1000) + " ms" : s.toFixed(1) + " s");
const kv = (k, v) => el("div", { class: "kv" }, el("span", {}, k), el("span", {}, String(v)));
const bar = (frac, usage = true) => { const b = el("div", { class: "bar" + (!usage ? " progress" : frac > 0.9 ? " bad" : frac > 0.75 ? " warn" : "") }, el("i")); b.firstChild.style.width = Math.min(100, Math.round(frac * 100)) + "%"; return b; };
const card = (title, ...kids) => el("div", { class: "card" }, el("h4", {}, title), ...kids);
let statusTimer = null;
async function loadStatus() {
  const [m, h] = await Promise.all([api("/api/metrics"), api("/api/health")]);
  $("#status").textContent = JSON.stringify(h, null, 2);
  const c = m.container, st = m.storage, ix = m.index, r = m.reranker, ms = m.model_server, sc = m.scan;
  const memFrac = c.memory_limit_bytes ? c.memory_bytes / c.memory_limit_bytes : 0;
  const diskFrac = 1 - st.volume_free_bytes / st.volume_total_bytes;
  const rv = r.vectors;
  $("#dash").replaceChildren(
    card("App container", kv("Memory", mb(c.memory_bytes) + " / " + mb(c.memory_limit_bytes)), bar(memFrac),
      kv("CPU", (c.cpu_percent == null ? "…" : c.cpu_percent + " %") + " of " + c.cpus + " CPU"), kv("App process RSS", mb(c.app_rss_bytes))),
    card("Storage", kv("Database", mb(st.db_bytes)), kv("· reranker vectors", mb(st.late_vector_bytes)), kv("Uploads", mb(st.uploads_bytes)),
      kv("Volume free", mb(st.volume_free_bytes) + " of " + mb(st.volume_total_bytes)), bar(diskFrac)),
    card("Index", kv("Files", ix.documents + " (" + ix.ok + " ok, " + ix.errors + " errors, " + ix.empty + " empty)"), kv("Chunks", ix.chunks),
      ...Object.entries(ix.by_parser).map(([p, n]) => kv("· " + p, n)),
      ...Object.entries(ix.chunks_by_method).filter(([k]) => k.includes("ocr")).map(([k, n]) => kv("OCR chunks (" + k + ")", n))),
    card("Reranker (mLateOn)", kv("Status", r.status + (r.enabled === false ? " (disabled in Settings)" : "")),
      ...(rv ? [kv("Vectors", rv.done + " / " + rv.total), bar(rv.total ? rv.done / rv.total : 1, false)] : []),
      ...(r.error ? [el("div", { class: "note bad" }, r.error)] : [])),
    card("Scanner", kv("State", sc.running ? "scanning " + (sc.current || "") : "idle"), kv("Last finished", when(sc.last_finished)),
      ...(sc.last_report ? Object.entries(sc.last_report).filter(([, v]) => v).map(([k, v]) => kv("· " + k, v)) : [])),
    card("Latency (recent, this session)", kv("Search p50 / p95", sec(m.latency.search.p50_s) + " / " + sec(m.latency.search.p95_s) + " (n=" + m.latency.search.n + ")"),
      kv("Answer p50 / p95", sec(m.latency.answer.p50_s) + " / " + sec(m.latency.answer.p95_s) + " (n=" + m.latency.answer.n + ")"),
      kv("First token p50", sec(m.latency.first_token.p50_s))),
    card("LM Studio", kv("Reachable", ms.ok ? "yes" : "no — " + (ms.error || "")),
      ...(ms.loaded || []).map((x) => kv(x.id, (x.type || "") + (x.context ? " · ctx " + x.context : "") + (x.quantization ? " · " + x.quantization : ""))),
      ...(ms.ok && !ms.llm_available ? [el("div", { class: "note warn" }, "Chat model not loaded")] : []),
      ...(ms.ok && !ms.embed_available ? [el("div", { class: "note warn" }, "Embedding model not loaded")] : [])));
  clearTimeout(statusTimer);
  if ($("#tab-status").classList.contains("active")) statusTimer = setTimeout(() => loadStatus().catch(() => {}), 5000);
  return h;
}

// ---- settings (tuning knobs) ----
let knobs = {};
async function loadSettings() {
  knobs = await api("/api/settings");
  $("#settings-msg").textContent = "";
  $("#settings-rows").replaceChildren(...Object.entries(knobs).map(([k, s]) => {
    const input = s.type === "bool" ? el("input", { type: "checkbox", checked: s.value, name: k })
      : el("input", { type: "number", name: k, value: s.value, min: s.min, max: s.max, step: s.type === "int" ? "1" : "any", required: true });
    return el("tr", {},
      el("td", {}, el("div", { class: s.overridden ? "overridden" : "" }, k), el("div", { class: "muted" }, s.help)),
      el("td", {}, input), el("td", { class: "muted" }, String(s.default)),
      el("td", {}, s.overridden ? el("button", { type: "button", class: "secondary small", on: { click: () => saveSettings({ [k]: null }) } }, "Reset") : null));
  }));
}
async function saveSettings(body) {
  try { await api("/api/settings", { method: "PUT", body: JSON.stringify(body) }); await loadSettings(); $("#settings-msg").textContent = "Saved."; }
  catch (err) { $("#settings-msg").textContent = "Not saved: " + err.message; }
}
$("#settings-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const body = {};
  for (const [k, s] of Object.entries(knobs)) {
    const i = $("#settings-form [name='" + k + "']");
    const v = s.type === "bool" ? i.checked : Number(i.value);
    if (v !== s.value) body[k] = v;
  }
  if (Object.keys(body).length) saveSettings(body); else $("#settings-msg").textContent = "Nothing changed.";
});
async function refreshPill() {
  try {
    const h = await api("/api/health");
    const ms = h.model_server, ok = ms.ok && ms.llm_available && ms.embed_available;
    $("#pill").className = "pill " + (ok ? "ok" : "bad");
    const rv = h.reranker && h.reranker.vectors;
    const rr = h.reranker.status === "error" ? " · reranker error" : (rv && rv.done < rv.total ? " · reranker " + rv.done + "/" + rv.total : "");
    $("#pill").textContent = ok ? h.index.documents + " files · " + h.index.chunks + " chunks" + (h.scan.running ? " · indexing…" : "") + rr
      : (ms.ok ? "model not loaded in LM Studio" : "LM Studio: " + (ms.error || "unreachable"));
    for (const sel of ["#chat-root", "#sroot"]) {
      const cur = $(sel).value;
      $(sel).replaceChildren(el("option", { value: "" }, "All folders"), ...h.roots.map((r) => el("option", { value: r }, r)));
      $(sel).value = cur;
    }
  } catch (e) { $("#pill").className = "pill bad"; $("#pill").textContent = "backend unreachable"; }
}
refreshPill(); setInterval(refreshPill, 10000);
