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
  if (status === 403 && data && /permission/i.test(data.detail || "")) return data.detail;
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

const AGENT_LABELS = { cost_analyst: "cost analyst", resource_analyst: "resource analyst", optimization_advisor: "optimization advisor" };

let busy = false;
async function ask(message) {
  if (busy || !message.trim()) return null;
  showTab("chat");
  busy = true; sendBtn.disabled = true;
  stopSpeaking();
  addMessage("user", message);
  const pending = addMessage("bot typing", "Thinking");
  const { status, data } = await post("/api/chat", { message });
  pending.remove();
  let answer = null;
  if (status === 200 && data.ok) {
    answer = data.answer || "";
    lastAnswer = answer;
    const bot = addMessage("bot");
    renderMarkdown(bot, data.answer || "");
    renderSources(bot, data.sources);
    if (speakToggle.checked && !conv.active) speak(answer); // a voice conversation reads the answer itself
    if (data.agent) {
      const who = el("div", "hint", `Answered by the ${AGENT_LABELS[data.agent] || data.agent}`);
      bot.append(who);
    }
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
  return answer;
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

/* ---------- voice: the browser's own speech APIs; this app never sees audio ---------- */
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
const canListen = Boolean(SpeechRec);
const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
const convBtn = $("voice-conv"), speakToggle = $("speak-toggle"), speakStop = $("speak-stop");
const speakLast = $("speak-last"), voiceMsg = $("voice-msg");
const muteBtn = $("voice-mute"), skipBtn = $("voice-skip"), endBtn = $("voice-end"), callClock = $("voice-clock");
const popup = $("voice-popup"), popupPhase = $("voice-phase"), popupText = $("voice-popup-text"), popupHint = $("voice-popup-hint");
const voiceSelect = $("voice-select"), rateInput = $("voice-rate");
const MAX_VOICE_TURNS = 20; // questions per call: each one is a model call
const MAX_CALL_MINUTES = 15; // longest call
const MAX_SILENCES = 2; // quiet listening rounds in a row before the assistant hangs up
const VOICE_ERRORS = {
  "not-allowed": "Microphone access is blocked. Allow it for this site in the browser, then try again.",
  "service-not-allowed": "Speech recognition is not allowed in this browser or by its settings.",
  "audio-capture": "No microphone was found.",
  "network": "The browser's speech service could not be reached.",
  "start-failed": "Voice input could not start. Try again.",
};

/* voice-helpers:start (pure functions, no DOM: unit-tested outside the browser) */
const MAX_SPOKEN_CHARS = 1500;
function normalizeSpeech(text) {
  return text.toLowerCase().replace(/[^a-z0-9' ]+/g, " ").replace(/\s+/g, " ").trim();
}

// Only a whole utterance is a command, so a real question that contains "stop" is never swallowed.
const VOICE_COMMANDS = {
  stop: ["stop", "stop listening", "exit", "end call", "end the call", "hang up", "goodbye", "good bye", "bye", "bye bye"],
  cancel: ["cancel", "never mind", "nevermind", "scratch that", "discard"],
  repeat: ["repeat", "repeat that", "say that again", "read that again", "read it again", "again"],
};
function voiceCommand(text) {
  const spoken = normalizeSpeech(text);
  for (const [name, phrases] of Object.entries(VOICE_COMMANDS)) {
    if (phrases.includes(spoken)) return name;
  }
  return null;
}

// Markdown, tables and the Source line are for the eyes: speak the words only, and say when the rest is on screen.
function plainForSpeech(text) {
  const lines = text
    .replace(/```[\s\S]*?```/g, " ")
    .split("\n")
    .filter((line) => !/^\s*source\b/i.test(line) && !/^[\s|:-]+$/.test(line))
    .map((line) => (/^\s*\|/.test(line) ? line.replace(/^\s*\||\|\s*$/g, "").split("|").map((c) => c.trim()).join(", ") : line));
  const words = lines
    .join("\n")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s*([-*•]|\d+\.)\s+/gm, "")
    .replace(/[`*#>]/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (words.length <= MAX_SPOKEN_CHARS) return words;
  return `${words.slice(0, MAX_SPOKEN_CHARS)} ... The rest of the answer is on screen.`;
}
/* voice-helpers:end */

const conv = { active: false, turns: 0, id: 0, muted: false, unmute: null, startedAt: 0 };
let recognizer = null;
let lastAnswer = "";
let speakDone = null; // resolves the current spoken answer

function setVoiceMsg(text) { voiceMsg.textContent = text; }

// The popup shows what the assistant is doing: listening (pulsing microphone), sending, thinking, speaking.
const PHASES = { calling: "Calling", listening: "Listening", thinking: "Thinking", speaking: "Speaking", muted: "Muted" };
function setPhase(phase, text, hint) {
  popup.className = `voice-popup phase-${phase}`;
  popupPhase.textContent = PHASES[phase];
  popupText.textContent = text || "";
  popupHint.textContent = hint || "";
}

if (canListen || canSpeak) { $("voice-row").hidden = false; $("voice-hint").hidden = false; }
if (canListen && canSpeak) convBtn.hidden = false; // a call needs both: hearing you and answering aloud
if (canSpeak) {
  speakLast.hidden = false;
  $("speak-label").hidden = false;
  speakToggle.checked = localStorage.getItem("finops-read-aloud") === "1";
  $("voice-options").hidden = false;
}

/* ----- speaking ----- */
function chosenVoice() {
  const name = localStorage.getItem("finops-voice");
  return window.speechSynthesis.getVoices().find((v) => v.name === name) || null;
}

function fillVoices() {
  if (!canSpeak) return;
  const lang = (navigator.language || "en").split("-")[0].toLowerCase();
  const all = window.speechSynthesis.getVoices();
  const mine = all.filter((v) => v.lang.toLowerCase().startsWith(lang));
  const shown = mine.length ? mine : all;
  voiceSelect.replaceChildren(el("option", null, "Default voice"));
  voiceSelect.firstChild.value = "";
  shown.forEach((v) => {
    const o = el("option", null, `${v.name} (${v.lang})`);
    o.value = v.name;
    voiceSelect.append(o);
  });
  voiceSelect.value = localStorage.getItem("finops-voice") || "";
}
if (canSpeak) {
  fillVoices();
  window.speechSynthesis.addEventListener("voiceschanged", fillVoices); // the list loads late in some browsers
  const savedRate = Number(localStorage.getItem("finops-voice-rate"));
  if (savedRate >= 0.7 && savedRate <= 1.5) rateInput.value = String(savedRate);
}
voiceSelect.addEventListener("change", () => localStorage.setItem("finops-voice", voiceSelect.value));
rateInput.addEventListener("change", () => localStorage.setItem("finops-voice-rate", rateInput.value));

function stopSpeaking() {
  if (canSpeak) window.speechSynthesis.cancel();
  speakStop.hidden = true;
  if (speakDone) speakDone();
}

// Speaks `text`; the promise resolves when it has finished or was stopped.
function speakAsync(text) {
  const words = plainForSpeech(text);
  if (!canSpeak || !words) return Promise.resolve();
  window.speechSynthesis.cancel();
  return new Promise((resolve) => {
    const utter = new SpeechSynthesisUtterance(words);
    const voice = chosenVoice();
    if (voice) utter.voice = voice;
    utter.lang = voice ? voice.lang : navigator.language || "en-US";
    utter.rate = Number(rateInput.value) || 1;
    const done = () => { speakDone = null; speakStop.hidden = true; resolve(); };
    utter.onend = done;
    utter.onerror = done;
    speakDone = done;
    speakStop.hidden = false;
    window.speechSynthesis.speak(utter);
  });
}
function speak(text) { speakAsync(text); }

speakToggle.addEventListener("change", () => {
  localStorage.setItem("finops-read-aloud", speakToggle.checked ? "1" : "0");
  if (!speakToggle.checked) stopSpeaking();
});
speakStop.addEventListener("click", stopSpeaking);
speakLast.addEventListener("click", () => { if (lastAnswer) speak(lastAnswer); else setVoiceMsg("There is no answer to read yet."); });

/* ----- listening ----- */
// One listening round. Resolves {text, error}; the text is also shown in the question box as it is heard.
function listenOnce() {
  stopSpeaking(); // never transcribe the assistant's own voice
  return new Promise((resolve) => {
    let rec;
    try { rec = new SpeechRec(); } catch (_) { resolve({ text: "", error: "start-failed" }); return; }
    recognizer = rec;
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    rec.continuous = false;
    const base = msgInput.value ? `${msgInput.value.trimEnd()} ` : "";
    let text = "", error = "";
    rec.onresult = (e) => {
      let heard = "";
      for (const r of e.results) heard += r[0].transcript;
      text = heard;
      msgInput.value = (base + heard).slice(0, 1000);
      updateCounter();
      popupText.textContent = heard; // what is being heard, live
    };
    rec.onerror = (e) => { error = e.error === "aborted" ? "" : e.error; };
    rec.onend = () => { recognizer = null; resolve({ text: text.trim(), error }); };
    try { rec.start(); } catch (_) { recognizer = null; resolve({ text: "", error: "start-failed" }); }
  });
}

function voiceUi() {
  convBtn.setAttribute("aria-pressed", conv.active ? "true" : "false");
  popup.hidden = !conv.active;
}

/* ----- the call ----- */
// Short phone-style tones from the browser's audio (no audio files). Each step is a chord played for `ms`.
let audioCtx = null;
function tone(steps, ms) {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const start = audioCtx.currentTime;
    steps.forEach((chord, i) => chord.forEach((hz) => {
      const osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
      osc.frequency.value = hz;
      gain.gain.value = 0.04; // quiet
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(start + (i * ms) / 1000);
      osc.stop(start + ((i + 1) * ms) / 1000 - 0.02);
    }));
    return new Promise((resolve) => setTimeout(resolve, steps.length * ms));
  } catch (_) {
    return Promise.resolve(); // no audio output: the call still works
  }
}
const RING = [[440, 480], [440, 480], [440, 480]];
const HANG_UP = [[480, 620], [], [480, 620]];

const clock = (ms) => {
  const total = Math.floor(ms / 1000);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
};

let callTimer = null;
function startTimer() {
  const began = Date.now();
  callTimer = setInterval(() => { callClock.textContent = clock(Date.now() - began); }, 1000);
  callClock.textContent = "00:00";
}
function stopTimer() { clearInterval(callTimer); callTimer = null; }

function setMuted(on) {
  conv.muted = on;
  muteBtn.setAttribute("aria-pressed", on ? "true" : "false");
  muteBtn.textContent = on ? "Unmute" : "Mute";
  if (on) {
    if (recognizer) recognizer.abort(); // stop listening at once
    setPhase("muted", "", "Your microphone is muted. Press Unmute to carry on.");
  } else if (conv.unmute) {
    conv.unmute();
  }
}
function waitUntilUnmuted() { return new Promise((resolve) => { conv.unmute = () => { conv.unmute = null; resolve(); }; }); }

// A phone call: it rings, answers, then you simply talk and it talks back until you hang up.
// Bounded: at most MAX_VOICE_TURNS questions and MAX_CALL_MINUTES, hangs up after two silences, and every
// question is a model call.
async function converse() {
  const id = ++conv.id;
  const alive = () => conv.active && conv.id === id; // a newer call must not be ended by this one unwinding
  conv.active = true;
  conv.turns = 0;
  conv.muted = false;
  muteBtn.setAttribute("aria-pressed", "false");
  muteBtn.textContent = "Mute";
  let silences = 0;
  let ending = "";
  callClock.textContent = "Calling...";
  setPhase("calling", "", "");
  voiceUi();
  await tone(RING, 450);
  if (alive()) {
    startTimer();
    const startedAt = Date.now();
    conv.startedAt = startedAt;
    setPhase("speaking", "", "Say \"goodbye\" or press End call to hang up.");
    await speakAsync("Hi, FinOps Helper here. What would you like to know?");
    while (alive() && conv.turns < MAX_VOICE_TURNS && Date.now() - startedAt < MAX_CALL_MINUTES * 60000) {
      if (conv.muted) { await waitUntilUnmuted(); if (!alive()) break; }
      setPhase("listening", "", "Go ahead. Say \"repeat\" to hear the last answer again, or \"goodbye\" to end the call.");
      const heard = listenOnce();
      voiceUi();
      const { text, error } = await heard;
      if (!alive()) break;
      if (conv.muted) continue; // the microphone was muted while listening: wait, do not count it as silence
      if (error && error !== "no-speech") { ending = VOICE_ERRORS[error] || `Voice input stopped (${error}).`; break; }
      if (!text) {
        silences += 1;
        if (silences >= MAX_SILENCES) { await speakAsync("I can't hear you, so I'll hang up now. Goodbye."); break; }
        await speakAsync("Are you still there?");
        continue;
      }
      silences = 0;
      const command = voiceCommand(text);
      clearQuestionBox();
      if (command === "stop") { await speakAsync("Goodbye."); break; }
      if (command === "cancel") continue; // "never mind": nothing was sent
      if (command === "repeat") {
        if (lastAnswer) { setPhase("speaking", "", "Press Skip to interrupt."); await speakAsync(lastAnswer); }
        continue;
      }
      conv.turns += 1;
      setPhase("thinking", text, "");
      const answer = await ask(text);
      if (!alive()) break;
      if (answer === null) { ending = "That question could not be answered, so the call ended."; break; }
      setPhase("speaking", "", "Press Skip to interrupt.");
      await speakAsync(answer);
    }
    if (alive() && conv.turns >= MAX_VOICE_TURNS) ending = `The call ended after ${MAX_VOICE_TURNS} questions. Call again to continue.`;
    if (alive() && Date.now() - startedAt >= MAX_CALL_MINUTES * 60000) ending = `The call ended after ${MAX_CALL_MINUTES} minutes. Call again to continue.`;
  }
  if (conv.id !== id) return;
  const wasConnected = callTimer !== null;
  conv.active = false;
  stopTimer();
  stopSpeaking();
  voiceUi();
  setVoiceMsg(ending);
  if (wasConnected) await tone(HANG_UP, 220);
}

function endConversation() {
  conv.active = false;
  if (recognizer) recognizer.abort();
  if (conv.unmute) conv.unmute();
  stopSpeaking();
}

convBtn.addEventListener("click", () => { if (conv.active) endConversation(); else converse(); }); // one click places the call
endBtn.addEventListener("click", endConversation);
muteBtn.addEventListener("click", () => setMuted(!conv.muted));
skipBtn.addEventListener("click", stopSpeaking); // cut the assistant off; the call goes back to listening
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (conv.active) endConversation();
  else { stopSpeaking(); if (recognizer) recognizer.abort(); }
});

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
    loaded.overview = loaded.recs = loaded.checks = loaded.resources = loaded.metrics = loaded.rules = false; // new project: reload every view
    if (!$("tab-connection").hidden) { loaded.rules = true; loadRuleSettings(); }
    showTab("overview");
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

const RECOMMENDER_STATUS = {
  ok: "Checked",
  no_permission: "Needs permission",
  not_applicable: "Nothing to check here",
  error: "Error",
};

function setLines(box, lines) {
  box.replaceChildren();
  lines.forEach((l) => box.append(el("div", null, l)));
}

// Which recommenders were asked, and what each one said: nothing is silently left out.
function renderChecked(data) {
  const box = $("recs-checked");
  box.replaceChildren();
  if (!data.recommenders || !data.recommenders.length) return;
  const det = el("details", "chart-table");
  const answered = data.recommenders.filter((r) => r.status === "ok").length;
  det.append(el("summary", null, `What was checked (${answered} of ${data.recommenders.length} recommenders answered)`));
  const t = el("table", "data-table");
  const head = el("tr");
  ["Recommender", "Status", "Where", "Active", "Detail"].forEach((h) => head.append(el("th", null, h)));
  t.append(head);
  data.recommenders.forEach((r) => {
    const tr = el("tr");
    tr.append(el("td", null, r.label));
    tr.append(el("td", null, RECOMMENDER_STATUS[r.status] || r.status));
    tr.append(el("td", null, (r.locations || []).join(", ")));
    tr.append(el("td", "num", String(r.count)));
    tr.append(el("td", null, r.detail || ""));
    t.append(tr);
  });
  det.append(t);
  box.append(det);
}

function renderRecs(data) {
  const box = $("recs-table");
  box.replaceChildren();
  $("recs-total").textContent = (data.total_estimated_monthly_savings || [])
    .map((t) => `${money(t.amount, t.currency)}/month`).join(" + ");
  renderChecked(data);
  const notes = (data.notes || []).slice();
  if (!data.recommendations.length) {
    setLines($("recs-msg"), notes.length ? notes : ["No recommendations returned."]);
    return;
  }
  const table = document.createElement("table");
  const head = document.createElement("tr");
  ["Recommender", "Resource", "Location", "Priority", "Recommendation", "Est. monthly savings", ""].forEach((h) => {
    const th = document.createElement("th"); th.textContent = h; head.append(th);
  });
  table.append(head);
  data.recommendations.forEach((r) => {
    const tr = document.createElement("tr");
    const resource = r.resource ? r.resource.split("/").pop() : "";
    const kind = r.recommender_label || r.recommender_type;
    [kind, resource, r.location, r.priority, r.description].forEach((v) => {
      const td = document.createElement("td"); td.textContent = v || ""; tr.append(td);
    });
    const sav = document.createElement("td");
    sav.className = "num"; sav.textContent = money(r.estimated_monthly_savings, r.currency);
    tr.append(sav);
    const act = document.createElement("td");
    const b = document.createElement("button");
    b.textContent = "Explain";
    b.addEventListener("click", () => ask(`Explain this recommendation and its risks: ${r.description} (${kind}, ${resource}, ${r.location})`.slice(0, 1000)));
    if (TABS.includes("chat")) act.append(b);
    tr.append(act);
    table.append(tr);
  });
  box.append(table);
  if (data.unquantified_count) notes.push(`${data.unquantified_count} without a 30-day savings projection (blank savings).`);
  if (data.truncated) notes.push("More recommendations may exist than shown.");
  if (data.partial_errors.length) notes.push(`Errors from: ${data.partial_errors.map((e) => e.recommender_type).join(", ")}.`);
  notes.push(`Source: ${data.sources.join("; ")}`);
  setLines($("recs-msg"), notes);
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

/* ---------- checks (fixed rules in code, no LLM) ---------- */
const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 };
let checksData = null;
let triageOpen = null; // fingerprint of the finding whose editor is open

/* Finding workflow: team decisions (status, owner, note, ticket) saved per project. They only annotate a finding;
   the rules still flag it on every run. Everything is built with textContent. */
const CAN_TRIAGE = document.body.dataset.triage === "1";
const WF_LABELS = {
  open: "Open", in_progress: "In progress", accepted: "Accepted risk", fixed: "Marked fixed",
  still_detected: "Fixed, still detected",
};
const WF_HINTS = {
  still_detected: "Marked fixed, but the rules still flag it. Billing and 14-day CPU data lag, so a few days is normal; if it persists, the fix did not work.",
};

function wfStatus(f) {
  const w = f.workflow;
  return !w ? "open" : w.still_detected ? "still_detected" : w.status;
}

function wfCell(f) {
  const td = el("td");
  const st = wfStatus(f);
  const badge = el("span", `wf wf-${st}`, WF_LABELS[st]);
  if (WF_HINTS[st]) badge.title = WF_HINTS[st];
  td.append(badge);
  const w = f.workflow;
  if (w) {
    if (w.owner) td.append(el("div", "hint", `Owner: ${w.owner}`));
    if (w.note) td.append(el("div", "hint", w.note));
    if (/^https:\/\//.test(w.ticket_url)) {
      const a = el("a", null, "Ticket");
      a.href = w.ticket_url; a.target = "_blank"; a.rel = "noopener noreferrer";
      td.append(el("div", "hint")); td.lastChild.append(a);
    }
    td.append(el("div", "hint", `${w.updated_by || "someone"}, ${w.updated_at.replace("T", " ").slice(0, 16)} UTC`));
  }
  return td;
}

function triageEditor(f, columns) {
  const tr = el("tr", "triage-row");
  const td = el("td"); td.colSpan = columns;
  const w = f.workflow || {};
  const field = (label, node) => { const d = el("div"); d.append(el("label", null, label), node); return d; };
  const status = el("select");
  Object.entries(WF_LABELS).filter(([k]) => k !== "still_detected").forEach(([k, v]) => {
    const o = el("option", null, k === "open" ? "Open (clear decision)" : v); o.value = k;
    if (k === (w.status || "open")) o.selected = true;
    status.append(o);
  });
  const owner = el("input"); owner.maxLength = 100; owner.value = w.owner || ""; owner.placeholder = "Person or team";
  const note = el("input"); note.maxLength = 500; note.value = w.note || "";
  note.placeholder = "Why, or what was done (required to accept a risk). No secrets.";
  const ticket = el("input"); ticket.maxLength = 300; ticket.value = w.ticket_url || ""; ticket.placeholder = "https://...";
  const save = el("button", "primary", "Save");
  const cancel = el("button", null, "Cancel");
  const msg = el("span", "hint");
  const form = el("div", "filters");
  form.append(field("Status", status), field("Owner", owner), field("Note", note), field("Ticket link (https)", ticket), save, cancel, msg);
  cancel.addEventListener("click", () => { triageOpen = null; renderChecks(); });
  save.addEventListener("click", () => saveFinding(f, {
    status: status.value, owner: owner.value, note: note.value, ticket_url: ticket.value,
  }, save, msg));
  td.append(form);
  tr.append(td);
  return tr;
}

async function saveFinding(f, vals, btn, msg) {
  btn.disabled = true; msg.textContent = "Saving...";
  const r = await fetch("/api/dashboard/finding", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify({ fingerprint: f.fp, title: f.title, resource: f.resource || "", ...vals }),
  });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (r.status === 200 && data.ok) {
    f.workflow = data.workflow;
    if (f.workflow) f.workflow.still_detected = f.workflow.status === "fixed"; // it is on this page, so it is flagged
    triageOpen = null;
    recountWorkflow();
    renderChecks();
  } else {
    msg.textContent = describeError(r.status, data);
    btn.disabled = false;
  }
}

/* Counts of the findings on the page after a local change; the server's confirmed-fixed and gone counts stay. */
function recountWorkflow() {
  const prev = checksData.workflow_summary;
  if (!prev) return;
  const c = { open: 0, in_progress: 0, accepted: 0, still_detected: 0, confirmed_fixed: prev.confirmed_fixed, gone: prev.gone };
  checksData.findings.forEach((f) => { c[wfStatus(f)] += 1; });
  checksData.workflow_summary = c;
}

function renderWorkflowSummary() {
  const box = $("checks-workflow");
  const c = checksData && checksData.workflow_summary;
  if (!c) { box.textContent = ""; return; }
  const parts = [
    `${c.open} open`, `${c.in_progress} in progress`, `${c.accepted} accepted risk`,
    `${c.still_detected} marked fixed but still detected`, `${c.confirmed_fixed} confirmed fixed`,
  ];
  if (c.gone) parts.push(`${c.gone} no longer flagged without being marked fixed`);
  box.textContent = `Findings by status: ${parts.join(", ")}.`;
}

function renderChecks() {
  const table = $("checks-table");
  table.replaceChildren();
  $("checks-details").replaceChildren();
  const data = checksData;
  if (!data) return;
  const c = data.counts;
  $("checks-total").textContent = data.findings.length
    ? `${c.high} high, ${c.medium} medium, ${c.low} low`
    : "no findings";
  const wanted = $("checks-severity").value;
  const wantedStatus = $("checks-status").value;
  const statusMatches = (f) => {
    const st = wfStatus(f);
    if (wantedStatus === "todo") return st === "open" || st === "still_detected";
    if (wantedStatus === "fixed") return st === "fixed" || st === "still_detected"; // a finding on the page is still flagged
    return !wantedStatus || st === wantedStatus;
  };
  renderWorkflowSummary();
  const findings = data.findings
    .filter((f) => (!wanted || f.severity === wanted) && statusMatches(f))
    .sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]);
  const notes = [];
  if (!findings.length) {
    notes.push(data.findings.length
      ? "No findings with this severity and status."
      : `No findings: the ${data.rules_run.length} rule(s) that ran (${data.rules_run.join(", ") || "none"}) found nothing to flag.`);
  } else {
    const t = el("table", "data-table");
    const head = el("tr");
    ["Severity", "Rule", "Finding", "Resource", "Confidence", "What to do", "Status", ""].forEach((h) => head.append(el("th", null, h)));
    t.append(head);
    findings.forEach((f) => {
      const tr = el("tr");
      const sev = el("td");
      sev.append(el("span", `sev sev-${f.severity}`, f.severity));
      tr.append(sev);
      tr.append(el("td", null, f.rule_id));
      const what = el("td");
      what.append(el("strong", null, f.title));
      f.evidence.forEach((line) => what.append(el("div", "hint", line)));
      tr.append(what);
      tr.append(el("td", null, f.resource || ""));
      tr.append(el("td", null, f.confidence));
      tr.append(el("td", null, f.recommended_action));
      tr.append(wfCell(f));
      const act = el("td");
      if (CAN_TRIAGE) {
        const tb = el("button", null, "Triage");
        tb.addEventListener("click", () => { triageOpen = triageOpen === f.fp ? null : f.fp; renderChecks(); });
        act.append(tb);
      }
      if (TABS.includes("chat")) {
        const b = el("button", null, "Explain");
        b.addEventListener("click", () => ask(`Explain this finding and what to check before acting on it: ${f.title}. ${f.evidence.join(" ")}`.slice(0, 1000)));
        act.append(b);
      }
      tr.append(act);
      t.append(tr);
      if (CAN_TRIAGE && triageOpen === f.fp) t.append(triageEditor(f, 8));
    });
    table.append(t);
  }
  data.skipped.forEach((s) => notes.push(`Not checked (${s.rule_ids.join(", ")}): ${s.message}`));
  data.limitations.forEach((l) => notes.push(l));
  notes.push(`Source: ${data.data_source}`);
  setLines($("checks-msg"), notes);
  const det = el("details", "chart-table");
  det.append(el("summary", null, `What was checked (${data.rules_run.length} rule(s))`));
  const th = el("table", "data-table");
  Object.entries(data.thresholds).forEach(([k, v]) => {
    const tr = el("tr");
    tr.append(el("td", null, k));
    tr.append(el("td", "num", Array.isArray(v) ? v.join(", ") : String(v)));
    th.append(tr);
  });
  det.append(el("div", "hint", `Rules that ran: ${data.rules_run.join(", ") || "none"}. Thresholds used:`));
  det.append(th);
  $("checks-details").append(det);
}

/* History of stored full runs: counts, and what is new or resolved against the run before. */
async function loadHistory() {
  const box = $("checks-history");
  const { status, data } = await getJson("/api/dashboard/history");
  box.replaceChildren();
  if (status !== 200 || !data.ok || !data.runs.length) return;
  const det = el("details", "chart-table");
  det.append(el("summary", null, `History (${data.runs.length} stored run(s))`));
  const t = el("table", "data-table");
  const head = el("tr");
  ["When (UTC)", "Source", "High", "Medium", "Low", "New", "Resolved", "Not checked"].forEach((h) => head.append(el("th", null, h)));
  t.append(head);
  data.runs.forEach((r) => {
    const tr = el("tr");
    tr.append(el("td", null, r.ran_at.replace("T", " ").slice(0, 16)));
    tr.append(el("td", null, r.source));
    [r.counts.high, r.counts.medium, r.counts.low].forEach((n) => tr.append(el("td", "num", String(n))));
    tr.append(el("td", "num", r.new === null ? "" : String(r.new)));
    tr.append(el("td", "num", r.resolved === null ? "" : String(r.resolved)));
    tr.append(el("td", null, r.skipped_rules.join(", ")));
    t.append(tr);
  });
  det.append(t);
  det.append(el("div", "hint", "Only full runs of all checks are stored (at most one an hour from the dashboard, plus scheduled runs). New and resolved compare each run with the one before it; rules that could not run are left out."));
  box.append(det);
}

async function loadChecks() {
  const btn = $("checks-load");
  btn.disabled = true; $("checks-msg").textContent = "Running checks...";
  const { status, data } = await getJson("/api/dashboard/checks", { check_group: $("checks-group").value });
  if (status === 200 && data.ok) {
    checksData = data;
    renderChecks();
    loadHistory();
  } else {
    checksData = null;
    $("checks-workflow").textContent = "";
    $("checks-table").replaceChildren(); $("checks-details").replaceChildren();
    $("checks-total").textContent = "";
    $("checks-msg").textContent = describeError(status, data);
  }
  btn.disabled = false;
}

/* Executive summary: built on the server from the same fixed tools; saved as a markdown file in the browser. */
async function downloadReport() {
  const btn = $("report-download");
  btn.disabled = true; $("report-msg").textContent = "Building summary (reads billing, inventory, monitoring and recommendations)...";
  const { status, data } = await getJson("/api/dashboard/report");
  if (status === 200 && data.ok) {
    const blob = new Blob([data.markdown], { type: "text/markdown;charset=utf-8" });
    const a = el("a");
    a.href = URL.createObjectURL(blob);
    a.download = `finops-summary-${new Date().toISOString().slice(0, 10)}.md`;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    $("report-msg").textContent = data.unavailable.length
      ? `Saved. Not available in this summary: ${data.unavailable.join(", ")}.`
      : "Saved.";
  } else {
    $("report-msg").textContent = describeError(status, data);
  }
  btn.disabled = false;
}

$("report-download").addEventListener("click", downloadReport);
$("checks-load").addEventListener("click", loadChecks);
$("checks-severity").addEventListener("change", renderChecks);
$("checks-status").addEventListener("change", renderChecks);

/* ---------- tabs ---------- */
// Only the tabs this user may open are rendered, so build the list from the page.
const TABS = [...document.querySelectorAll("nav.tabs button[data-tab]")].map((b) => b.dataset.tab);
const loaded = {};

function showTab(name) {
  if (!TABS.length) return;
  if (!TABS.includes(name)) name = TABS[0];
  TABS.forEach((t) => {
    $(`tab-${t}`).hidden = t !== name;
    const b = $(`tabbtn-${t}`);
    b.setAttribute("aria-selected", t === name ? "true" : "false");
    b.tabIndex = t === name ? 0 : -1;
  });
  hideTip();
  if (name === "overview" && !loaded.overview) loadOverview();
  if (name === "recs" && !loaded.recs) { loaded.recs = true; $("recs-load").click(); }
  if (name === "checks" && !loaded.checks) { loaded.checks = true; loadChecks(); }
  if (name === "resources" && !loaded.resources) { loaded.resources = true; loadInventory().then(loadResources); }
  if (name === "metrics" && !loaded.metrics) { loaded.metrics = true; loadMetrics(); }
  if (name === "connection" && !loaded.rules) { loaded.rules = true; loadRuleSettings(); }
}

document.querySelectorAll("nav.tabs button").forEach((b, i, all) => {
  b.addEventListener("click", () => showTab(b.dataset.tab));
  b.addEventListener("keydown", (e) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    const next = all[(i + step + all.length) % all.length];
    next.focus(); showTab(next.dataset.tab);
  });
});

/* ---------- helpers ---------- */
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

const nf = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money2 = (v, cur) => `${nf.format(v)} ${cur || ""}`.trim();
const signed = (v) => (v > 0 ? "+" : v < 0 ? "−" : "") + nf.format(Math.abs(v));

async function getJson(url, params) {
  const qs = new URLSearchParams(params).toString();
  const r = await fetch(qs ? `${url}?${qs}` : url, { credentials: "same-origin" });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  return { status: r.status, data };
}

/* One tooltip for every mark: the value leads, the label follows. Always built with textContent. */
const tip = $("tip");
function showTip(target, value, label) {
  tip.replaceChildren(el("strong", null, value), el("span", null, label));
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const x = Math.min(r.left + 12, window.innerWidth - tip.offsetWidth - 8);
  const below = r.bottom + 6 + tip.offsetHeight < window.innerHeight;
  tip.style.left = `${Math.max(8, x)}px`;
  tip.style.top = `${below ? r.bottom + 6 : r.top - tip.offsetHeight - 6}px`;
}
function hideTip() { tip.hidden = true; }
function attachTip(row, value, label) {
  row.tabIndex = 0;
  row.setAttribute("aria-label", `${label}: ${value}`);
  row.addEventListener("pointerenter", () => showTip(row, value, label));
  row.addEventListener("pointerleave", hideTip);
  row.addEventListener("focus", () => showTip(row, value, label));
  row.addEventListener("blur", hideTip);
}

function dataTable(headers, rows) {
  const det = el("details", "chart-table");
  det.append(el("summary", null, "Table view"));
  const t = el("table", "data-table");
  const head = el("tr");
  headers.forEach((h) => head.append(el("th", null, h)));
  t.append(head);
  rows.forEach((r) => {
    const tr = el("tr");
    r.forEach((c, i) => tr.append(el("td", i === 0 ? "" : "num", c)));
    t.append(tr);
  });
  det.append(t);
  return det;
}

function groupByCurrency(rows) {
  const m = new Map();
  rows.forEach((r) => { if (!m.has(r.currency)) m.set(r.currency, []); m.get(r.currency).push(r); });
  return m;
}

/* ---------- overview ---------- */
function tile(label, value, unit, detail, hero) {
  const t = el("div", hero ? "tile hero" : "tile");
  t.append(el("div", "k", label));
  const v = el("div", "v", value);
  if (unit) v.append(el("small", null, unit));
  t.append(v);
  if (detail) t.append(el("div", "d", detail));
  return t;
}

function renderKpis(spend, trend) {
  const box = $("kpis");
  box.replaceChildren();
  const shown = spend.rows.length;
  const scope = spend.truncated ? `top ${shown} ${spend.group_by}s only` : `all ${shown} ${spend.group_by}s`;
  const totals = spend.totals || [];
  totals.forEach((t, i) => {
    box.append(tile(`Net cost (${scope})`, nf.format(t.net), t.currency,
      `Gross ${money2(t.gross, t.currency)}, credits ${money2(t.credits, t.currency)}`, i === 0));
  });
  const top = spend.rows[0];
  if (top) {
    const total = totals.find((t) => t.currency === top.currency);
    const share = total && total.net > 0 ? ` (${((top.net_cost / total.net) * 100).toFixed(0)}% of shown)` : "";
    box.append(tile(`Largest ${spend.group_by}`, top.group_key, "", `${money2(top.net_cost, top.currency)}${share}`));
  }
  if (trend) {
    const up = trend.rows.filter((r) => r.change > 0)[0];
    if (up) {
      box.append(tile("Biggest increase", up.group_key, "",
        `▲ ${signed(up.change)} ${up.currency}` + (up.change_pct == null ? " (new)" : ` (${signed(up.change_pct)}%)`)));
    }
    (trend.totals || []).forEach((t) => {
      box.append(tile("Change vs previous period", signed(t.change), t.currency,
        `${money2(t.current, t.currency)} now vs ${money2(t.previous, t.currency)} before (shown rows)`));
    });
  }
}

function renderSpendChart(spend) {
  const box = $("chart-spend");
  box.replaceChildren();
  if (!spend.rows.length) { box.append(el("div", "hint", "No cost rows for this period.")); return; }
  const multi = groupByCurrency(spend.rows);
  multi.forEach((rows, cur) => {
    if (multi.size > 1) box.append(el("div", "cur-title", cur));
    const total = rows.reduce((a, r) => a + r.net_cost, 0);
    const max = Math.max(...rows.map((r) => r.net_cost), 0) || 1;
    const bars = el("div", "bars");
    rows.forEach((r) => {
      const row = el("div", "brow");
      row.append(el("div", "name", r.group_key));
      row.lastChild.title = r.group_key;
      const track = el("div", "track");
      const bar = el("div", "bar");
      bar.style.width = `${Math.max(0, (r.net_cost / max) * 100)}%`;
      track.append(bar);
      row.append(track);
      const pct = total > 0 ? ` ${((r.net_cost / total) * 100).toFixed(0)}%` : "";
      const val = el("div", "val", money2(r.net_cost, cur));
      val.append(el("span", "pct", pct));
      row.append(val);
      attachTip(row, money2(r.net_cost, cur), `${r.group_key}: gross ${money2(r.gross_cost, cur)}, credits ${money2(r.credits, cur)}`);
      bars.append(row);
    });
    box.append(bars);
  });
  box.append(dataTable(
    [spend.group_by, "Currency", "Gross", "Credits", "Net"],
    spend.rows.map((r) => [r.group_key, r.currency, nf.format(r.gross_cost), nf.format(r.credits), nf.format(r.net_cost)]),
  ));
  const r = spend.time_range;
  box.append(el("div", "hint", `${spend.data_source}; ${r.start} to ${r.end} (end exclusive)${spend.truncated ? "; more groups exist than shown" : ""}`));
}

function renderTrendChart(trend) {
  const box = $("chart-trend");
  box.replaceChildren();
  if (!trend.rows.length) { box.append(el("div", "hint", "No change data for this window.")); return; }
  const legend = el("div", "legend");
  const up = el("span"); const upKey = el("i"); upKey.style.background = "var(--up)";
  up.append(upKey, "▲ Cost increased");
  const dn = el("span"); const dnKey = el("i"); dnKey.style.background = "var(--down)";
  dn.append(dnKey, "▼ Cost decreased");
  legend.append(up, dn);
  box.append(legend);
  const multi = groupByCurrency(trend.rows);
  multi.forEach((rows, cur) => {
    if (multi.size > 1) box.append(el("div", "cur-title", cur));
    const max = Math.max(...rows.map((r) => Math.abs(r.change)), 0) || 1;
    const bars = el("div", "bars");
    rows.forEach((r) => {
      const row = el("div", "brow");
      const arrow = r.change > 0 ? "▲ " : r.change < 0 ? "▼ " : "";
      row.append(el("div", "name", `${arrow}${r.group_key}`));
      row.lastChild.title = r.group_key;
      const track = el("div", "track div");
      const bar = el("div", r.change > 0 ? "bar up" : "bar down");
      bar.style.width = `${(Math.abs(r.change) / max) * 50}%`;
      track.append(bar);
      row.append(track);
      const pct = r.change_pct == null ? " new" : ` ${signed(r.change_pct)}%`;
      const val = el("div", "val", `${signed(r.change)} ${cur}`);
      val.append(el("span", "pct", pct));
      row.append(val);
      attachTip(row, `${signed(r.change)} ${cur}${pct}`,
        `${r.group_key}: ${money2(r.current_cost, cur)} now vs ${money2(r.previous_cost, cur)} before`);
      bars.append(row);
    });
    box.append(bars);
  });
  box.append(dataTable(
    [trend.group_by, "Currency", "Current", "Previous", "Change", "Change %"],
    trend.rows.map((r) => [r.group_key, r.currency, nf.format(r.current_cost), nf.format(r.previous_cost),
      signed(r.change), r.change_pct == null ? "new" : `${signed(r.change_pct)}%`]),
  ));
  const c = trend.current_range, p = trend.previous_range;
  box.append(el("div", "hint", `${trend.data_source}; current ${c.start} to ${c.end}, previous ${p.start} to ${p.end} (end exclusive)`));
}

function failureText(status, data) {
  return data && data.ok === false && data.message ? data.message : describeError(status, data);
}

const BUDGET_LABELS = { ok: "Within budget", at_risk: "At risk", over: "Over budget", exceeded: "Budget exceeded", no_data: "No data" };

function renderForecast({ status, data }) {
  const box = $("forecast-body");
  box.replaceChildren();
  if (status !== 200 || !data.ok) { box.append(el("div", "hint", failureText(status, data))); return; }
  data.rows.forEach((r) => {
    box.append(el("div", null, r.summary));
  });
  (data.budgets || []).forEach((b) => {
    const line = el("div", "budget-line");
    line.append(el("span", `bud bud-${b.status}`, BUDGET_LABELS[b.status] || b.status), " ", b.summary);
    box.append(line);
  });
  if (!(data.budgets || []).length) box.append(el("div", "hint", "No monthly budget is set. An administrator can set one on the Connection tab."));
  const det = el("details", "chart-table");
  det.append(el("summary", null, "How this is calculated"));
  data.assumptions.forEach((a) => det.append(el("div", "hint", a)));
  box.append(det);
  box.append(el("div", "hint", `A straight-line projection, not a prediction. Source: ${data.data_source}`));
}

async function loadOverview() {
  const body = $("ov-body"), msg = $("ov-msg");
  body.classList.add("loading");
  msg.textContent = "Loading...";
  const [spendRes, trendRes, forecastRes] = await Promise.all([
    getJson("/api/dashboard/spend", { period: $("f-period").value, group_by: $("f-group").value, n: 10 }),
    getJson("/api/dashboard/trend", { window: $("f-window").value, group_by: $("f-group").value }),
    getJson("/api/dashboard/forecast"),
  ]);
  body.classList.remove("loading");
  const spendOk = spendRes.status === 200 && spendRes.data.ok;
  const trendOk = trendRes.status === 200 && trendRes.data.ok;
  if (!spendOk && !trendOk) {
    $("kpis").replaceChildren(); $("chart-spend").replaceChildren(); $("chart-trend").replaceChildren();
    msg.textContent = failureText(spendRes.status, spendRes.data);
    if (spendRes.status === 409) msg.textContent += " Open the Connection tab.";
    return;
  }
  loaded.overview = true;
  if (spendOk) { renderKpis(spendRes.data, trendOk ? trendRes.data : null); renderSpendChart(spendRes.data); }
  else { $("kpis").replaceChildren(); $("chart-spend").replaceChildren(el("div", "hint", failureText(spendRes.status, spendRes.data))); }
  renderForecast(forecastRes);
  if (trendOk) renderTrendChart(trendRes.data);
  else { $("chart-trend").replaceChildren(el("div", "hint", failureText(trendRes.status, trendRes.data))); }
  msg.textContent = "";
}

["f-period", "f-group", "f-window"].forEach((id) => $(id).addEventListener("change", loadOverview));
$("ov-refresh").addEventListener("click", loadOverview);

/* ---------- resources ---------- */
async function loadResources() {
  const msg = $("res-msg"), box = $("res-table");
  box.classList.add("loading"); msg.textContent = "Loading...";
  const params = { asset_type: $("res-type").value };
  const k = $("res-label-key").value.trim(), v = $("res-label-value").value.trim();
  if (k) params.label_key = k;
  if (v) params.label_value = v;
  const { status, data } = await getJson("/api/dashboard/resources", params);
  box.classList.remove("loading");
  box.replaceChildren();
  $("res-count").textContent = "";
  if (status !== 200 || !data.ok) { msg.textContent = failureText(status, data); return; }
  $("res-count").textContent = `${data.resources.length}${data.truncated ? "+" : ""}`;
  if (!data.resources.length) { msg.textContent = "No resources of this type were found."; return; }
  const t = el("table", "data-table");
  const head = el("tr");
  ["Name", "Location", "State", "Labels"].forEach((h) => head.append(el("th", null, h)));
  t.append(head);
  data.resources.forEach((r) => {
    const tr = el("tr");
    tr.append(el("td", null, r.display_name || r.name.split("/").pop()));
    tr.append(el("td", null, r.location));
    tr.append(el("td", null, r.state));
    tr.append(el("td", null, Object.entries(r.labels || {}).map(([a, b]) => `${a}=${b}`).join(", ")));
    t.append(tr);
  });
  box.append(t);
  msg.textContent = `${data.data_source}${data.truncated ? "; more results exist than shown" : ""}`;
}

$("res-load").addEventListener("click", loadResources);
$("res-type").addEventListener("change", loadResources);

/* ---------- inventory (all resources) ---------- */
let inventory = null;
const shortType = (t) => t.replace(".googleapis.com/", " / ");

const INV_PAGE_SIZE = 25;
let invPage = 0;

// Asset types the one-type search below knows by key (all confirmed asset type strings).
const TYPE_KEYS = {
  "compute.googleapis.com/Instance": "compute_instance",
  "compute.googleapis.com/Disk": "compute_disk",
  "compute.googleapis.com/Address": "compute_address",
  "storage.googleapis.com/Bucket": "storage_bucket",
  "bigquery.googleapis.com/Dataset": "bigquery_dataset",
  "sqladmin.googleapis.com/Instance": "cloudsql_instance",
  "container.googleapis.com/Cluster": "gke_cluster",
  "run.googleapis.com/Service": "cloud_run_service",
  "cloudfunctions.googleapis.com/Function": "cloud_function",
  "cloudfunctions.googleapis.com/CloudFunction": "cloud_function_v1",
};

function setInventoryType(assetType) {
  $("inv-type").value = assetType;
  invPage = 0;
  syncActiveBar();
  renderInventoryTable();
}

function syncActiveBar() {
  const current = $("inv-type").value;
  document.querySelectorAll("#inv-types .brow").forEach((row) => {
    row.classList.toggle("active", current !== "" && row.dataset.type === current);
  });
}

function renderInventoryTypes(inv) {
  const box = $("inv-types");
  box.replaceChildren();

  // The type selector lists EVERY type with its count (the bars below show the biggest 12).
  const select = $("inv-type");
  const previous = select.value;
  select.replaceChildren(new Option(`All types (${inv.total})`, ""));
  inv.by_type.forEach((t) => select.append(new Option(`${shortType(t.asset_type)} (${t.count})`, t.asset_type)));
  select.value = inv.by_type.some((t) => t.asset_type === previous) ? previous : "";

  if (!inv.by_type.length) return;
  const shown = inv.by_type.slice(0, 12);
  const max = Math.max(...shown.map((t) => t.count), 1);
  const bars = el("div", "bars");
  bars.append(el("div", "hint", "Click a bar to show only that type."));
  shown.forEach((t) => {
    const row = el("div", "brow");
    row.dataset.type = t.asset_type;
    row.append(el("div", "name", shortType(t.asset_type)));
    row.lastChild.title = t.asset_type;
    const track = el("div", "track");
    const bar = el("div", "bar");
    bar.style.width = `${(t.count / max) * 100}%`;
    track.append(bar);
    row.append(track, el("div", "val", String(t.count)));
    attachTip(row, String(t.count), t.asset_type);
    row.setAttribute("role", "button");
    const choose = () => setInventoryType($("inv-type").value === t.asset_type ? "" : t.asset_type);
    row.addEventListener("click", choose);
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(); } });
    bars.append(row);
  });
  box.append(bars);
  box.append(dataTable(["Asset type", "Count"], inv.by_type.map((t) => [t.asset_type, String(t.count)])));
  syncActiveBar();
}

const labelPairs = (r) => Object.entries(r.labels || {}).map(([a, b]) => `${a}=${b}`);

function inventoryRows() {
  if (!inventory) return [];
  const type = $("inv-type").value;
  const q = $("inv-filter").value.trim().toLowerCase();
  return inventory.resources.filter((r) =>
    (!type || r.asset_type === type) &&
    (!q || [r.display_name, r.name, r.asset_type, r.location, labelPairs(r).join(", ")].some((v) => (v || "").toLowerCase().includes(q))));
}

// Long names (image digests, key IDs) are cut with an ellipsis; the full resource name is in the tooltip.
function clipCell(text, full) {
  const td = el("td", "clip", text);
  td.title = full || text;
  return td;
}

function labelCell(r) {
  const td = el("td", "labels");
  const pairs = labelPairs(r);
  pairs.slice(0, 3).forEach((p) => { const tag = el("span", "tag", p); tag.title = p; td.append(tag); });
  if (pairs.length > 3) { const more = el("span", "tag more", `+${pairs.length - 3}`); more.title = pairs.join("\n"); td.append(more); }
  return td;
}

function renderInventoryTable() {
  const box = $("inv-table"), pager = $("inv-pager");
  box.replaceChildren(); pager.replaceChildren();
  if (!inventory) return;
  const rows = inventoryRows();
  if (!rows.length) { box.append(el("div", "hint", "No resources match the filter.")); return; }
  const pages = Math.ceil(rows.length / INV_PAGE_SIZE);
  invPage = Math.min(invPage, pages - 1);
  const start = invPage * INV_PAGE_SIZE, end = Math.min(start + INV_PAGE_SIZE, rows.length);

  const t = el("table", "data-table");
  const head = el("tr");
  ["Name", "Type", "Location", "State", "Labels"].forEach((h) => head.append(el("th", null, h)));
  t.append(head);
  rows.slice(start, end).forEach((r) => {
    const tr = el("tr");
    tr.append(clipCell(r.display_name || r.name.split("/").pop(), r.name));
    tr.append(el("td", null, shortType(r.asset_type)));
    tr.append(el("td", null, r.location));
    tr.append(el("td", null, r.state));
    tr.append(labelCell(r));
    t.append(tr);
  });
  box.append(t);

  const prev = el("button", null, "Previous"), next = el("button", null, "Next");
  prev.disabled = invPage === 0;
  next.disabled = invPage >= pages - 1;
  prev.addEventListener("click", () => { invPage--; renderInventoryTable(); });
  next.addEventListener("click", () => { invPage++; renderInventoryTable(); });
  pager.append(prev, el("span", "hint", `${start + 1}–${end} of ${rows.length}  (page ${invPage + 1} of ${pages})`), next);
}

async function loadInventory() {
  const msg = $("inv-msg"), body = $("inv-table");
  body.classList.add("loading"); msg.textContent = "Loading...";
  const { status, data } = await getJson("/api/dashboard/inventory", {});
  body.classList.remove("loading");
  if (status !== 200 || !data.ok) {
    inventory = null;
    $("inv-count").textContent = ""; $("inv-types").replaceChildren(); body.replaceChildren();
    msg.textContent = failureText(status, data);
    return;
  }
  inventory = data;
  invPage = 0;
  $("inv-count").textContent = `${data.total}${data.truncated ? "+" : ""}`;
  msg.textContent = `${data.data_source}${data.truncated ? "; more resources exist than shown, counts cover only the first " + data.total : ""}`;
  renderInventoryTypes(data);
  renderInventoryTable();
  // Point the one-type search at the most common type it supports that this project actually has.
  const known = data.by_type.find((t) => TYPE_KEYS[t.asset_type]);
  if (known) $("res-type").value = TYPE_KEYS[known.asset_type];
}

$("inv-load").addEventListener("click", loadInventory);
$("inv-filter").addEventListener("input", () => { invPage = 0; renderInventoryTable(); });
$("inv-type").addEventListener("change", () => { invPage = 0; syncActiveBar(); renderInventoryTable(); });
$("inv-clear").addEventListener("click", () => { $("inv-filter").value = ""; setInventoryType(""); });

/* ---------- metrics ---------- */
function fmtBytes(v) {
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  let i = 0, n = v;
  while (Math.abs(n) >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${i === 0 ? n.toFixed(0) : n.toFixed(2)} ${units[i]}`;
}
const fmtMetric = (v, unit) => (unit === "bytes" ? fmtBytes(v) : `${(v * 100).toFixed(1)}%`);

function renderMetrics(data) {
  const box = $("m-body");
  box.replaceChildren();
  if (!data.resources.length) {
    box.append(el("div", "hint", "Cloud Monitoring returned no data for this metric. The project may have no such resources, or they have not reported yet."));
    return;
  }
  const isBytes = data.unit === "bytes";
  const top = Math.max(...data.resources.map((r) => (isBytes ? r.average : Math.min(r.peak, 1))), isBytes ? 1 : 0.01);
  const bars = el("div", "bars");
  data.resources.forEach((r) => {
    const row = el("div", "brow wide");
    row.append(el("div", "name", r.name));
    row.lastChild.title = r.name;
    const track = el("div", "track");
    const bar = el("div", "bar");
    bar.style.width = `${Math.min(100, (Math.max(r.average, 0) / top) * 100)}%`;
    track.append(bar);
    row.append(track);
    const val = el("div", "val", fmtMetric(r.average, data.unit));
    val.append(el("span", "pct", ` peak ${fmtMetric(r.peak, data.unit)}`));
    row.append(val);
    const labels = Object.entries(r.labels).map(([k, v]) => `${k}=${v}`).join(", ");
    attachTip(row, `${fmtMetric(r.average, data.unit)} average, ${fmtMetric(r.peak, data.unit)} peak`,
      `${r.name} (${r.days_with_data} days with data) ${labels}`);
    bars.append(row);
  });
  box.append(bars);
  box.append(dataTable(
    ["Resource", "Average", "Peak", "Days with data"],
    data.resources.map((r) => [r.name, fmtMetric(r.average, data.unit), fmtMetric(r.peak, data.unit), String(r.days_with_data)]),
  ));
  const tr = data.time_range;
  $("m-msg").textContent = `${data.description}: ${data.data_source}; ${tr.start} to ${tr.end} (end exclusive)${data.truncated ? "; more resources exist than shown" : ""}`;
}

async function loadMetrics() {
  const msg = $("m-msg"), body = $("m-body");
  body.classList.add("loading"); msg.textContent = "Loading...";
  const { status, data } = await getJson("/api/dashboard/metrics", { metric: $("m-metric").value, days: $("m-days").value });
  body.classList.remove("loading");
  if (status !== 200 || !data.ok) { body.replaceChildren(); msg.textContent = failureText(status, data); return; }
  msg.textContent = "";
  renderMetrics(data);
}

$("m-load").addEventListener("click", loadMetrics);
$("m-metric").addEventListener("change", loadMetrics);
$("m-days").addEventListener("change", loadMetrics);

/* ---------- start ---------- */
document.addEventListener("scroll", hideTip, true);
showTab(document.body.dataset.start);


/* ---------- per-project rule settings (Connection tab) ---------- */
const RULE_LABELS = {
  required_labels: "Required labels",
  util_days: "Days of CPU history (1 to 14)",
  idle_avg_cpu: "Idle: average CPU below (0 to 1)",
  idle_peak_cpu: "Idle: peak CPU below (0 to 1)",
  unlabeled_spend_pct: "Unlabeled spend share, % or more",
  spike_pct: "Spend rise, % or more",
  concentration_pct: "One service's share of spend, % or more",
  credits_pct: "Credits as share of gross spend, % or more",
  anomaly_score: "Daily cost anomaly: spreads above typical day (1 to 100)",
  min_amount: "Minimum amount to flag (billing currency)",
};

function renderRuleFields(fields) {
  const box = $("rules-fields");
  box.replaceChildren();
  fields.forEach((f) => {
    const wrap = el("div");
    const id = `rule-${f.key}`;
    const label = el("label", null, RULE_LABELS[f.key] || f.key);
    label.htmlFor = id;
    const input = el("input");
    input.id = id;
    input.dataset.key = f.key;
    input.autocomplete = "off";
    const show = (v) => (Array.isArray(v) ? v.join(", ") : String(v));
    input.placeholder = show(f.default);
    if (f.overridden) input.value = show(f.value);
    wrap.append(label, input);
    box.append(wrap);
  });
}

async function loadRuleSettings() {
  loadBudgets();
  const r = await fetch("/api/rule-settings", { credentials: "same-origin" });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (r.status === 200 && data.ok) { renderRuleFields(data.fields); $("rules-msg").textContent = ""; }
  else $("rules-msg").textContent = describeError(r.status, data);
}

/* ---------- monthly budgets (Connection tab): compared with the month-end forecast ---------- */
const MAX_BUDGET_ROWS = 5;

function renderBudgetRows(budgets) {
  const box = $("budget-rows");
  box.replaceChildren();
  const rows = budgets.slice(0, MAX_BUDGET_ROWS).map((b) => ({ currency: b.currency, amount: String(b.amount) }));
  while (rows.length < Math.min(MAX_BUDGET_ROWS, budgets.length + 1)) rows.push({ currency: "", amount: "" });
  rows.forEach((r) => {
    const wrap = el("div", "budget-row");
    const cur = el("input"); cur.maxLength = 3; cur.placeholder = "USD"; cur.value = r.currency;
    cur.setAttribute("aria-label", "Budget currency (3 letters)"); cur.dataset.field = "currency";
    const amt = el("input"); amt.type = "number"; amt.min = "0"; amt.step = "0.01"; amt.placeholder = "Monthly budget"; amt.value = r.amount;
    amt.setAttribute("aria-label", "Monthly budget amount"); amt.dataset.field = "amount";
    wrap.append(cur, amt);
    box.append(wrap);
  });
}

async function loadBudgets() {
  const { status, data } = await getJson("/api/budgets");
  if (status === 200 && data.ok) { renderBudgetRows(data.budgets); $("budget-msg").textContent = ""; }
  else $("budget-msg").textContent = describeError(status, data);
}

async function saveBudgets() {
  const budgets = [];
  for (const row of $("budget-rows").querySelectorAll(".budget-row")) {
    const currency = row.querySelector("[data-field=currency]").value.trim();
    const amount = row.querySelector("[data-field=amount]").value.trim();
    if (!currency && !amount) continue;
    budgets.push({ currency, amount: amount === "" ? null : Number(amount) });
  }
  const r = await fetch("/api/budgets", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify({ budgets }),
  });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (r.status === 200 && data.ok) {
    renderBudgetRows(data.budgets);
    $("budget-msg").textContent = data.budgets.length ? "Saved. The forecast card and the scheduled notification use it." : "All budgets removed.";
    loaded.overview = false;
  } else {
    $("budget-msg").textContent = describeError(r.status, data);
  }
}

$("budget-save").addEventListener("click", saveBudgets);

async function saveRuleSettings(reset) {
  const overrides = {};
  if (!reset) {
    for (const input of $("rules-fields").querySelectorAll("input")) {
      const text = input.value.trim();
      if (!text) continue;
      overrides[input.dataset.key] = input.dataset.key === "required_labels"
        ? text.split(",").map((x) => x.trim()).filter(Boolean)
        : Number(text);
    }
  }
  const r = await fetch("/api/rule-settings", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify({ overrides }),
  });
  let data = {};
  try { data = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (r.status === 200 && data.ok) {
    renderRuleFields(data.fields);
    $("rules-msg").textContent = reset ? "Using deployment defaults." : "Saved. The next checks run uses these settings.";
    loaded.checks = false;
  } else {
    $("rules-msg").textContent = describeError(r.status, data);
  }
}

$("rules-save").addEventListener("click", () => saveRuleSettings(false));
$("rules-reset").addEventListener("click", () => saveRuleSettings(true));
