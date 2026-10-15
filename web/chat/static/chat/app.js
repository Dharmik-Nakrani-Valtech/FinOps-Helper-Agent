"use strict";
// All model/tool text is rendered with DOM APIs (textContent / append); no HTML string is ever parsed.

const csrf = document.querySelector("meta[name=csrf-token]").content;
const $ = (id) => document.getElementById(id);
const log = $("log");
const sendBtn = $("send");
const msgInput = $("msg");

async function post(url, body) {
  const r = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  return { status: r.status, data };
}

function describeError(status, data) {
  if (status === 429) return "Too many requests. Please wait a moment and try again.";
  if (status === 401 || status === 403) return "Your session expired. Reload the page and sign in again.";
  if (data && data.message) return data.message;
  if (data && data.detail) return data.detail;
  if (data && typeof data === "object") {
    const parts = Object.entries(data).map(([k, v]) => `${k}: ${[].concat(v).join(" ")}`);
    if (parts.length) return parts.join("; ");
  }
  return `Request failed (${status}).`;
}

/* ---------- minimal, safe markdown renderer ---------- */
function inline(parent, text) {
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parent.append(text.slice(last, m.index));
    const tok = m[0];
    const el = document.createElement(tok.startsWith("**") ? "strong" : tok.startsWith("`") ? "code" : "em");
    el.textContent = tok.replace(/^(\*\*|\*|`)|(\*\*|\*|`)$/g, "");
    parent.append(el);
    last = m.index + tok.length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

function renderMarkdown(container, text) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (line.startsWith("```")) {
      const buf = []; i++;
      while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]);
      i++;
      const pre = document.createElement("pre");
      pre.textContent = buf.join("\n");
      container.append(pre);
    } else if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const table = document.createElement("table");
      const head = document.createElement("tr");
      cells(line).forEach((c) => { const th = document.createElement("th"); inline(th, c); head.append(th); });
      table.append(head);
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const tr = document.createElement("tr");
        cells(lines[i]).forEach((c) => {
          const td = document.createElement("td");
          if (/^[-+]?[$€£]?\s?[\d,.]+%?\s?[A-Z]{0,3}$/.test(c)) td.className = "num";
          inline(td, c);
          tr.append(td);
        });
        table.append(tr);
        i++;
      }
      container.append(table);
    } else if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const list = document.createElement(ordered ? "ol" : "ul");
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        const li = document.createElement("li");
        inline(li, lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ""));
        list.append(li);
        i++;
      }
      container.append(list);
    } else if (/^#{1,4}\s+/.test(line)) {
      const h = document.createElement("p");
      const s = document.createElement("strong");
      s.textContent = line.replace(/^#{1,4}\s+/, "");
      h.append(s);
      container.append(h);
      i++;
    } else {
      const buf = [];
      while (i < lines.length && lines[i].trim() && !/^(```|#{1,4}\s)/.test(lines[i]) && !/^\s*([-*]|\d+\.)\s+/.test(lines[i])) buf.push(lines[i++]);
      const p = document.createElement("p");
      inline(p, buf.join(" "));
      container.append(p);
    }
  }
}

/* ---------- chat ---------- */
function addMessage(cls, text) {
  const d = document.createElement("div");
  d.className = `msg ${cls}`;
  if (text) d.textContent = text;
  log.append(d);
  log.scrollTop = log.scrollHeight;
  return d;
}

function rangeText(r) { return r ? `${r.start} to ${r.end} (end exclusive)` : ""; }

function renderSources(container, sources) {
  if (!sources || !sources.length) return;
  const det = document.createElement("details");
  det.className = "sources";
  const sum = document.createElement("summary");
  sum.textContent = `Sources (${sources.length})`;
  det.append(sum);
  const ul = document.createElement("ul");
  sources.forEach((s) => {
    const li = document.createElement("li");
    const bits = [s.data_source];
    if (s.time_range) bits.push(`range ${rangeText(s.time_range)}`);
    if (s.current_range) bits.push(`current ${rangeText(s.current_range)}`);
    if (s.previous_range) bits.push(`previous ${rangeText(s.previous_range)}`);
    li.textContent = bits.join(" | ");
    ul.append(li);
  });
  det.append(ul);
  container.append(det);
}

let busy = false;
async function ask(message) {
  if (busy || !message.trim()) return;
  busy = true; sendBtn.disabled = true;
  addMessage("user", message);
  const pending = addMessage("bot typing", "Thinking");
  const { status, data } = await post("/api/chat", { message });
  pending.remove();
  if (status === 200 && data.ok) {
    const bot = addMessage("bot");
    renderMarkdown(bot, data.answer || "");
    renderSources(bot, data.sources);
    if (!data.sources || !data.sources.length) {
      const note = document.createElement("div");
      note.className = "hint";
      note.textContent = "No data source was used for this answer; treat it with caution.";
      bot.append(note);
    }
  } else {
    addMessage("err", describeError(status, data));
  }
  busy = false; sendBtn.disabled = false; msgInput.focus();
}

$("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = msgInput.value;
  msgInput.value = "";
  updateCounter();
  ask(v);
});
document.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => ask(b.dataset.q)));

function updateCounter() { $("counter").textContent = `${msgInput.value.length} / 1000`; }
msgInput.addEventListener("input", updateCounter);
updateCounter();

/* ---------- onboarding ---------- */
function setStep(id, state) { $(id).className = state; }

$("connect").addEventListener("click", async () => {
  const btn = $("connect");
  const msg = $("onboard-msg");
  btn.disabled = true; msg.textContent = "";
  setStep("step-imp", "run"); setStep("step-dry", "");
  const { status, data } = await post("/api/onboard", {
    project_id: $("project").value.trim(),
    sa_email: $("sa").value.trim(),
    billing_table: $("table").value.trim(),
  });
  if (status === 200 && data.ok) {
    setStep("step-imp", "ok"); setStep("step-dry", "ok");
    $("conn-badge").textContent = "connected"; $("conn-badge").className = "badge ok";
    msg.textContent = data.message + (data.estimated_bytes_scanned != null ? ` (dry-run would scan ${data.estimated_bytes_scanned} bytes)` : "");
  } else if (status === 422 && data.step) {
    setStep("step-imp", data.step === "impersonation" ? "fail" : "ok");
    setStep("step-dry", data.step === "dry_run_query" ? "fail" : "");
    msg.textContent = data.message;
  } else {
    setStep("step-imp", "fail");
    msg.textContent = describeError(status, data);
  }
  btn.disabled = false;
});

/* ---------- recommendations (direct API call, no LLM) ---------- */
const money = (v, cur) => (v == null ? "" : `${v.toFixed(2)} ${cur || ""}`.trim());

function renderRecs(data) {
  const box = $("recs-table");
  box.replaceChildren();
  $("recs-total").textContent = (data.total_estimated_monthly_savings || [])
    .map((t) => `${money(t.amount, t.currency)}/month`).join(" + ");
  if (!data.recommendations.length) { $("recs-msg").textContent = "No recommendations returned."; return; }
  const table = document.createElement("table");
  const head = document.createElement("tr");
  ["Type", "Resource", "Location", "Description", "Est. monthly savings", ""].forEach((h) => {
    const th = document.createElement("th"); th.textContent = h; head.append(th);
  });
  table.append(head);
  data.recommendations.forEach((r) => {
    const tr = document.createElement("tr");
    const resource = r.resource ? r.resource.split("/").pop() : "";
    [r.recommender_type, resource, r.location, r.description].forEach((v) => {
      const td = document.createElement("td"); td.textContent = v || ""; tr.append(td);
    });
    const sav = document.createElement("td");
    sav.className = "num"; sav.textContent = money(r.estimated_monthly_savings, r.currency);
    tr.append(sav);
    const act = document.createElement("td");
    const b = document.createElement("button");
    b.textContent = "Explain";
    b.addEventListener("click", () => ask(`Explain this recommendation and its risks: ${r.description} (${resource}, ${r.location})`.slice(0, 1000)));
    act.append(b); tr.append(act);
    table.append(tr);
  });
  box.append(table);
  const notes = [];
  if (data.unquantified_count) notes.push(`${data.unquantified_count} without a 30-day savings projection.`);
  if (data.partial_errors.length) notes.push(`Unavailable: ${data.partial_errors.map((e) => `${e.recommender_type} (${e.error_code})`).join(", ")}.`);
  notes.push(`Sources: ${data.sources.join("; ")}`);
  $("recs-msg").textContent = notes.join(" ");
}

$("recs-load").addEventListener("click", async () => {
  const btn = $("recs-load");
  btn.disabled = true; $("recs-msg").textContent = "Loading...";
  const r = await fetch("/api/recommendations", { credentials: "same-origin" });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (r.status === 200 && data.ok) renderRecs(data);
  else { $("recs-table").replaceChildren(); $("recs-msg").textContent = describeError(r.status, data); }
  btn.disabled = false;
});
