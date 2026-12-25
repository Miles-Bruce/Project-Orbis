"use strict";
// Everything an agent or a file may have written reaches the page through el(), which inserts text, never markup.
const $ = (id) => document.getElementById(id);
const main = $("main");
const KEY = "orbis-key";
let key = null, task = null, chosen = null, view = null, tasksShown = "", timer = 0, turn = 0, late = 0, said = "", starting = false;

function el(tag, more, ...inside) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(more || {})) {
    if (name === "click") node.addEventListener("click", value);
    else if (value !== null && value !== undefined) node.setAttribute(name, value);
  }
  node.append(...inside.filter((x) => x !== null && x !== undefined && x !== ""));
  return node;
}
function shape(tag, more) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(more)) node.setAttribute(name, value);
  return node;
}
const number = (n) => Number(n || 0).toLocaleString("en-US");
const when = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const toneClass = (tone) => (tone === "good" || tone === "bad" ? tone : "");
function duration(s) {
  s = Math.max(0, Math.round(s));
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor(s / 60) % 60} min`;
}
function notice(text) { $("notice").textContent = text; $("notice").hidden = !text; }

async function ask(path, method = "GET", use = key, content = undefined) {
  const answer = await fetch(path, { method, headers: { Authorization: `Bearer ${use}` }, body: content === undefined ? undefined : JSON.stringify(content) });
  const body = await answer.json();
  if (!answer.ok) throw Object.assign(new Error(body.error || "refused"), { status: answer.status });
  return body;
}

// The start code stands after "#" in the address, is taken out at once, and is traded for the key.
async function enter() {
  const code = location.hash.slice(1);
  if (code.length >= 32) {
    history.replaceState(null, "", "/");
    try {
      const got = await ask("/api/enter", "POST", code);
      key = got.key;
      if (got.task) history.replaceState(null, "", `/#${got.task}`);
      try { sessionStorage.setItem(KEY, key); } catch { /* then a reload needs a new link */ }
      return true;
    } catch (error) { if (!error.status) throw error; }
  }
  try { key = sessionStorage.getItem(KEY); } catch { key = null; }
  return Boolean(key);
}

const EXPIRED = "This page isn't connected to ORBIS. Press Enter in the terminal where orbis open runs, or run orbis open again.";
function schedule(ms) { clearTimeout(timer); timer = setTimeout(refresh, ms); }
async function refresh() {
  const mine = ++turn;
  if (starting) return; // the form stays as it is while someone fills it in
  let wait = 3000;
  try {
    if (task) {
      const seen = view && view.id === task ? `?seen=${view.version}` : "";
      const next = await ask(`/api/tasks/${task}${seen}`);
      if (mine !== turn) return;
      if (next.starting) { schedule(300); return; }
      if (!next.same) {
        view = next;
        late = Date.now() / 1000 - next.now;
        drawTask();
      }
      wait = view.finished ? 5000 : 1000;
      drawClock();
    } else {
      const { tasks } = await ask("/api/tasks");
      if (mine !== turn) return;
      const text = JSON.stringify(tasks);
      if (text !== tasksShown) { tasksShown = text; drawTasks(tasks); }
    }
    notice(said);
  } catch (error) {
    if (mine !== turn) return;
    if (error.status === 401) { notice(EXPIRED); return; }
    if (error.status === 404) { open(null); said = error.message; return; }
    notice("ORBIS doesn't answer. If you closed it, run orbis open again.");
  }
  schedule(document.hidden ? 15000 : wait);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && key) refresh(); });

function open(id) {
  moved = Boolean(document.activeElement && document.activeElement !== document.body);
  starting = false; task = id; chosen = null; view = null; tasksShown = ""; said = "";
  history.replaceState(null, "", id ? `/#${id}` : "/");
  refresh();
}
$("home").addEventListener("click", () => { if (key) open(null); });

// After a redraw the keyboard stays where it was. After a change of view it goes on at the new heading.
let moved = false;
function settle(focus) {
  if (focus) for (const b of main.querySelectorAll("[data-key]")) if (b.dataset.key === focus) b.focus({ preventScroll: true });
  const heading = main.querySelector("h1");
  if (!moved || !heading) return;
  moved = false;
  heading.setAttribute("tabindex", "-1");
  heading.focus({ preventScroll: true });
}

function drawTasks(tasks) {
  const focus = document.activeElement && document.activeElement.dataset.key;
  document.title = "ORBIS";
  const rows = tasks.map((t) => el("li", null, el("button", { type: "button", "data-key": `task:${t.id}`, click: () => open(t.id) },
    el("i", { class: `dot t-${t.tone}` }),
    el("span", { class: "what" }, el("b", null, t.objective || t.name || t.id), el("span", { class: "soft" }, `${t.name || t.id}, first agent ${t.agent || "unknown"}`)),
    el("span", { class: "end" }, el("b", { class: toneClass(t.tone) }, t.state), el("span", { class: "soft" }, when(t.started))))));
  const count = (tones) => tasks.filter((t) => tones.includes(t.tone)).length;
  const sums = [[count(["ask"]), "waiting for you"], [count(["work", "wait"]), "working"], [count(["good"]), "done"], [count(["bad"]), "need a look"]];
  main.replaceChildren(
    el("section", { class: "hero" }, orbits(),
      el("h1", null, "Your tasks"),
      el("p", null, tasks.length ? "Tasks that you start in a terminal appear here too." : "Give an agent a job, watch it work, and let ORBIS check the result."),
      tasks.length ? el("ul", { class: "sums" }, ...sums.filter(([n]) => n).map(([n, what]) => el("li", null, el("b", null, number(n)), ` ${what}`))) : "",
      el("button", { type: "button", class: "plain main", "data-key": "new", click: openStart }, "Start a task")),
    rows.length ? el("ul", { class: "tasks" }, ...rows)
      : el("div", { class: "box empty" }, el("h2", null, "No tasks yet"), el("p", null, "Press Start a task. Or run this in a terminal to see a small team work, free and offline:"), el("pre", null, "orbis demo")));
  settle(focus);
}

// Only a picture: a planet with its agents.
function orbits() {
  const svg = shape("svg", { viewBox: "0 0 420 300", "aria-hidden": "true" });
  for (const [rx, ry] of [[205, 118], [150, 82], [96, 48]]) svg.append(shape("ellipse", { cx: 210, cy: 150, rx, ry, class: "ring" }));
  svg.append(shape("circle", { cx: 210, cy: 150, r: 34, class: "sun" }), shape("path", { d: "M233 125A34 34 0 1 1 187 175A44 44 0 0 0 233 125Z", class: "shade" }));
  for (const [cx, cy, r, tone] of [[74, 62, 15, "sky"], [352, 107, 11, "gold"], [138, 189, 9, "mint"], [327, 247, 18, "coral"], [262, 110, 6, "sky"]]) {
    svg.append(shape("circle", { cx, cy, r, class: tone }), shape("circle", { cx: cx - r * 0.3, cy: cy - r * 0.3, r: r * 0.35, class: "glint" }));
  }
  return svg;
}

function meter(label, used, most, show = number) {
  const line = el("label", null, `${label}: `, el("b", null, show(used)), most ? ` of ${show(most)}` : "");
  if (most) { const bar = el("progress", { max: most }); bar.value = Math.min(used, most); line.append(bar); }
  return line;
}

function drawTask() {
  const v = view, focus = document.activeElement && document.activeElement.dataset.key;
  const openDetails = [...main.querySelectorAll("details[open]")].map((d) => d.dataset.key);
  const logTop = $("log") ? $("log").scrollTop : 0;
  const changes = main.querySelector(".changes");
  if (!v.agents.some((a) => a.id === chosen)) chosen = null;
  const now = v.agents.find((a) => a.tone === "ask") || v.agents.find((a) => a.tone === "work" && !a.root) || v.agents[0];
  const agent = v.agents.find((a) => a.id === chosen) || now;
  document.title = `${v.state}: ${v.name || "task"}`;
  const team = v.agents.length < 2 ? "" : el("section", { class: "box below" }, el("h2", null, `All ${v.agents.length} agents`),
    el("ul", { class: "agents" }, ...v.agents.map((a) => el("li", null, pick(a, agent, "list", el("span", null, label(a)), el("span", { class: toneClass(a.tone) }, a.state), el("span", { class: "soft" }, `${number(a.tokens)} tokens`))))));
  const files = changes && changes.dataset.task === v.id && changes.dataset.version === v.version ? changes : changesBox(v);
  main.replaceChildren(
    el("div", { class: "top" },
      el("div", null, el("h1", null, v.objective.length > 160 ? `${v.objective.slice(0, 157)}...` : v.objective || v.name || v.id),
        el("p", { class: "soft" }, el("span", { id: "clock" }), ` Model: ${v.model}.`), stopBox(v)),
      el("div", { class: "meters" }, meter("Tokens", v.used.tokens, v.limits.tokens), meter("Model turns", v.used.turns, v.limits.turns),
        v.used.cost > 0 ? meter("Cost, at most", v.used.cost, v.limits.cost, (n) => `$${Number(n).toFixed(4)}`) : null)),
    ...v.questions.map((q) => questionBox(v, q)),
    el("div", { class: "cols" }, el("div", null, map(v, agent), team, files), el("div", { class: "side" }, stateBox(v), agentBox(v, agent),
      el("section", { class: "box" }, el("h2", null, "What happened"),
        el("ul", { id: "log", tabindex: "0", "aria-label": "What happened, newest first" }, ...[...v.log].reverse().map((l) => el("li", null, el("span", { class: "soft" }, `${clock(l.at)} `), el("b", null, l.who), ` ${l.text}`)))))));
  for (const d of main.querySelectorAll("details")) if (openDetails.includes(d.dataset.key)) d.open = true;
  $("log").scrollTop = logTop;
  settle(focus);
  drawClock();
}
function drawClock() {
  if (!view || !$("clock")) return;
  const end = view.finished || (view.tone === "bad" ? null : Date.now() / 1000 - late);
  $("clock").textContent = end ? `Started ${when(view.started)}, ${view.finished ? "took" : "running for"} ${duration(end - view.started)}.` : `Started ${when(view.started)}.`;
}
const label = (a) => (a.piece ? `${a.piece} (${a.name})` : a.name);
function pick(a, agent, where, ...inside) {
  return el("button", { type: "button", "data-key": `${where}:${a.id}`, "aria-pressed": String(a === agent), click: () => { chosen = a.id; drawTask(); } }, ...inside);
}

function stateBox(v) {
  const asks = v.agents.find((a) => a.tone === "ask" && !v.questions.some((q) => q.run === a.id));
  if (v.stopping) return el("section", { class: "box" }, el("h2", null, "Stopping"), el("p", null, "It stops before its next step. What it has written so far stays in its own folder."));
  if (asks) return el("section", { class: "box ask" }, el("h2", null, `${label(asks)} asks you something`), el("p", null, "Please answer in the terminal where you started this task."));
  const first = v.agents[0], checks = first ? first.checks : [];
  const box = el("section", { class: `box state-${v.tone}` }, el("h2", { class: toneClass(v.tone) }, v.state));
  if (v.finished && checks.length) box.append(el("p", null, `ORBIS checked the result itself: ${checks.filter((c) => c.passed).length} of ${checks.length} checks passed.`));
  if (v.why && v.tone !== "good") box.append(el("p", { class: "text" }, v.why));
  if (v.questions.length) box.append(el("p", null, "Your answer is needed, at the top of this page."));
  if (v.tone === "work") box.append(el("p", null, "Nothing needs you now."));
  if (v.problems.length) box.append(el("p", { class: "bad" }, "The record of this task was changed after it was written:"), el("ul", null, ...v.problems.map((p) => el("li", null, p))));
  else if (v.finished) box.append(el("p", { class: "soft" }, "The record of this task is intact."));
  if (v.finished && v.tone === "bad") box.append(el("button", { type: "button", class: "plain", "data-key": "again", click: openStart }, "Start another try"));
  return box;
}

// A question's box is drawn once and kept, so that a button never moves to another question.
const drawn = new Map();
const TITLES = { create_team: "Start this team?", run_python: "Run this program?" };
function questionBox(v, q) {
  for (const id of drawn.keys()) if (!v.questions.some((x) => x.id === id)) drawn.delete(id);
  if (drawn.has(q.id)) return drawn.get(q.id);
  const reply = async (yes) => {
    buttons.forEach((b) => { b.disabled = true; });
    try { await ask(`/api/questions/${q.id}`, "POST", key, { yes }); said = ""; }
    catch (error) { said = error.status ? error.message : "ORBIS didn't get your answer."; }
    refresh();
  };
  const buttons = [
    el("button", { type: "button", class: "plain", "data-key": `yes:${q.id}`, click: () => reply(true) }, "Yes, allow this once"),
    el("button", { type: "button", class: "plain", "data-key": `no:${q.id}`, click: () => reply(false) }, "No"),
  ];
  // Nobody has read it in the first second: a click that lands here now was meant for something else.
  buttons.forEach((b) => { b.disabled = true; });
  setTimeout(() => buttons.forEach((b) => { b.disabled = false; }), 1000);
  const known = Object.hasOwn(TITLES, q.tool) && q.source === "built-in tool";
  const box = el("section", { class: "box ask question", "aria-label": "A question for you" },
    el("h2", null, known ? TITLES[q.tool] : `Allow one call of ${q.tool}?`),
    el("p", null, `${q.agent} asks. ${known ? "" : `The tool comes from: ${q.source}. `}Risk: ${q.risk}. Without an answer by ${clock(q.until)}, it counts as no.`),
    el("p", null, el("b", null, "What it wants to do. The agent wrote this, so read it to the end:")),
    el("pre", null, [q.tool === "create_team" && known ? "" : q.arguments, ...q.details].filter(Boolean).join("\n")),
    el("div", { class: "row" }, ...buttons));
  drawn.set(q.id, box);
  return box;
}

let sure = "";
function stopBox(v) {
  if (!v.can_stop) return "";
  if (sure !== v.id) return el("button", { type: "button", class: "plain", "data-key": "stop", click: () => { sure = v.id; drawTask(); } }, "Stop this task");
  const stop = async () => {
    sure = "";
    try { await ask(`/api/tasks/${v.id}/stop`, "POST"); } catch (error) { said = error.message; }
    refresh();
  };
  return el("div", { class: "row" }, el("span", null, "Stop it? It can't go on afterwards."),
    el("button", { type: "button", class: "plain", "data-key": "stop", click: stop }, "Stop it"),
    el("button", { type: "button", class: "plain", "data-key": "goon", click: () => { sure = ""; drawTask(); } }, "Let it work"));
}

function agentBox(v, a) {
  if (!a) return "";
  const parent = v.agents.find((x) => x.id === a.parent);
  const box = el("section", { class: "box" }, el("h2", null, label(a)), el("p", { class: toneClass(a.tone) }, `${a.state}.`));
  if (a.purpose) box.append(el("p", { class: "text" }, a.purpose));
  if (parent) box.append(el("p", { class: "soft" }, `${a.created ? "Created" : "Started"} by ${label(parent)}${a.why ? `, because: ${a.why}` : "."}`));
  if (a.checks.length) box.append(el("ul", null, ...a.checks.map((c) => el("li", null, el("b", { class: c.passed ? "good" : "bad" }, c.passed ? "Passed" : "Failed"), ` ${c.what}`, c.passed || !c.detail ? null : el("div", { class: "soft text" }, c.detail)))));
  if (a.talk.length) box.append(el("h3", null, "Questions"), el("ul", null, ...a.talk.map((t) => {
    const other = v.agents.find((x) => x.id === t.with), name = other ? label(other) : "another agent";
    return el("li", null, el("b", null, t.asks ? `Asked ${name}:` : `${name} asked:`), el("div", { class: "text" }, t.question),
      t.answer ? el("div", { class: "soft text" }, `Answer: ${t.answer}`) : el("div", { class: "soft" }, "Waiting for the answer."));
  })));
  const more = (name, text) => text ? el("details", { "data-key": `more:${name}` }, el("summary", null, name), el("p", { class: "text" }, text)) : "";
  box.append(more("Its job", a.root ? [v.objective, ...v.requirements.map((r) => `- ${r}`)].join("\n") : a.job), more("Its instructions", a.instructions), more("What it may use", a.tools.join(", ")));
  return box;
}

const SHOWN = 24;
function map(v, agent) {
  const root = v.agents.find((a) => a.root) || v.agents[0];
  let others = v.agents.filter((a) => a !== root);
  const hidden = Math.max(0, others.length - SHOWN);
  if (hidden) { // the ones that have ended are the first to go
    const keep = new Set([...others].sort((a, b) => ["ask", "work", "wait"].includes(b.tone) - ["ask", "work", "wait"].includes(a.tone)).slice(0, SHOWN));
    others = others.filter((a) => keep.has(a));
  }
  const place = new Map([[root.id, [50, 50]]]);
  others.forEach((a, i) => {
    const angle = (2 * Math.PI * i) / others.length - Math.PI / 2, ring = others.length > 9 && i % 2 ? 0.62 : 1;
    place.set(a.id, [50 + 38 * ring * Math.cos(angle), 47 + 36 * ring * Math.sin(angle)]);
  });
  const svg = shape("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none", "aria-hidden": "true" });
  svg.append(shape("ellipse", { cx: 50, cy: 47, rx: 38, ry: 36 }));
  const line = (from, to, kind, bend) => {
    const [a, b] = [place.get(from), place.get(to)];
    if (!a || !b) return;
    const middle = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2].map((x) => 50 + (x - 50) * bend);
    svg.append(shape("path", { d: `M${a[0]} ${a[1]}Q${middle[0]} ${middle[1]} ${b[0]} ${b[1]}`, class: kind }));
  };
  for (const a of others) if (a.parent) line(a.parent, a.id, "from", 1);
  for (const a of others) for (const need of a.needs) line(need, a.id, `need${(v.agents.find((x) => x.id === need) || {}).tone === "good" ? " got" : ""}${a.tone === "work" || [a.id, need].includes(agent.id) ? " near" : ""}`, 1.35);
  const box = el("div", { id: "map", role: "group", "aria-label": "The agents of this task", class: others.length > 9 ? "many" : others.length ? null : "one" }, svg);
  for (const a of [root, ...others]) {
    const [x, y] = place.get(a.id);
    const node = pick(a, agent, "map", el("i"), el("span", null, a.piece || a.name), el("span", { class: "state" }, a.state));
    node.className = `t-${a.tone}${a === root ? " root" : ""}`;
    node.title = label(a);
    node.style.left = `${x}%`; node.style.top = `${y}%`;
    box.append(node);
  }
  if (hidden) box.append(el("p", null, `${hidden} more in the list below`));
  return box;
}

const CHANGE = { added: "New", modified: "Changed", deleted: "Deleted" };
function changesBox(v) {
  const box = el("section", { class: "box changes", "data-task": v.id, "data-version": v.version }, el("h2", null, "Files"));
  const button = el("button", { type: "button", class: "plain", "data-key": "changes", click: async () => {
    button.disabled = true;
    try { button.replaceWith(fileList(v, await ask(`/api/tasks/${v.id}/changes`))); }
    catch { button.disabled = false; notice("ORBIS doesn't answer. If you closed it, run orbis open again."); }
  } }, "Show what the agents wrote");
  box.append(el("p", { class: "soft" }, v.saved ? `Saved into ${v.saved}.` : "Agents work in a copy. Your own folder changes only if you save the result there."), button);
  return box;
}
function fileList(v, got) {
  if (got.error) return el("p", null, got.error);
  if (!got.files.length) return el("p", null, "No file was changed.");
  const row = (f, n) => el("li", { class: "row" }, el("span", null, el("b", null, CHANGE[f.kind]), ` ${f.path}`),
    v.finished && f.kind !== "deleted" ? el("button", { type: "button", class: "small", "aria-label": `Download ${f.path}`, click: () => download(v.id, n) }, "Download") : "");
  const box = el("div", null, el("ul", null, ...got.files.map(row)),
    el("details", null, el("summary", null, "Line by line"), el("pre", { tabindex: "0" }, got.diff)));
  if (got.save && !v.saved) {
    const save = el("button", { type: "button", class: "plain main", click: async () => {
      save.disabled = true;
      try { said = `Saved into ${(await ask(`/api/tasks/${v.id}/save`, "POST", key, { plan: got.save.plan })).folder}.`; }
      catch (error) { said = error.message; }
      refresh();
    } }, "Save these changes");
    box.append(el("p", { class: "below" }, "They will be copied into ", el("b", null, got.save.folder), "."), save);
  } else if (v.finished && !v.saved && v.tone !== "good") {
    box.append(el("p", { class: "soft below" }, "This task did not pass its checks, so its files can't be saved into your folder. You can download them."));
  }
  return box;
}
async function download(id, n) {
  try {
    const file = await ask(`/api/tasks/${id}/files/${n}`);
    const bytes = Uint8Array.from(atob(file.base64), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    el("a", { href: url, download: file.name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (error) { notice(error.message); }
}

setInterval(drawClock, 1000);
enter().then((ok) => {
  if (!ok) { main.replaceChildren(); notice(EXPIRED); return; }
  const id = location.hash.slice(1);
  open(/^[0-9A-Za-z-]{1,31}$/.test(id) ? id : null);
}, () => notice("ORBIS doesn't answer. If you closed it, run orbis open again."));
