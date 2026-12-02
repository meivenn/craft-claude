"use strict";
// Claude panel for the craft apps: talks to chatserver.py on 127.0.0.1 with a per-run token.
// One thread per app; the header follows the craft window the panel is docked to.

const token = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
const scroller = $("scroll"), input = $("input"), sendBtn = $("send");
const opts = { selection: true, document: false };
let busy = false, docKind = null, stateTimer = null, mode = "ask", modeKnown = false;
let currentApp = null, appName = "", noun = "document";
const threads = new Map();  // app -> {el, empty}

const MODES = {
  ask: { label: "Ask before edits", desc: "Claude asks you before it changes anything.",
         icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3 5 6v5c0 4.5 3 8.4 7 10 4-1.6 7-5.5 7-10V6Z"/><path d="m9 12 2 2 4-4"/></svg>' },
  auto: { label: "Edit automatically", desc: "Claude makes changes without asking.",
          icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 4 14h7l-1 8 9-12h-7Z"/></svg>' },
  chat: { label: "Chat only", desc: "Claude answers here but can't change anything.",
          icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z"/></svg>' },
};
const MODE_ORDER = ["ask", "auto", "chat"];

const SUGGESTIONS = {
  presentation: [
    ["Add a slide about…", "Add a new slide after the current one. Ask me what it should be about.", false],
    ["Tighten this slide's wording", "Rewrite the text on the current slide to be shorter and punchier.", false],
    ["Write speaker notes", "Write short speaker notes for the current slide.", false],
    ["Summarize the deck", "Summarize this presentation in a few bullet points.", true],
  ],
  text: [
    ["Improve the writing", "Improve the writing of this document. Show me what you'd change first.", true],
    ["Fix spelling and grammar", "Fix the spelling and grammar in this document.", true],
    ["Summarize this document", "Summarize this document in a few bullet points.", true],
    ["Add a heading and intro", "Add a heading and a short introduction at the top of the document.", false],
  ],
  spreadsheet: [
    ["Explain the selected cells", "Explain what the selected cells show.", false],
    ["Help me write a formula", "Help me write a formula for the selected cells. Ask me what I need if it's unclear.", false],
    ["Summarize this sheet", "Summarize what this sheet contains and any notable patterns.", true],
    ["Make a chart", "Make a chart of the data on this sheet that shows the main trend.", false],
  ],
  image: [
    ["Describe this image", "Look at the image and describe it.", false],
    ["What are the layers?", "List the layers of this image and what each one does.", true],
    ["Auto-tone the photo", "Improve the brightness, contrast and colour of this image.", false],
    ["Resize for the web", "Resize this image to 1600 px wide for the web. Ask before saving.", false],
  ],
  photos: [
    ["What's in my library?", "Give me an overview of my photo library.", true],
    ["Improve the active photo", "Improve the exposure and colour of the active photo.", false],
    ["Find my best photos", "Find my picked or highest-rated photos.", false],
    ["Export the selection", "Export the selected photos as JPEGs. Ask me where first.", false],
  ],
  pdf: [
    ["Summarize a PDF", "Summarize a PDF for me. Ask me which file.", false],
    ["Find text in a PDF", "Find something in a PDF. Ask me which file and what to look for.", false],
    ["Fill in a form", "Help me fill in a PDF form. Ask me which file.", false],
    ["Combine PDFs", "Combine several PDFs into one. Ask me which files and in what order.", false],
  ],
};
const WHAT = { presentation: "this presentation", text: "this document", spreadsheet: "this spreadsheet",
               image: "this image", photos: "your photos", pdf: "your PDFs" };

// ---------- server calls

async function api(path, body) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Token": token, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

// ---------- look & document state

let lookKey = "", thinkingAnim = "pulse", lookGreeting = "";
function thinkingClass() { return thinkingAnim === "none" ? "thinking" : `thinking anim-${thinkingAnim}`; }
function applyLook(look) {
  const key = JSON.stringify(look);
  if (key === lookKey) return;          // applied again when settings change it
  lookKey = key;
  const prefersDark = matchMedia("(prefers-color-scheme: dark)").matches;
  const dark = look.theme === "dark" || (look.theme !== "light" && prefersDark);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.documentElement.removeAttribute("style");
  const colors = Object.assign({}, look.colors || {}, dark ? look.colors_dark || {} : {});
  for (const [k, v] of Object.entries(colors)) document.documentElement.style.setProperty(`--${k}`, v);
  if (look.font) document.documentElement.style.setProperty("--font", look.font);
  if (look.response_font) document.documentElement.style.setProperty("--response-font", look.response_font);
  $("name").textContent = look.name || "Claude";
  document.title = look.name || "Claude";
  lookGreeting = look.greeting || "";
  document.querySelectorAll(".greeting").forEach((h) => { if (lookGreeting) h.textContent = lookGreeting; });
  if (["spin", "pulse", "none"].includes(look.thinking_animation)) thinkingAnim = look.thinking_animation;
}

async function refreshState(fast) {
  try {
    const s = await api(fast ? "/api/state?fast=1" : "/api/state");
    applyLook(s.look);
    if (!modeKnown && s.mode) { modeKnown = true; showMode(s.mode); }
    const d = s.doc;
    const parts = [d.app_name, d.title ? d.title + (d.dirty ? " •" : "") : "", d.line].filter(Boolean);
    $("doc").textContent = parts.join(" · ");
    $("doc").title = parts.join(" · ");
    document.body.dataset.live = d.live ? "yes" : "no";
    if (d.app && d.app !== currentApp) switchApp(d.app, d.app_name, d.kind, d.noun);
  } catch (e) {
    $("doc").textContent = "The panel's server isn't running";
  }
}

function threadFor(app) {
  if (!threads.has(app)) {
    const el = $("thread-tpl").content.firstElementChild.cloneNode(true);
    el.dataset.app = app;
    el.hidden = true;
    scroller.appendChild(el);
    threads.set(app, { el, empty: el.querySelector(".empty"), saved: "" });
  }
  return threads.get(app);
}
function currentThread() {
  return threadFor(currentApp || "none");
}
function switchApp(app, name, kind, n) {
  if (currentApp) {
    const old = threadFor(currentApp);
    old.saved = input.value; old.scroll = scroller.scrollTop;
  }
  for (const t of threads.values()) t.el.hidden = true;
  currentApp = app; appName = name || ""; docKind = kind; noun = n || "document";
  const t = threadFor(app);
  t.el.hidden = false;
  input.value = t.saved || "";
  if (input.value) requestAnimationFrame(autosize); else input.style.height = "";
  updateSend();
  renderSuggestions();
  input.placeholder = t.el.querySelector(".msg") ? `Reply to ${$("name").textContent || "Claude"}…`
    : `Ask about ${WHAT[kind] || "this app"}…`;
  scroller.scrollTop = t.scroll || scroller.scrollHeight;
}

function renderSuggestions() {
  const kind = SUGGESTIONS[docKind] ? docKind : "presentation";
  const t = currentThread();
  const g = t.el.querySelector(".greeting");
  g.textContent = lookGreeting || `How can I help with ${WHAT[kind]}?`;
  const box = t.el.querySelector(".suggestions");
  box.textContent = "";
  for (const [label, prompt, whole] of SUGGESTIONS[kind]) {
    const b = document.createElement("button");
    b.className = "suggestion"; b.textContent = label;
    b.onclick = () => send(prompt, { shown: label, document: whole || opts.document });
    box.appendChild(b);
  }
}

// ---------- markdown (small, safe: escapes everything first)

function esc(s) { return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function inline(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*(.+?)\*\*|__(.+?)__/g, (_, a, b) => `<strong>${a || b}</strong>`);
  s = s.replace(/(^|[^\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s;
}
function markdown(src) {
  const lines = src.replace(/\r/g, "").split("\n");
  let html = "", i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      const buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; html += `<pre><code>${esc(buf.join("\n"))}</code></pre>`; continue;
    }
    let m;
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { const n = Math.min(m[1].length, 3); html += `<h${n}>${inline(m[2])}</h${n}>`; i++; continue; }
    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { html += "<hr>"; i++; continue; }
    if (/^>\s?/.test(line)) {
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      html += `<blockquote>${markdown(buf.join("\n"))}</blockquote>`; continue;
    }
    if (/^\s*([-*+•]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line), tag = ordered ? "ol" : "ul";
      html += `<${tag}>`;
      while (i < lines.length && /^\s*([-*+•]|\d+[.)])\s+/.test(lines[i])) {
        const indent = lines[i].match(/^\s*/)[0].length;
        const text = lines[i].replace(/^\s*([-*+•]|\d+[.)])\s+/, "");
        html += `<li${indent >= 2 ? ' style="margin-left:1.2em"' : ""}>${inline(text)}</li>`; i++;
      }
      html += `</${tag}>`; continue;
    }
    if (!line.trim()) { i++; continue; }
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(```|#{1,6}\s|>\s?|\s*([-*+•]|\d+[.)])\s+)/.test(lines[i])) buf.push(lines[i++]);
    html += `<p>${buf.map(inline).join("<br>")}</p>`;
  }
  return html;
}

// ---------- rendering messages

const ICONS = {
  copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>',
};

function scrollDown() { scroller.scrollTop = scroller.scrollHeight; }
function hideEmpty(t) { t.empty.style.display = "none"; }

function addUser(text) {
  const t = currentThread(), thread = t.el;
  hideEmpty(t);
  input.placeholder = `Reply to ${$("name").textContent || "Claude"}…`;
  const el = document.createElement("div");
  el.className = "msg user";
  el.innerHTML = '<div class="bubble"></div>';
  el.firstChild.textContent = text;
  thread.appendChild(el); scrollDown();
}

function addAssistant() {
  const t = currentThread(), thread = t.el;
  const scrollDown = () => { if (!thread.hidden) scroller.scrollTop = scroller.scrollHeight; };
  hideEmpty(t);
  thread.querySelectorAll(".msg.assistant.last").forEach((e) => e.classList.remove("last"));
  const el = document.createElement("div");
  el.className = "msg assistant last";
  el.innerHTML = '<img class="logo" src="/logo?state=thinking" alt=""><div class="body"><div class="status"><span class="label">Thinking…</span></div><div class="md"></div></div>';
  thread.appendChild(el); scrollDown();
  const body = el.querySelector(".body"), status = el.querySelector(".status"), avatar = el.querySelector(".logo");
  let md = el.querySelector(".md");
  avatar.classList.add(thinkingClass());
  const settle = () => { avatar.className = "logo"; avatar.src = "/logo"; };
  let text = "", all = "", segments = 1;
  const cards = {};
  // text after a permission card goes into a new block below it
  const newSegment = () => {
    md.classList.remove("caret");
    md = document.createElement("div"); md.className = "md"; body.appendChild(md);
    text = ""; segments++;
  };
  const showStatus = (label) => {
    status.style.display = ""; status.querySelector(".label").textContent = label;
    body.appendChild(status); scrollDown();
  };
  return {
    tool(name, label) { showStatus(label || `Working on the ${noun}…`); },
    block() { if (text) { text += "\n\n"; all += "\n\n"; } },
    delta(t) {
      status.style.display = "none"; text += t; all += t;
      md.innerHTML = markdown(text); md.classList.add("caret"); scrollDown();
    },
    permission(ev) {
      status.style.display = "none";
      const card = permissionCard(ev);
      cards[ev.id] = card;
      body.insertBefore(card, md.nextSibling);
      newSegment(); scrollDown();
      card.querySelector(".pbtn.primary").focus({ preventScroll: true });
    },
    permissionDone(ev) {
      const card = cards[ev.id];
      if (card) settleCard(card, ev.decision);
      showStatus(ev.decision === "allow" ? `Working on the ${noun}…` : "Thinking…");
    },
    done(final) {
      settle(); status.remove(); md.classList.remove("caret");
      if (segments === 1 && final) { text = all = final; md.innerHTML = markdown(text); }
      Object.values(cards).forEach((c) => settleCard(c, "deny"));
      const acts = document.createElement("div"); acts.className = "actions";
      const b = document.createElement("button"); b.className = "act"; b.innerHTML = ICONS.copy + "<span>Copy</span>";
      b.onclick = () => copy(all); acts.appendChild(b);
      body.appendChild(acts); scrollDown();
    },
    error(msg) {
      settle(); status.remove(); md.classList.remove("caret");
      Object.values(cards).forEach((c) => settleCard(c, "deny"));
      const e = document.createElement("div"); e.className = "error"; e.textContent = msg;
      body.appendChild(e); scrollDown();
    },
  };
}

// ---------- permission cards

function permissionCard(ev) {
  const card = document.createElement("div");
  card.className = "perm"; card.dataset.id = ev.id;
  card.innerHTML = '<div class="perm-head"><span class="perm-icon"></span><span class="perm-title"></span></div>' +
    '<pre class="perm-detail"></pre><div class="perm-btns">' +
    '<button type="button" class="pbtn primary" data-d="allow">Allow</button>' +
    '<button type="button" class="pbtn" data-d="always"></button>' +
    '<button type="button" class="pbtn" data-d="deny">Deny</button></div>';
  card.querySelector(".perm-icon").innerHTML = MODES.ask.icon;
  card.querySelector(".perm-title").textContent = ev.title;
  const detail = card.querySelector(".perm-detail");
  if (ev.detail) detail.textContent = ev.detail; else detail.remove();
  const visual = permissionVisual(ev);
  if (visual) card.querySelector(".perm-btns").before(visual);
  card.querySelector('[data-d="always"]').textContent = ev.always_label || "Always allow this";
  card.querySelectorAll(".pbtn").forEach((b) => b.addEventListener("click", async () => {
    card.querySelectorAll(".pbtn").forEach((x) => (x.disabled = true));
    try { await api("/api/permission/answer", { id: ev.id, decision: b.dataset.d }); }
    catch (e) { toast(e.message, true); settleCard(card, "deny"); }
  }));
  card.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); card.querySelector('[data-d="deny"]').click(); }
  });
  return card;
}

// colour swatches (a gradient strip for gradient backgrounds) and a picture preview
function permissionVisual(ev) {
  const colors = (ev.colors || []).filter((c) => CSS.supports("color", c.css));
  if (!colors.length && !ev.image) return null;
  const box = document.createElement("div"); box.className = "perm-visual";
  if (ev.gradient && colors.length >= 2) {
    const strip = document.createElement("span"); strip.className = "perm-gradient";
    strip.style.background = `linear-gradient(90deg, ${colors[0].css}, ${colors[1].css})`;
    strip.title = colors.map((c) => c.label).join(" → ");
    box.appendChild(strip);
  } else {
    for (const c of colors) {
      const sw = document.createElement("span"); sw.className = "perm-swatch";
      const dot = document.createElement("i"); dot.style.background = c.css;
      sw.append(dot, document.createTextNode(c.label));
      box.appendChild(sw);
    }
  }
  if (ev.image && ev.image.startsWith("data:image/")) {
    const img = document.createElement("img"); img.className = "perm-image"; img.src = ev.image; img.alt = "";
    box.appendChild(img);
  }
  return box;
}

function settleCard(card, decision) {
  if (card.classList.contains("settled")) return;
  card.classList.add("settled", decision === "allow" ? "allowed" : "denied");
  const btns = card.querySelector(".perm-btns");
  const note = document.createElement("div"); note.className = "perm-result";
  note.textContent = decision === "allow" ? "Allowed" : "Not allowed";
  btns.replaceWith(note);
  card.querySelector(".perm-visual")?.remove();
  if (document.activeElement === document.body) input.focus();
}

// ---------- mode menu

function showMode(m) {
  if (!MODES[m]) return;
  mode = m;
  $("mode-label").textContent = MODES[m].label;
  $("mode-icon").innerHTML = MODES[m].icon;
  $("mode-btn").dataset.mode = m;
  renderModeMenu();
}
async function setMode(m) {
  const before = mode;
  showMode(m);
  try { await api("/api/mode", { mode: m }); }
  catch (e) { showMode(before); toast(e.message, true); }
}
function renderModeMenu() {
  const menu = $("mode-menu");
  menu.textContent = "";
  for (const key of MODE_ORDER) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "mode-item" + (key === mode ? " on" : ""); b.setAttribute("role", "menuitemradio");
    b.setAttribute("aria-checked", key === mode);
    b.innerHTML = `<span class="mode-icon">${MODES[key].icon}</span><span class="mode-text"><span class="mode-name"></span><span class="mode-desc"></span></span>` +
      '<svg class="check" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5 9-10"/></svg>';
    b.querySelector(".mode-name").textContent = MODES[key].label;
    b.querySelector(".mode-desc").textContent = MODES[key].desc;
    b.onclick = () => { setMode(key); toggleMenu(false); input.focus(); };
    menu.appendChild(b);
  }
  const hint = document.createElement("div"); hint.className = "mode-hint"; hint.textContent = "Shift+Tab to switch";
  menu.appendChild(hint);
}
function toggleMenu(open) {
  const menu = $("mode-menu"), btn = $("mode-btn");
  open = open ?? menu.hidden;
  menu.hidden = !open; btn.setAttribute("aria-expanded", open);
  if (open) (menu.querySelector(".mode-item.on") || menu.querySelector(".mode-item")).focus();
}
$("mode-btn").addEventListener("click", (e) => { e.stopPropagation(); toggleMenu(); });
document.addEventListener("click", (e) => { if (!e.target.closest(".mode-wrap")) toggleMenu(false); });
$("mode-menu").addEventListener("keydown", (e) => {
  const items = [...$("mode-menu").querySelectorAll(".mode-item")], i = items.indexOf(document.activeElement);
  if (e.key === "Escape") { e.preventDefault(); toggleMenu(false); $("mode-btn").focus(); }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Tab" && e.shiftKey && !e.target.closest(".perm, .mode-menu")) {
    e.preventDefault(); setMode(MODE_ORDER[(MODE_ORDER.indexOf(mode) + 1) % MODE_ORDER.length]);
    toast(MODES[mode].label);
  }
});

// ---------- actions

function toast(msg, bad) {
  const t = $("toast"); t.textContent = msg; t.className = "toast show" + (bad ? " bad" : "");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.className = "toast"), 2200);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
  toast("Copied");
}

function setBusy(on) {
  busy = on; document.body.classList.toggle("busy", on);
  sendBtn.title = on ? "Stop" : "Send (Enter)";
  updateSend();
}
function updateSend() { sendBtn.disabled = !busy && !input.value.trim(); }

async function send(message, { shown, document: whole } = {}) {
  if (busy || !message.trim()) return;
  addUser(shown || message);
  const view = addAssistant();
  setBusy(true);
  try {
    const r = await fetch("/api/send", {
      method: "POST",
      headers: { "X-Token": token, "Content-Type": "application/json" },
      body: JSON.stringify({ message, shown: shown || message, app: currentApp, options: { selection: opts.selection, document: whole ?? opts.document, mode } }),
    });
    if (!r.ok || !r.body) {
      const d = await r.json().catch(() => ({})); throw new Error(d.error || `HTTP ${r.status}`);
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", finished = false;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let k;
      while ((k = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
        if (!chunk.startsWith("data: ")) continue;
        const ev = JSON.parse(chunk.slice(6));
        if (ev.type === "delta") view.delta(ev.text);
        else if (ev.type === "block") view.block();
        else if (ev.type === "tool") view.tool(ev.name, ev.label);
        else if (ev.type === "permission") view.permission(ev);
        else if (ev.type === "permission_done") view.permissionDone(ev);
        else if (ev.type === "done") { view.done(ev.text); finished = true; }
        else if (ev.type === "error") { view.error(ev.message); finished = true; }
      }
    }
    if (!finished) view.error("The connection to the panel's server was lost.");
  } catch (e) {
    view.error(e.message);
  } finally {
    setBusy(false); refreshState();
  }
}

// ---------- wiring

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  if (busy) { api("/api/stop", {}).catch(() => {}); return; }
  const text = input.value; input.value = ""; autosize(); updateSend(); send(text);
});
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!busy) $("composer").requestSubmit(); }
});
function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 220) + "px"; }
input.addEventListener("input", () => { autosize(); updateSend(); });
document.querySelectorAll(".pill").forEach((p) => p.addEventListener("click", () => {
  const k = p.dataset.opt; opts[k] = !opts[k]; p.classList.toggle("on", opts[k]);
}));
$("new").addEventListener("click", async () => {
  if (busy || !currentApp) return;
  await api("/api/new", { app: currentApp }).catch(() => {});
  const t = currentThread();
  t.el.querySelectorAll(".msg").forEach((m) => m.remove());
  t.empty.style.display = ""; input.placeholder = `Ask about ${WHAT[docKind] || "this app"}…`; input.focus();
});

// ---------- pages: history and settings

function openSheet(id) {
  document.querySelectorAll(".sheet").forEach((sh) => { sh.hidden = sh.id !== id; });
  toggleMenu(false);
}
function closeSheets() {
  document.querySelectorAll(".sheet").forEach((sh) => { sh.hidden = true; });
  input.focus();
}
document.querySelectorAll(".sheet [data-close]").forEach((b) => b.addEventListener("click", closeSheets));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.querySelector(".sheet:not([hidden])")) { e.preventDefault(); closeSheets(); }
});

// Past chats, shown again as they looked: your messages, answers, settled cards.
function renderPast(chat) {
  const t = threadFor(chat.app);
  t.el.querySelectorAll(".msg").forEach((m) => m.remove());
  if (!chat.messages.length) { t.empty.style.display = ""; return; }
  hideEmpty(t);
  for (const m of chat.messages) {
    const el = document.createElement("div");
    if (m.role === "user") {
      el.className = "msg user";
      el.innerHTML = '<div class="bubble"></div>';
      el.firstChild.textContent = m.text;
    } else {
      el.className = "msg assistant";
      el.innerHTML = '<img class="logo" src="/logo" alt=""><div class="body"></div>';
      const body = el.querySelector(".body");
      let all = "";
      for (const p of m.parts || []) {
        if (p.card !== undefined) {
          const card = permissionCard({ id: "", title: p.card, detail: "", always_label: "" });
          settleCard(card, p.decision);
          body.appendChild(card);
        } else if (p.md) {
          const md = document.createElement("div"); md.className = "md"; md.innerHTML = markdown(p.md);
          body.appendChild(md); all += (all ? "\n\n" : "") + p.md;
        }
      }
      if (m.error) { const e = document.createElement("div"); e.className = "error"; e.textContent = m.error; body.appendChild(e); }
      if (all) {
        const acts = document.createElement("div"); acts.className = "actions";
        const b = document.createElement("button"); b.className = "act"; b.innerHTML = ICONS.copy + "<span>Copy</span>";
        b.onclick = () => copy(all); acts.appendChild(b); body.appendChild(acts);
      }
    }
    t.el.appendChild(el);
  }
  t.el.querySelectorAll(".msg.assistant").forEach((e, i, all) => e.classList.toggle("last", i === all.length - 1));
  if (chat.app === currentApp) { input.placeholder = `Reply to ${$("name").textContent || "Claude"}…`; scroller.scrollTop = scroller.scrollHeight; }
}

let historyFilter = "app", historyData = { chats: [], current: {} };
function dayLabel(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString(undefined, { weekday: "long" });
  return d.toLocaleDateString(undefined, { day: "numeric", month: "long", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" });
}
function renderHistory() {
  const list = $("history-list"), q = $("history-search").value.trim().toLowerCase();
  list.textContent = "";
  $("filter-app").textContent = appName ? `${appName}` : "This app";
  const items = historyData.chats.filter((c) =>
    (historyFilter === "all" || !currentApp || c.app === currentApp) && (!q || c.title.toLowerCase().includes(q)));
  if (!items.length) {
    const p = document.createElement("div"); p.className = "hist-empty";
    p.textContent = q ? "No chats match." : "No saved chats yet.";
    list.appendChild(p); return;
  }
  let lastDay = "";
  for (const c of items) {
    const day = dayLabel(c.updated);
    if (day !== lastDay) {
      const h = document.createElement("div"); h.className = "hist-day"; h.textContent = day; list.appendChild(h); lastDay = day;
    }
    const row = document.createElement("div");
    row.className = "hist-item" + (historyData.current[c.app] === c.id ? " current" : "");
    row.tabIndex = 0; row.setAttribute("role", "button");
    const time = new Date(c.updated * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    row.innerHTML = '<div class="hist-text"><span class="hist-title"></span><span class="hist-meta"></span></div>' +
      '<button type="button" class="hist-del" title="Delete chat" aria-label="Delete chat">' +
      '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg></button>';
    row.querySelector(".hist-title").textContent = c.title;
    const n = c.count === 1 ? "1 message" : `${c.count} messages`;
    row.querySelector(".hist-meta").textContent = [historyFilter === "all" ? c.app_name : "", time, n].filter(Boolean).join(" · ");
    const open = () => openChat(c);
    row.addEventListener("click", (e) => { if (!e.target.closest(".hist-del")) open(); });
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === row) open(); });
    row.querySelector(".hist-del").addEventListener("click", async () => {
      await api("/api/history/delete", { id: c.id }).catch((e) => toast(e.message, true));
      historyData.chats = historyData.chats.filter((x) => x.id !== c.id);
      if (historyData.current[c.app] === c.id) delete historyData.current[c.app];
      renderHistory();
    });
    list.appendChild(row);
  }
}
async function showHistory() {
  openSheet("history-sheet");
  $("history-search").value = "";
  try {
    historyData = await api("/api/history");
    $("history-off").hidden = historyData.enabled;
  } catch (e) { toast(e.message, true); }
  renderHistory();
  $("history-search").focus();
}
async function openChat(c) {
  if (busy) { toast("Wait until Claude has finished answering.", true); return; }
  try {
    const chat = await api("/api/history/open", { id: c.id });
    if (!currentApp) switchApp(chat.app, chat.app_name, chat.kind, chat.noun);   // nothing open: show it anyway
    renderPast(chat);
    closeSheets();
    if (chat.app !== currentApp) toast(`Opened in ${c.app_name}. Switch to ${c.app_name} to carry on.`);
  } catch (e) { toast(e.message, true); }
}
$("history-btn").addEventListener("click", showHistory);
$("history-search").addEventListener("input", renderHistory);
$("history-filter").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  historyFilter = b.dataset.f;
  $("history-filter").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  renderHistory();
}));

// Settings save as you change them.
const form = $("settings-form");
let settingsTimer = null, settingsPending = {};
function fillSettings(values) {
  for (const el of form.elements) {
    if (!el.name || !(el.name in values)) continue;
    const v = values[el.name];
    if (el.type === "checkbox") el.checked = !!v;
    else if (el.type === "color") { el.value = v || getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#c96442"; el.dataset.set = v ? "1" : ""; }
    else el.value = v ?? "";
  }
  form.elements["button_size"].disabled = !values.button;
}
async function showSettings() {
  openSheet("settings-sheet");
  $("settings-saved").textContent = "";
  try {
    const r = await api("/api/settings");
    fillSettings(r.values);
    $("settings-path").textContent = `Saved in ${r.config_path}`;
  } catch (e) { toast(e.message, true); }
}
async function saveSettings(changes, reset) {
  try {
    const r = await api("/api/settings", reset ? { reset: true } : { changes });
    fillSettings(r.values);
    $("settings-saved").textContent = "Saved";
    setTimeout(() => { $("settings-saved").textContent = ""; }, 1500);
    lookKey = ""; await refreshState(true);
    showMode((await api("/api/state")).mode);
  } catch (e) {
    toast(e.message, true);
    showSettings();
  }
}
function queueSetting(el) {
  let v = el.type === "checkbox" ? el.checked : el.value;
  if (el.type === "number") { if (el.value === "" || !el.checkValidity()) { el.reportValidity(); return; } v = Number(el.value); }
  settingsPending[el.name] = v;
  clearTimeout(settingsTimer);
  const wait = el.type === "text" || el.type === "number" ? 500 : 0;
  settingsTimer = setTimeout(() => { const c = settingsPending; settingsPending = {}; saveSettings(c); }, wait);
}
form.addEventListener("input", (e) => { if (e.target.name && e.target.type !== "color") queueSetting(e.target); });
form.addEventListener("change", (e) => { if (e.target.name && (e.target.type === "color" || e.target.tagName === "SELECT" || e.target.type === "checkbox")) queueSetting(e.target); });
form.addEventListener("submit", (e) => e.preventDefault());
$("accent-reset").addEventListener("click", () => saveSettings({ "window.colors.accent": "" }));
$("settings-reset").addEventListener("click", () => saveSettings(null, true));
$("history-clear").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  if (b.dataset.armed !== "1") {      // ask once: it can't be undone
    b.dataset.armed = "1"; b.textContent = "Delete all chats?";
    setTimeout(() => { b.dataset.armed = ""; b.textContent = "Delete all"; }, 4000);
    return;
  }
  b.dataset.armed = ""; b.textContent = "Delete all";
  try { const r = await api("/api/history/clear", {}); toast(r.deleted === 1 ? "Deleted 1 chat" : `Deleted ${r.deleted} chats`); }
  catch (err) { toast(err.message, true); }
});
$("settings-btn").addEventListener("click", showSettings);

showMode(mode);
refreshState().then(() => { if (!currentApp) { threadFor("none").el.hidden = false; renderSuggestions(); } });
stateTimer = setInterval(() => { if (!document.hidden && !busy) refreshState(); }, 2000);
// Switch as soon as the panel moves to another app or window: the server answers
// /api/wait when that happens. Show the quick header first, then the full one.
(async function watchAnchor() {
  let v = -1;
  for (;;) {
    try {
      const r = await api(`/api/wait?v=${v}`);
      if (r.v !== v) {
        v = r.v;
        if (!busy) { await refreshState(true); refreshState(); }
      }
    } catch (e) {
      await new Promise((ok) => setTimeout(ok, 2000));
    }
  }
})();
updateSend();
input.focus();
