// The web page. Plain JavaScript, no build step and nothing loaded from the internet.
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
let status = null, timer = null, page = "";

// ---------- helpers ----------
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else if (k in el && !["list", "form"].includes(k) && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(3)) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
}
const esc = s => s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const size = b => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
const gb = mb => (mb / 1024).toFixed(1) + " GB";
const n = x => Number(x || 0).toLocaleString("en");
const plural = (x, w) => `${n(x)} ${w}${x === 1 ? "" : "s"}`;
const pct = x => Math.round(x * 100) + "%";

async function api(path, body, method) {
  const opt = { method: method || (body === undefined ? "GET" : "POST") };
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers = { "Content-Type": "application/json" }; }
  let r;
  try { r = await fetch("/api" + path, opt); }
  catch { throw new Error("SuperRAG is not running. Start it again and reload this page."); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The request failed. Check the values and try again.");
  return data;
}
let toastTimer;
function toast(text) {
  const t = $("#toast");
  t.textContent = text; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), Math.max(3500, text.length * 60));
}
const run = fn => async ev => {
  const b = ev?.currentTarget;
  if (b?.tagName === "BUTTON") b.disabled = true;
  try { await fn(ev); } catch (e) { toast(e.message); } finally { if (b?.tagName === "BUTTON") b.disabled = false; }
};
function dialog(title, content, actions) {
  const d = $("#dialog");
  return new Promise(done => {
    const finish = v => { d.close(); done(v); };
    d.replaceChildren(h("h2", {}, title), content, h("div", { class: "end" },
      actions.map(([label, value, cls]) => h("button", { class: cls || "", onclick: () => finish(typeof value === "function" ? value() : value) }, label))));
    d.oncancel = () => done(null);
    d.showModal();
  });
}
const confirmBox = (title, text, yes) => dialog(title, h("p", {}, text), [["Cancel", false], [yes, true, "danger"]]);
async function prompt2(title, label, value = "") {
  const i = h("input", { style: "width:100%" }); i.value = value;
  const p = dialog(title, h("label", { class: "field" }, h("span", {}, label), i), [["Cancel", null], ["Save", () => i.value.trim(), "main"]]);
  i.focus(); i.select();
  i.onkeydown = e => { if (e.key === "Enter" && !e.isComposing) $("#dialog .main").click(); };
  return p;
}

// A small Markdown reader. Text is escaped first, so documents cannot add HTML.
function markdown(src) {
  const inline = s => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[(\d+)\]/g, '<button class="cite" data-n="$1" aria-label="Source $1">$1</button>');
  const out = [], lines = src.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("```")) {
      const buf = []; while (++i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i]);
      out.push(`<pre>${esc(buf.join("\n"))}</pre>`);
    } else if (/^\s*\|.*\|/.test(l) && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1] || "")) {
      const cells = x => x.trim().replace(/^\||\|$/g, "").split("|").map(c => inline(c.trim()));
      let t = "<div class=scroll><table><thead><tr>" + cells(l).map(c => `<th>${c}</th>`).join("") + "</tr></thead><tbody>";
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) t += "<tr>" + cells(lines[i]).map(c => `<td>${c}</td>`).join("") + "</tr>";
      i--; out.push(t + "</tbody></table></div>");
    } else if (/^#{1,6}\s/.test(l)) out.push(`<h3>${inline(l.replace(/^#+\s/, ""))}</h3>`);
    else if (/^\s*([-*•]|\d+[.)])\s/.test(l)) {
      const ol = /^\s*\d/.test(l), items = [];
      for (; i < lines.length && /^\s*([-*•]|\d+[.)])\s/.test(lines[i]); i++) items.push(`<li>${inline(lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, ""))}</li>`);
      i--; out.push(ol ? `<ol start="${parseInt(l)}">${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`);
    } else if (l.trim()) {
      const buf = [l]; while (i + 1 < lines.length && lines[i + 1].trim() && !/^(\s*([-*•]|\d+[.)])\s|#|```|\s*\|)/.test(lines[i + 1])) buf.push(lines[++i]);
      out.push(`<p>${buf.map(inline).join("<br>")}</p>`);
    }
  }
  return out.join("");
}

// ---------- machine status in the sidebar ----------
async function refreshStatus() {
  try { status = await api("/status"); } catch { $("#machine").textContent = "Not running"; return; }
  const hw = status.hardware, g = hw.gpu, el = [];
  const meter = (label, used, total) => [h("div", {}, h("b", {}, label), ` ${gb(used)} of ${gb(total)}`), h("div", { class: "meter" }, h("i", { style: `width:${Math.min(100, 100 * used / total)}%` }))];
  if (status.job) el.push(h("p", {}, h("a", { href: "#tune" }, status.job.stage), ` ${pct(status.job.progress)}`));
  if (status.counts.waiting) el.push(h("p", {}, `Indexing ${plural(status.counts.waiting, "file")}`));
  if (g) el.push(meter("GPU", g.used_mb, g.vram_mb));
  el.push(meter("Memory", hw.ram_used_mb, hw.ram_mb));
  $("#machine").replaceChildren(...el.flat());
}

// ---------- Ask ----------
const ask = { chat: null, sets: null, messages: [], running: null, src: null, on: 0 };
async function pageAsk(id) {
  if (!ask.running) { ask.chat = id ? +id : null; ask.messages = id ? await api("/chats/" + id) : []; }
  const last = [...ask.messages].reverse().find(m => m.sources?.length);
  ask.src = last || null; ask.on = 0;
  const [chats, sets] = await Promise.all([api("/chats"), api("/collections")]);
  if (ask.sets) ask.sets = ask.sets.filter(i => sets.some(s => s.id === i));
  const input = h("textarea", { rows: 2, placeholder: "Ask about your documents", "aria-label": "Question" });
  input.oninput = () => { input.style.height = "auto"; input.style.height = input.scrollHeight + "px"; };
  input.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); } };
  const pick = h("select", { "aria-label": "Dataset to search", onchange: () => ask.sets = pick.value ? [+pick.value] : null },
    h("option", { value: "" }, "All datasets"), sets.map(s => h("option", { value: String(s.id), selected: !!ask.sets?.includes(s.id) }, s.name)));
  const btn = h("button", { class: "main", id: "send", onclick: () => ask.running ? stopAsk() : send(input.value) }, ask.running ? "Stop" : "Ask");
  main.replaceChildren(h("div", { class: "ask nosrc" },
    h("div", { class: "chats" }, h("button", { onclick: () => { if (!ask.running) location.hash = "#ask"; if (location.hash === "#ask") route(); } }, "New chat"),
      chats.map(c => h("div", { class: "chat" + (c.id === ask.chat ? " on" : "") }, h("a", { href: "#ask/" + c.id, title: c.title }, c.title),
        h("button", { "aria-label": "Delete chat " + c.title, onclick: run(async () => { await api("/chats/" + c.id, undefined, "DELETE"); if (c.id === ask.chat) location.hash = "#ask"; else route(); }) }, "×")))),
    h("div", { class: "talk" }, h("div", { class: "log", id: "log" }),
      h("div", { class: "composer" }, h("div", { class: "box" }, input, h("div", { class: "row" }, pick, h("span", { class: "grow" }), btn)))),
    h("aside", { class: "sources", id: "sources", hidden: true, "aria-label": "Sources" })));
  drawLog(); input.focus();
}
function drawLog() {
  const log = $("#log"); if (!log) return;
  if (!ask.messages.length) {
    const c = status?.counts, notes = [];
    if (status && !status.ready) notes.push(h("div", { class: "note warn" }, "A model is missing. ", h("a", { href: "#models" }, "See which one on the Models page"), "."));
    if (c && !c.docs) notes.push(h("p", {}, h("a", { href: "#data", class: "btn" }, "Add your first files")));
    log.replaceChildren(h("div", { class: "empty" }, h("h1", {}, "What do you want to know?"),
      h("p", { class: "soft" }, c?.ready ? `Answers come only from your ${plural(c.ready, "document")}, with the source of each statement.` : "Answers come only from the documents that you add, with the source of each statement."), notes));
  } else log.replaceChildren(...ask.messages.map(drawMessage));
  drawSources(); log.scrollTop = log.scrollHeight;
}
const fileTitle = m => m.files[0].cited ? "Source files" : "Files searched";
const filePlaces = f => f.places.slice(0, 4).join("; ") + (f.places.length > 4 ? ` and ${f.places.length - 4} more` : "");
const withFiles = m => m.files?.length ? `${m.text}\n\n${fileTitle(m)}:\n` + m.files.map(f => `- ${f.name}` + (f.places.length ? ` (${filePlaces(f)})` : "")).join("\n") : m.text;
function drawMessage(m) {
  if (m.role === "user") return h("div", { class: "q" }, m.text);
  const el = h("div", { class: "a" });
  if (m.failed) { el.append(h("div", { class: "note bad" }, m.text)); return el; }
  const body = h("div", { html: markdown(m.text || "") });
  el.append(body);
  if (m.status) { el.append(h("div", { class: "status" }, m.status)); m.el = el; return el; }
  for (const w of m.warnings || []) el.append(h("div", { class: "note warn small" }, w));
  if (m.files?.length) el.append(h("div", { class: "files" }, h("h3", {}, fileTitle(m)), h("ul", {}, m.files.map(f => h("li", {},
    h("a", { href: `/api/documents/${f.doc_id}/file` + (f.page ? `#page=${f.page}` : ""), target: "_blank", rel: "noopener", title: "Open file" }, f.name),
    f.places.length ? h("span", { class: "soft" }, " " + filePlaces(f)) : "")))));
  const acts = h("div", { class: "acts" });
  if (m.sources?.length) acts.append(h("button", { class: "link", onclick: () => { ask.src = m; ask.on = 0; drawSources(); } }, plural(m.sources.length, "passage")));
  acts.append(h("button", { class: "link", onclick: run(async () => { await navigator.clipboard.writeText(withFiles(m)); toast("Answer copied"); }) }, "Copy"));
  if (m.id && m.found) {
    const rate = v => run(async () => {
      const r = await api(`/messages/${m.id}/feedback`, { value: m.feedback === v ? 0 : v }); m.feedback = m.feedback === v ? 0 : v; drawLog();
      if (r.example) toast("Saved as a training example");
    });
    acts.append(h("button", { class: "link" + (m.feedback === 1 ? " on" : ""), onclick: rate(1) }, "Correct"), h("button", { class: "link" + (m.feedback === -1 ? " on" : ""), onclick: rate(-1) }, "Wrong"),
      h("button", { class: "link", onclick: run(() => fix(m)) }, "Write a better answer"));
  }
  if (m.seconds) acts.append(h("span", {}, `${m.seconds} s`));
  el.append(acts);
  el.addEventListener("click", e => { const c = e.target.closest(".cite"); if (c) { ask.src = m; ask.on = +c.dataset.n; drawSources(); } });
  return el;
}
async function fix(m) {
  const t = h("textarea", { rows: 7 }); t.value = m.text.replace(/\s*\[\d+\]/g, "");
  const v = await dialog("Write a better answer", h("div", {}, h("p", { class: "soft" }, "Your version becomes a training example for fine-tuning."), t), [["Cancel", null], ["Save example", () => t.value, "main"]]);
  if (!v) return;
  const r = await api(`/messages/${m.id}/feedback`, { value: -1, correction: v });
  m.feedback = -1; drawLog(); toast(r.example ? "Saved as a training example" : "This answer cites no passage, so it cannot be used for training");
}
function drawSources() {
  const box = $("#sources"); if (!box) return;
  const m = ask.src, wrap = $(".ask");
  box.hidden = !m?.sources?.length; wrap.classList.toggle("nosrc", box.hidden);
  if (box.hidden) return;
  document.querySelectorAll(".cite.on").forEach(c => c.classList.remove("on"));
  const used = new Set(m.used || m.sources.map(s => s.n));
  box.replaceChildren(h("div", { class: "row" }, h("h2", { class: "grow" }, "Sources"), h("button", { class: "link", onclick: () => { ask.src = null; drawSources(); } }, "Close")),
    ...m.sources.map(s => h("div", { class: "src" + (s.n === ask.on ? " on" : "") + (used.has(s.n) ? "" : " unused"), id: "src" + s.n },
      h("div", {}, h("span", { class: "tag ok" }, s.n), " ", h("b", {}, s.doc)),
      h("div", { class: "soft small" }, [s.kind === "calculated" ? "Calculated from " + (s.place || "the table") : s.place, used.has(s.n) ? "" : "not cited"].filter(Boolean).join(", ")),
      h("pre", {}, s.text), s.sql && h("details", { class: "small" }, h("summary", {}, "How it was calculated"), h("code", {}, s.sql)),
      h("div", { class: "row" }, h("button", { class: "link small", onclick: e => { const c = e.target.closest(".src"); c.classList.toggle("open"); e.target.textContent = c.classList.contains("open") ? "Show less" : "Show all"; } }, "Show all"),
        h("a", { class: "small", href: `/api/documents/${s.doc_id}/file` + (s.page ? `#page=${s.page}` : ""), target: "_blank", rel: "noopener" }, "Open file")))));
  if (ask.on) $("#src" + ask.on)?.scrollIntoView({ block: "nearest" });
}
function stopAsk() { if (ask.running) api("/ask/stop", { token: ask.running }).catch(() => {}); }
async function send(q) {
  q = q.trim(); if (!q || ask.running) return;
  const token = ask.running = Math.random().toString(36).slice(2) + Date.now();
  const m = { role: "assistant", text: "", status: "Starting" };
  ask.messages.push({ role: "user", text: q }, m); ask.src = null;
  const input = $(".box textarea"); if (input) { input.value = ""; input.style.height = "auto"; }
  if ($("#send")) $("#send").textContent = "Stop";
  drawLog();
  const paint = () => { if (!m.el?.isConnected) return; const log = $("#log"), end = log.scrollHeight - log.scrollTop - log.clientHeight < 90;
    const old = m.el; old.replaceWith(drawMessage(m)); if (end) log.scrollTop = log.scrollHeight; };
  let due = false;
  const soon = () => { if (!due) { due = true; setTimeout(() => { due = false; if (m.status) paint(); }, 60); } };
  try {
    const r = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, chat: ask.chat, collections: ask.sets, token }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "The question could not be sent");
    const rd = r.body.pipeThrough(new TextDecoderStream()).getReader(); let buf = "";
    for (;;) {
      const { value, done } = await rd.read(); if (done) break;
      buf += value; const lines = buf.split("\n"); buf = lines.pop();
      for (const l of lines) {
        const ev = JSON.parse(l);
        if (ev.type === "chat") ask.chat = ev.id;
        else if (ev.type === "status") { m.status = ev.text; soon(); }
        else if (ev.type === "thinking") { m.status = "Thinking"; soon(); }
        else if (ev.type === "text") { m.text = ev.replace ? ev.text : m.text + ev.text; soon(); }
        else if (ev.type === "sources") { m.sources = ev.sources; if (ev.sources.length) { ask.src = m; drawSources(); } }
        else if (ev.type === "done") { Object.assign(m, ev, { status: null }); delete m.type; }
        else if (ev.type === "error") Object.assign(m, { failed: true, text: ev.text, status: null });
      }
    }
    if (m.status) throw new Error("The connection was lost before the answer was complete");
  } catch (e) { Object.assign(m, { failed: true, text: e.message || "The connection was lost", status: null }); }
  ask.running = null; ask.src = m.sources?.length ? m : null;
  if (page === "ask") { history.replaceState(null, "", "#ask/" + ask.chat); pageAsk(ask.chat); }
}

// ---------- Data ----------
const dataState = { set: null, sel: new Set(), filter: "" };
const LANG = { en: "English", ko: "Korean", ja: "Japanese", zh: "Chinese" };
async function pageData() {
  main.replaceChildren(h("div", { class: "page" },
    h("div", { class: "head" }, h("div", {}, h("h1", {}, "Data"), h("p", {}, "Add the files that SuperRAG may use. They are copied into the data folder on this computer and never leave it.")),
      h("button", { onclick: run(searchTest) }, "Test search")),
    h("div", { id: "dnote" }), h("div", { class: "cols" }, h("div", { class: "sets", id: "sets" }), h("div", {}, dropZone(), h("section", { class: "card", id: "docs" })))));
  await drawData(); timer = setInterval(() => drawData().catch(() => {}), 1500);
}
function dropZone() {
  const input = h("input", { type: "file", multiple: true, hidden: true, onchange: () => upload([...input.files]) });
  const z = h("div", { class: "drop" }, h("p", {}, "Drop files or folders here"),
    h("div", { class: "row", style: "justify-content:center" }, h("button", { class: "main", onclick: () => input.click() }, "Choose files"), h("button", { onclick: run(addPath) }, "Add a folder by its path")),
    h("p", { class: "soft small", style: "margin:10px 0 0" }, "PDF, Excel, CSV, Word, PowerPoint, HWP, OpenDocument, text, HTML, e-mail and pictures"), input);
  z.ondragover = e => { e.preventDefault(); z.classList.add("over"); };
  z.ondragleave = e => { if (!z.contains(e.relatedTarget)) z.classList.remove("over"); };
  z.ondrop = async e => {
    e.preventDefault(); z.classList.remove("over");
    const files = [], walk = async en => {
      if (en.isFile) files.push(await new Promise((a, b) => en.file(a, b)));
      else { const rd = en.createReader(); for (;;) { const part = await new Promise((a, b) => rd.readEntries(a, b)); if (!part.length) break; for (const x of part) await walk(x); } }
    };
    try { for (const en of [...e.dataTransfer.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean)) await walk(en); } catch { toast("Some files could not be read"); }
    upload(files.filter(f => !/^(~\$|\.)/.test(f.name)));
  };
  return z;
}
function report(results) {
  const ok = results.filter(r => r.ok), dup = results.filter(r => r.duplicate), bad = results.filter(r => !r.ok && !r.duplicate), bits = [];
  if (ok.length) bits.push(`${plural(ok.length, "file")} added`);
  if (dup.length) bits.push(`${n(dup.length)} already there`);
  if (bad.length) bits.push(`${n(bad.length)} skipped: ${bad.slice(0, 3).map(b => `${b.name} (${b.error})`).join("; ")}`);
  toast(bits.join(". "));
}
async function upload(files) {
  if (!files.length) return;
  const all = [];
  try {
    for (let i = 0; i < files.length; i += 8) {
      const f = new FormData(); files.slice(i, i + 8).forEach(x => f.append("files", x)); f.append("collection", dataState.set || 0);
      if (files.length > 8) toast(`Copying ${i + 1} of ${files.length}`);
      all.push(...(await api("/documents", f)).results); await drawData();
    }
  } catch (e) { toast(e.message); }
  if (all.length) report(all);
}
async function addPath() {
  const p = await prompt2("Add a folder", "Full path of a folder or file on this computer"); if (!p) return;
  toast("Copying files"); report((await api("/documents/path", { path: p, collection: dataState.set || 0 })).results); await drawData();
}
async function searchTest() {
  const q = await prompt2("Test search", "Question"); if (!q) return;
  toast("Searching"); const r = await api("/search", { question: q, collections: dataState.set ? [dataState.set] : null });
  dialog("Passages found", h("div", {}, r.length ? r.map(x => h("div", { class: "passage" }, h("b", {}, x.doc), h("span", { class: "soft" }, ` ${x.place}, relevance ${x.score.toFixed(2)}`), h("div", {}, x.text))) : "Nothing was found."), [["Close", null]]);
}
async function drawData() {
  const sets = await api("/collections");
  if (!sets.some(s => s.id === dataState.set)) dataState.set = null;
  const docs = await api("/documents" + (dataState.set ? "?collection=" + dataState.set : "")); await refreshStatus();
  if (page !== "data" || !$("#docs")) return;
  const total = sets.reduce((a, s) => a + s.docs, 0), cur = sets.find(s => s.id === dataState.set);
  const choose = id => () => { dataState.set = id; dataState.sel.clear(); drawData(); };
  $("#sets").replaceChildren(h("h2", {}, "Datasets"), h("button", { "aria-pressed": String(!dataState.set), onclick: choose(null) }, "All", h("span", { class: "soft num" }, n(total))),
    ...sets.map(s => h("button", { "aria-pressed": String(s.id === dataState.set), onclick: choose(s.id) }, s.name, h("span", { class: "soft num" }, n(s.docs)))),
    h("button", { class: "link", onclick: run(async () => { const v = await prompt2("New dataset", "Name"); if (v) { dataState.set = (await api("/collections", { name: v })).id; drawData(); } }) }, "New dataset"));
  const ix = status?.indexing, note = [];
  if (ix?.blocked) note.push(h("div", { class: "note bad" }, "Indexing is waiting. " + ix.blocked));
  if (ix?.reembed?.[1]) note.push(h("div", { class: "note" }, `The search model changed. Updating ${n(ix.reembed[0])} of ${n(ix.reembed[1])} passages. Files that are not updated yet can only be found by keyword.`));
  $("#dnote").replaceChildren(...note);
  const f = dataState.filter.toLowerCase(), list = docs.filter(d => d.name.toLowerCase().includes(f)), sel = dataState.sel;
  for (const i of [...sel]) if (!docs.some(d => d.id === i)) sel.delete(i);
  if ($("#docs input[type=search]") === document.activeElement && document.activeElement.type === "search" || $("#docs select") === document.activeElement) { if (!drawData.force) { drawRows(list, sel, sets); return; } }
  const search = h("input", { type: "search", placeholder: "Find a file", "aria-label": "Find a file", oninput: () => { dataState.filter = search.value; const v = search.value.toLowerCase(); drawRows(docs.filter(d => d.name.toLowerCase().includes(v)), sel, sets); } });
  search.value = dataState.filter;
  $("#docs").replaceChildren(h("div", { class: "row", style: "margin-bottom:12px" }, h("h2", { class: "grow", style: "margin:0" }, cur ? cur.name : "All files"),
    cur && h("button", { class: "link", onclick: run(async () => { const v = await prompt2("Rename dataset", "Name", cur.name); if (v) { await api("/collections/" + cur.id, { name: v }, "PATCH"); drawData(); } }) }, "Rename"),
    cur && sets.length > 1 && h("button", { class: "link", onclick: run(async () => { if (await confirmBox("Delete dataset", `Delete ${cur.name} and its ${plural(cur.docs, "file")} from SuperRAG? Your original files stay where they are.`, "Delete")) { await api("/collections/" + cur.id, undefined, "DELETE"); dataState.set = null; drawData(); } }) }, "Delete"), search),
    h("div", { id: "bulk" }), h("div", { class: "scroll", id: "rows" }));
  drawRows(list, sel, sets);
}
function drawRows(list, sel, sets) {
  const box = $("#rows"), y = box.scrollTop;
  const redraw = () => drawRows(list, sel, sets), ids = [...sel];
  $("#bulk").replaceChildren(...(sel.size ? [h("div", { class: "row note" }, h("span", { class: "grow" }, `${plural(sel.size, "file")} selected`),
    h("select", { "aria-label": "Move to dataset", onchange: async e => { const c = +e.target.value; e.target.blur(); await Promise.all(ids.map(i => api("/documents/" + i, { collection: c }, "PATCH"))); sel.clear(); drawData(); } }, h("option", { value: "" }, "Move to"), sets.map(s => h("option", { value: String(s.id) }, s.name))),
    h("button", { onclick: run(async () => { await api("/documents/reindex", { ids }); sel.clear(); drawData(); }) }, "Read again"),
    h("button", { class: "danger", onclick: run(async () => { if (await confirmBox("Delete files", `Delete ${plural(ids.length, "file")} from SuperRAG? Your original files stay where they are.`, "Delete")) { await api("/documents/delete", { ids }); sel.clear(); drawData(); } }) }, "Delete"))] : []));
  if (!list.length) { box.replaceChildren(h("p", { class: "soft" }, dataState.filter ? "No file has this name." : "No files yet. Drop some above to begin.")); return; }
  const state = d => d.status === "ready" ? h("span", { class: "tag ok" }, "Ready") : d.status === "error" ? h("div", {}, h("span", { class: "tag bad" }, "Not read"), h("div", { class: "small soft" }, d.error))
    : h("div", {}, { queued: "Waiting", reading: "Reading", indexing: "Indexing" }[d.status], h("div", { class: "bar" }, h("i", { style: `width:${pct(d.progress)}` })));
  box.replaceChildren(h("table", {}, h("thead", {}, h("tr", {},
    h("th", {}, h("input", { type: "checkbox", "aria-label": "Select all", checked: list.every(d => sel.has(d.id)), onchange: e => { list.forEach(d => e.target.checked ? sel.add(d.id) : sel.delete(d.id)); redraw(); } })),
    h("th", {}, "File"), h("th", { class: "right" }, "Size"), h("th", { class: "right" }, "Passages"), h("th", {}, "Status"), h("th", {}, "Use"))),
    h("tbody", {}, list.slice(0, 500).map(d => h("tr", {},
      h("td", {}, h("input", { type: "checkbox", "aria-label": "Select " + d.name, checked: sel.has(d.id), onchange: e => { e.target.checked ? sel.add(d.id) : sel.delete(d.id); redraw(); } })),
      h("td", { class: "name" }, h("button", { class: "link", style: "white-space:normal;text-align:left;padding:0", onclick: run(() => showDoc(d)) }, d.name),
        h("div", { class: "small soft" }, [d.pages ? plural(d.pages, "page") : "", d.lang.split(",").filter(Boolean).map(l => LANG[l] || l).join(", ")].filter(Boolean).join(", ")), d.warnings && h("div", { class: "small", style: "color:var(--warn)" }, d.warnings)),
      h("td", { class: "right num" }, size(d.size)), h("td", { class: "right num" }, d.chunks ? n(d.chunks) : ""), h("td", {}, state(d)),
      h("td", {}, h("input", { type: "checkbox", "aria-label": "Use " + d.name + " in answers", checked: !!d.enabled, onchange: run(e => api("/documents/" + d.id, { enabled: e.target.checked }, "PATCH")) })))))),
    list.length > 500 ? h("p", { class: "soft" }, `The first 500 of ${n(list.length)} files are shown. Use the search box to find others.`) : "");
  box.scrollTop = y;
}
async function showDoc(d) {
  const box = h("div", {}), load = async (off = 0) => {
    const r = await api(`/documents/${d.id}/chunks?offset=${off}`);
    if (!r.total) box.append(h("p", { class: "soft" }, d.error || "This file has no passages yet."));
    box.append(...r.items.map(c => h("div", { class: "passage" }, h("div", { class: "soft small" }, [c.place, c.kind === "table" ? "table" : "", c.ocr ? "read with OCR" : ""].filter(Boolean).join(", ")), c.text)));
    if (off + 50 < r.total) { const b = h("button", { onclick: () => { b.remove(); load(off + 50); } }, "Show more"); box.append(b); }
  };
  await load(); await dialog(d.name, h("div", {}, h("p", {}, h("a", { href: `/api/documents/${d.id}/file`, target: "_blank", rel: "noopener" }, "Open the original file")), h("p", { class: "soft" }, "This is the text that SuperRAG read from the file."), box), [["Close", null]]);
}

// ---------- Fine-tune ----------
const tune = { off: 0, q: "" };
async function pageTune() {
  main.replaceChildren(h("div", { class: "page" }, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Fine-tune"), h("p", {}, "Teach the models the words and questions of your work. Each run is tested on examples that it did not train on, and you decide whether to use the result."))),
    h("div", { id: "tnote" }), h("div", { id: "job" }), h("div", { class: "steps" }, h("section", { class: "card", id: "t1" }), h("section", { class: "card", id: "t2" })), h("section", { class: "card", id: "t3" })));
  await drawTune(true); timer = setInterval(() => drawTune(false).catch(() => {}), 1500);
}
async function drawTune(full) {
  const t = await api("/finetune"); if (page !== "tune" || !$("#t1")) return;
  const job = t.jobs.find(j => j.status === "running"), was = drawTune.job; drawTune.job = job?.id;
  if (was && !job) full = true;
  const r = t.ready, notes = [];
  if (!r.packages) notes.push(h("div", { class: "note warn" }, "Training packages are not installed: " + r.missing.join(", ") + ". Run install-finetune in the scripts folder. Making and editing examples works without them."));
  else if (!r.gpu) notes.push(h("div", { class: "note warn" }, "No NVIDIA graphics card was found. Training works on the processor, but it is very slow."));
  if (r.packages && !r.bases.length) notes.push(h("div", { class: "note warn" }, "There is no trainable model in models/finetune yet. See docs/MODELS.md."));
  $("#tnote").replaceChildren(...notes); drawJob(job);
  if (job && !full) $("#paircount").textContent = pairText(t.pairs);
  if (!full) return;
  const sets = await api("/collections"), count = h("input", { type: "number", min: 10, max: 5000, value: "200", style: "width:100px" }), from = h("select", {}, h("option", { value: "" }, "All datasets"), sets.map(s => h("option", { value: String(s.id) }, s.name)));
  const file = h("input", { type: "file", accept: ".jsonl,.json,.csv", hidden: true, onchange: run(async () => { const f = new FormData(); f.append("file", file.files[0]); const x = await api("/pairs/import", f); toast(`${plural(x.added, "example")} added` + (x.skipped ? `, ${x.skipped} without a question or answer skipped` : "")); file.value = ""; drawTune(true); }) });
  $("#t1").replaceChildren(h("h2", {}, "Collect examples"), h("p", { class: "soft" }, "An example is a question, the right answer and the passage that contains it. The answer model can write them from your documents. Answers that you mark as correct on the Ask page are added too. 200 or more give useful results."),
    h("div", { class: "row", style: "margin-bottom:14px" }, "Write", count, "examples from", from, h("button", { class: "main", disabled: !!job, onclick: run(async () => { await api("/finetune/start", { kind: "generate", params: { count: +count.value || 200, collections: from.value ? [+from.value] : null } }); drawTune(true); }) }, "Write examples")),
    h("div", { class: "row", style: "margin-bottom:10px" }, h("b", { id: "paircount", class: "grow" }, pairText(t.pairs)), h("button", { onclick: run(() => editPair()) }, "Add"), h("button", { onclick: () => file.click() }, "Import"), file,
      h("a", { class: "btn", href: "/api/pairs/export?fmt=jsonl" }, "Export"), t.pairs.total ? h("button", { class: "danger", onclick: run(async () => { if (await confirmBox("Delete all examples", `Delete all ${n(t.pairs.total)} examples? This cannot be undone.`, "Delete all")) { await api("/pairs/delete", { everything: true }); drawTune(true); } }) }, "Delete all") : null),
    h("div", { id: "pairs" }));
  await drawPairs();
  const name = h("input", { placeholder: "Optional" }), ep = h("input", { type: "number", min: 1, max: 50, value: "2", style: "width:80px" });
  const s = (await api("/settings")).settings; ep.value = s.find(x => x.key === "train.epochs").value;
  const go = kind => run(async () => { await api("/finetune/start", { kind, params: { name: name.value, epochs: +ep.value || 2 } }); drawTune(true); main.scrollTo(0, 0); });
  const has = role => r.bases.some(b => b.role === role && b.ok), off = role => !!job || !r.packages || !r.converter || !has(role);
  $("#t2").replaceChildren(h("h2", {}, "Train"), h("div", { class: "row", style: "margin-bottom:14px" }, "Name", name, "Passes over the data", ep), h("div", { class: "two" },
    h("div", {}, h("h2", {}, "Search model"), h("p", {}, "Finds the right passage more often. Start here: it trains quickly, and better search improves every answer."), h("button", { class: "main", disabled: off("search"), onclick: go("search") }, "Train the search model"), !has("search") && h("p", { class: "soft small" }, "Needs a Qwen3-Embedding folder in models/finetune.")),
    h("div", {}, h("h2", {}, "Answer model"), h("p", {}, "Learns the style and terms of your answers. It needs more memory and time. Facts still come from your documents."), h("button", { disabled: off("answer"), onclick: go("answer") }, "Train the answer model"), !has("answer") && h("p", { class: "soft small" }, "Needs an answer model folder in models/finetune."))),
    h("p", { class: "soft small", style: "margin:14px 0 0" }, "While a model trains, questions and indexing wait. Batch size and other values are set for this computer and can be changed under Settings."));
  drawHistory(t);
}
const pairText = p => p.total ? `${plural(p.approved, "approved example")}${p.total > p.approved ? ` of ${n(p.total)}` : ""}` : "No examples yet";
function drawJob(j) {
  const box = $("#job"); if (!j) { box.replaceChildren(); return; }
  const left = j.left > 90 ? `about ${Math.round(j.left / 60)} min left` : j.left ? `about ${j.left} s left` : "";
  box.replaceChildren(h("section", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow", style: "margin:0" }, j.stage), h("button", { class: "danger", onclick: run(async () => { await api("/finetune/stop", {}); toast("Stopping"); }) }, "Stop")),
    h("div", { class: "bar" }, h("i", { style: `width:${pct(j.progress)}` })), h("p", { class: "soft small", style: "margin:8px 0" }, [pct(j.progress), j.steps ? `step ${j.step} of ${j.steps}` : "", left, j.gpu_mb ? `${gb(j.gpu_mb)} graphics memory` : "", j.device, j.note].filter(Boolean).join(", ")), j.loss.length > 1 && lossChart(j.loss)));
}
function lossChart(loss) {
  const c = h("canvas", { role: "img", "aria-label": `Training error, from ${loss[0][1]} to ${loss.at(-1)[1]}` });
  requestAnimationFrame(() => {
    const d = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight, g = c.getContext("2d"), css = getComputedStyle(document.documentElement);
    c.width = W * d; c.height = H * d; g.scale(d, d);
    const top = Math.max(...loss.map(x => x[1])) * 1.05 || 1, end = loss.at(-1)[0], X = s => 44 + (W - 54) * (s - loss[0][0]) / Math.max(1, end - loss[0][0]), Y = v => 8 + (H - 32) * (1 - v / top);
    g.font = "12px " + css.fontFamily; g.fillStyle = css.getPropertyValue("--soft"); g.strokeStyle = css.getPropertyValue("--line");
    for (const v of [0, top / 2, top]) { g.beginPath(); g.moveTo(44, Y(v)); g.lineTo(W - 10, Y(v)); g.stroke(); g.fillText(v.toFixed(2), 6, Y(v) + 4); }
    g.fillText("Training error by step (lower is better)", 44, H - 6);
    g.beginPath(); loss.forEach((p, i) => g[i ? "lineTo" : "moveTo"](X(p[0]), Y(p[1]))); g.strokeStyle = css.getPropertyValue("--accent"); g.lineWidth = 2; g.stroke();
  });
  return c;
}
async function drawPairs() {
  const r = await api(`/pairs?offset=${tune.off}&limit=10&q=${encodeURIComponent(tune.q)}`), box = $("#pairs"); if (!box) return;
  if (!r.total && !tune.q) { box.replaceChildren(); return; }
  if (!r.items.length && tune.off) { tune.off = Math.max(0, tune.off - 10); return drawPairs(); }
  let s = $("input[type=search]", box);
  if (!s) { s = h("input", { type: "search", placeholder: "Find an example", "aria-label": "Find an example", oninput: () => { tune.q = s.value; tune.off = 0; drawPairs(); } }); s.value = tune.q; box.replaceChildren(s, h("div", { id: "plist" })); }
  $("#plist").replaceChildren(h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Use"), h("th", {}, "Question and answer"), h("th", {}, "From"), h("th", {}))),
    h("tbody", {}, r.items.map(p => h("tr", {}, h("td", {}, h("input", { type: "checkbox", "aria-label": "Use this example", checked: !!p.approved, onchange: run(e => api("/pairs", { id: p.id, approved: e.target.checked })) })),
      h("td", { class: "name" }, h("b", {}, p.question), h("div", {}, p.answer), !p.passage && h("div", { class: "small", style: "color:var(--warn)" }, "No passage: this example cannot be used for training yet")), h("td", { class: "soft small" }, p.origin),
      h("td", {}, h("div", { class: "row", style: "flex-wrap:nowrap" }, h("button", { class: "link", onclick: run(() => editPair(p)) }, "Edit"), h("button", { class: "link", onclick: run(async () => { await api("/pairs/delete", { ids: [p.id] }); drawTune(true); }) }, "Delete")))))))),
    r.total > 10 ? h("div", { class: "row", style: "margin-top:10px" }, h("button", { disabled: !tune.off, onclick: () => { tune.off -= 10; drawPairs(); } }, "Previous"), h("span", { class: "soft num" }, `${tune.off + 1} to ${Math.min(tune.off + 10, r.total)} of ${n(r.total)}`), h("button", { disabled: tune.off + 10 >= r.total, onclick: () => { tune.off += 10; drawPairs(); } }, "Next")) : "");
}
async function editPair(p = {}) {
  const q = h("textarea", { rows: 2 }), a = h("textarea", { rows: 4 }), c = h("textarea", { rows: 6 }); q.value = p.question || ""; a.value = p.answer || ""; c.value = p.passage || "";
  const v = await dialog(p.id ? "Edit example" : "Add example", h("div", {}, h("label", { class: "field" }, h("span", {}, "Question"), q), h("label", { class: "field" }, h("span", {}, "Answer"), a), h("label", { class: "field" }, h("span", {}, "Passage that contains the answer"), c)),
    [["Cancel", null], ["Save", () => ({ id: p.id, question: q.value, answer: a.value, passage: c.value }), "main"]]);
  if (v) { if (!v.id) delete v.id; await api("/pairs", v); drawTune(true); }
}
function drawHistory(t) {
  const list = t.jobs.filter(j => j.status !== "running" && j.kind !== "generate"), tuned = t.active.adapter !== "none" || list.some(j => j.result?.file === t.active.embedding);
  $("#t3").hidden = !list.length;
  $("#t3").replaceChildren(h("div", { class: "row" }, h("h2", { class: "grow" }, "Results"), tuned && h("button", { onclick: run(async () => { await api("/finetune/reset", {}); toast("The original models are in use again"); drawTune(true); }) }, "Go back to the original models")),
    ...list.map(j => {
      const r = j.result, active = r && (r.file === t.active.embedding || r.file === t.active.adapter), rows = r ? (r.kind === "embedding" ? [["Right passage first", "top1"], ["Right passage in the first 5", "top5"]] : [["Match with approved answers", "match"], ["Right source cited", "cited"]]) : [];
      return h("div", { class: "passage", style: "white-space:normal" }, h("div", { class: "row" }, h("b", { class: "grow" }, j.kind === "search" ? "Search model" : "Answer model", j.params.name ? `: ${j.params.name}` : ""), h("span", { class: "soft small" }, new Date(j.created * 1000).toLocaleString()),
        active ? h("span", { class: "tag ok" }, "In use") : r && h("button", { class: r.better ? "main" : "", onclick: run(async () => { await api(`/finetune/${j.id}/use`, {}); toast(r.kind === "embedding" ? "In use. Your documents are being updated for the new search model." : "In use from the next question"); drawTune(true); }) }, "Use this model"),
        !active && h("button", { class: "link", onclick: run(async () => { await api("/finetune/" + j.id, undefined, "DELETE"); drawTune(true); }) }, "Remove")),
        r ? [h("div", { class: "cmp" }, rows.map(([l, k]) => h("div", {}, h("span", { class: "soft small" }, l), h("b", { class: "num" }, `${pct(r.before[k])} → ${pct(r.after[k])}`)))), h("p", { class: "small soft" }, `Tested on ${plural(r.tested, "example")} that were not used for training. ` + (r.better ? "The tuned model is better on this test." : "The tuned model is not better on this test, so the original is the safer choice."))]
          : h("p", { class: j.status === "error" ? "note bad" : "soft" }, j.error || "Stopped"));
    }));
}

// ---------- Models ----------
async function pageModels() {
  main.replaceChildren(h("div", { class: "page" }, h("p", { class: "soft" }, "Checking this computer")));
  const [x, m, s] = await Promise.all([api("/hardware"), api("/models"), api("/settings")]); if (page !== "models") return;
  const hw = x.hardware, p = x.plan, g = hw.gpu, KIND = { llm: "Answer model", embedding: "Search model", reranker: "Reranker" }, val = k => s.settings.find(i => i.key === k);
  const out = h("p", { class: "soft small" }), set = (k, v) => run(async () => { await api("/settings", { [k]: v }); toast("Saved. The model loads with the next question."); pageModels(); })();
  const missing = x.upgrades.filter(u => !u.installed);
  main.replaceChildren(h("div", { class: "page" }, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Models"), h("p", {}, "To use another model, copy its .gguf file into the matching folder. It appears here at once.")),
    h("div", { class: "row" }, h("button", { onclick: pageModels }, "Check again"), h("button", { onclick: run(async () => { const r = await api("/open-folder", { kind: "models" }); toast(r.path); }) }, "Open models folder"))),
    p.notes.map(t => h("div", { class: "note warn" }, t)),
    h("div", { class: "two", style: "margin-bottom:18px" }, h("section", { class: "card" }, h("h2", {}, "This computer"), h("dl", { class: "kv" }, [["Graphics card", g ? `${g.name}, ${gb(g.vram_mb)}` : "No NVIDIA card found"], ["Driver", g?.driver], ["Processor", `${hw.cpu}, ${hw.cores} cores`], ["Memory", gb(hw.ram_mb)], ["Runs on", { cuda: "NVIDIA GPU", vulkan: "GPU (Vulkan)", cpu: "Processor" }[p.backend]], ["Memory for models", `about ${gb(p.estimate_mb)}` + (g ? ` of ${gb(g.vram_mb)}` : "")]].filter(r => r[1]).flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)]))),
      h("section", { class: "card" }, h("h2", {}, "Automatic settings"), h("dl", { class: "kv" }, ["llm.context", "search.rerank_k", "search.final_k", "index.embed_batch", "train.search_batch"].flatMap(k => [h("dt", {}, val(k).label), h("dd", { class: "num" }, n(val(k).value), val(k).changed ? h("span", { class: "soft" }, ` (yours, automatic is ${n(val(k).auto)})`) : "")])),
        h("p", { style: "margin-top:12px" }, h("button", { onclick: run(async () => { out.textContent = "Measuring. The first run also loads the model."; const r = await api("/models/test", {}); out.textContent = `Writes ${r.write} and reads ${n(r.read)} tokens per second.`; }) }, "Measure speed")), out)),
    ["llm", "embedding", "reranker"].map(k => h("section", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow" }, KIND[k]), val("models." + k).value !== "auto" ? h("button", { class: "link", onclick: () => set("models." + k, null) }, "Choose automatically") : h("span", { class: "soft small" }, "Chosen automatically")),
      m[k].length ? h("table", {}, h("tbody", {}, m[k].map(f => h("tr", {}, h("td", { class: "name" }, h("b", {}, f.file), h("div", { class: "small soft" }, f.ok ? [f.name, f.context ? `up to ${n(f.context)} tokens` : "", f.tuned ? "tuned on your data" : ""].filter(Boolean).join(", ") : f.error)), h("td", { class: "right num" }, gb(f.size_mb)),
        h("td", { class: "right" }, m.active[k] === f.file ? h("span", { class: "tag ok" }, "In use") : h("button", { disabled: !f.ok, onclick: () => set("models." + k, f.file) }, "Use")))))) : h("p", { class: "soft" }, `No model in models/${k}.`))),
    h("section", { class: "card" }, h("h2", {}, missing.length ? "Suggested for this computer" : "You have the suggested models for this computer"),
      missing.length ? h("table", {}, h("tbody", {}, missing.map(u => h("tr", {}, h("td", {}, KIND[u.kind]), h("td", { class: "name" }, h("b", {}, u.file), h("div", { class: "small soft" }, u.url)), h("td", { class: "right num" }, u.size_gb + " GB"))))) : "",
      h("details", {}, h("summary", {}, "Suggestions for other graphics cards"), h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Graphics memory"), h("th", {}, "Answer model"), h("th", {}, "Search model"))), h("tbody", {}, x.tiers.map(t => h("tr", {}, h("td", {}, t.vram_gb ? t.vram_gb + " GB" : "None"), h("td", { class: "name" }, t.llm.file), h("td", { class: "name" }, t.embedding.file))))))))));
}

// ---------- Settings ----------
async function pageSettings() {
  const { settings, file } = await api("/settings"), m = await api("/models"), changes = {}; if (page !== "settings") return;
  const bar = h("div", { class: "savebar", hidden: true }, h("span", { class: "grow" }, "You have unsaved changes"), h("button", { onclick: pageSettings }, "Discard"), h("button", { class: "main", onclick: run(async () => { await api("/settings", changes); toast("Settings saved"); pageSettings(); }) }, "Save"));
  const mark = (k, v) => { changes[k] = v; bar.hidden = false; }, control = s => {
    if (s.type === "bool") return h("input", { type: "checkbox", id: s.key, checked: s.value, onchange: e => mark(s.key, e.target.checked) });
    if (s.type === "choice" || s.type.startsWith("model:")) {
      const kind = s.type.slice(6), opts = s.type === "choice" ? s.extra : [kind === "adapters" ? "none" : "auto", ...m[kind].filter(f => kind !== "finetune" || f.role === "answer").map(f => f.file)];
      return h("select", { id: s.key, onchange: e => mark(s.key, e.target.value) }, opts.map(o => h("option", { value: o, selected: o === s.value }, o)));
    }
    const i = h("input", { id: s.key, type: s.type === "str" ? "text" : "number", step: s.type === "float" ? "any" : "1", min: s.extra?.[0], max: s.extra?.[1], oninput: e => mark(s.key, e.target.value) }); i.value = s.value; return i;
  };
  const theme = h("select", { id: "theme", onchange: () => { localStorage.theme = theme.value; applyTheme(); } }, [["", "Same as the system"], ["light", "Light"], ["dark", "Dark"]].map(([v, l]) => h("option", { value: v, selected: (localStorage.theme || "") === v }, l)));
  main.replaceChildren(h("div", { class: "page" }, h("div", { class: "head" }, h("div", {}, h("h1", {}, "Settings"), h("p", {}, "Values that you do not change follow the hardware. On a faster computer they rise by themselves."))),
    [...new Set(settings.map(s => s.group))].map(g => h("section", { class: "card" }, h("h2", {}, g), settings.filter(s => s.group === g).map(s => h("div", { class: "set" }, h("label", { for: s.key }, h("b", {}, s.label), s.help && h("div", { class: "soft small" }, s.help)), h("div", {}, control(s)),
      s.changed ? h("button", { class: "link", title: `Automatic value: ${s.auto}`, onclick: run(async () => { await api("/settings", { [s.key]: null }); pageSettings(); }) }, "Reset") : h("span", { class: "soft small" }, "Automatic"))))),
    h("section", { class: "card" }, h("h2", {}, "Appearance"), h("div", { class: "set" }, h("label", { for: "theme" }, h("b", {}, "Colours")), theme)), h("p", { class: "soft small" }, `Your changes are saved in ${file}`), bar));
}
function applyTheme() { localStorage.theme ? document.documentElement.dataset.theme = localStorage.theme : delete document.documentElement.dataset.theme; }

// ---------- navigation ----------
const pages = { ask: pageAsk, data: pageData, tune: pageTune, models: pageModels, settings: pageSettings };
async function route() {
  clearInterval(timer); const [p, id] = location.hash.slice(1).split("/"); page = pages[p] ? p : "ask";
  document.querySelectorAll("nav a").forEach(a => a.getAttribute("href") === "#" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  if (!status) await refreshStatus();
  try { await pages[page](id); } catch (e) { main.replaceChildren(h("div", { class: "page" }, h("div", { class: "note bad" }, e.message), h("button", { onclick: route }, "Try again"))); }
}
applyTheme(); addEventListener("hashchange", () => { if (page === "ask" && ask.running && location.hash.startsWith("#ask")) return; route(); });
route(); setInterval(() => { if (!document.hidden && page !== "data") refreshStatus(); }, 4000);
