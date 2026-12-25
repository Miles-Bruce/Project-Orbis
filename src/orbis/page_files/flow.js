"use strict";
// The task at work, from the job through the agents to ORBIS's checks and the result. Every movement stands for
// one event of the trace (a "beat", see flow.py). The stage has a moment of its own, which runs after the task
// and can go back, so that a fast task can be watched too.
const SHOWN = 24, FRESH = 15, MOST_ROWS = 6;
const PACE = { think: 260, say: 90, use: 320, did: 90, trouble: 500, ask: 500, answer: 300, question: 900, reply: 900, plan: 700, hand: 420, back: 420, check: 700, checked: 700, start: 200, end: 420 };
const ICONS = {
  job: "M6 3h9l4 4v14H6zM9 11h7M9 15h7",
  checks: "M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6zM8.500 12l2.500 2.500 4.500-5",
  result: "M4 7l8-4 8 4v10l-8 4-8-4zM4 7l8 4 8-4M12 11v10",
};
const calm = matchMedia("(prefers-reduced-motion: reduce)");
let flow = null;

function flowBox(v, agent) {
  if (!flow || flow.id !== v.id) {
    if (flow) clearTimeout(flow.timer);
    flow = new Flow(v);
  }
  flow.take(v, agent);
  return flow.box;
}
const change = (node, text) => { if (node.textContent !== text) node.textContent = text; };
const dress = (node, name) => { if (node.getAttribute("class") !== name) node.setAttribute("class", name); };
const base = (path) => { const name = path.split("/").pop(); return name.length > 22 ? `${name.slice(0, 20)}...` : name; };
const parcel = (files) => (files && files.length ? base(files[0]) + (files.length > 1 ? ` +${files.length - 1}` : "") : "");

class Flow {
  constructor(v) {
    this.id = v.id;
    this.at = null; // how many beats have been shown
    this.playing = this.again = false;
    this.width = 0;
    this.cards = new Map();
    this.edges = [];
    this.svg = shape("svg", { "aria-hidden": "true" });
    this.map = el("div", { id: "map", role: "group", "aria-label": "The agents of this task" }, this.svg);
    this.button = el("button", { type: "button", class: "plain", "data-key": "replay", click: () => this.press() }, "Replay");
    this.slider = el("input", { type: "range", min: 0, step: 1, "aria-label": "Go to a moment of this task", "data-key": "moment" });
    this.slider.addEventListener("input", () => { this.stop(); this.seek(Number(this.slider.value)); });
    this.now = el("p", { class: "now" });
    this.box = el("section", { id: "flow", "aria-label": "The task at work" }, this.map, el("div", { class: "bar" }, this.button, this.slider, this.now));
  }

  get total() { return this.v.skipped + this.v.beats.length; }

  take(v, agent) {
    const watched = this.at !== null && this.at >= this.total;
    if (!this.again) this.pace = 0;
    this.v = v;
    this.agent = agent;
    this.root = v.agents.find((a) => a.root) || v.agents[0];
    if (this.at === null) {
      this.at = v.now - v.started < FRESH && !v.skipped && !calm.matches ? 0 : this.total;
      this.playing = this.at < this.total;
    } else if (watched && this.at < this.total) {
      if (calm.matches || document.hidden) this.at = this.total;
      else this.playing = true;
    }
    this.at = Math.max(this.at, v.skipped);
    this.choose();
    const plan = JSON.stringify(this.shown.map((a) => [a.id, a.parent, a.round, a.needs]));
    if (plan !== this.plan) { this.plan = plan; this.width = 0; }
    this.state = this.until(this.at);
    if (this.width) this.paint();
    this.run();
  }

  // ---- Which agents are shown, and where

  choose() {
    let others = this.v.agents.filter((a) => a !== this.root);
    this.hidden = Math.max(0, others.length - SHOWN);
    if (this.hidden) { // the ones that have ended are the first to go
      const busy = (a) => ["ask", "work", "wait"].includes(a.tone);
      const keep = new Set([...others].sort((a, b) => busy(b) - busy(a)).slice(0, SHOWN));
      others = others.filter((a) => keep.has(a));
    }
    this.shown = [this.root, ...others];
    this.byId = new Map(this.shown.map((a) => [a.id, a]));
    const needed = new Set(others.flatMap((a) => a.needs));
    const last = others.filter((a) => a.parent === this.root.id && !needed.has(a.id));
    this.last = last.length ? last : [this.root];
  }

  // A round of a team is a band of its own. In it, whoever needs another agent's files stands further on.
  bands() {
    const levels = new Map(), bands = new Map();
    const level = (a) => {
      if (levels.has(a.id)) return levels.get(a.id);
      levels.set(a.id, 0); // also ends a circle, which only a damaged record can have
      const before = [...a.needs, a.parent].map((id) => this.byId.get(id)).filter(Boolean);
      levels.set(a.id, a === this.root ? 0 : 1 + Math.max(0, ...before.map(level)));
      return levels.get(a.id);
    };
    for (const a of this.shown) {
      if (a === this.root) continue;
      const name = `${a.parent}/${a.round}`, n = level(a);
      if (!bands.has(name)) bands.set(name, new Map());
      const band = bands.get(name);
      band.set(n, [...(band.get(n) || []), a.id]);
    }
    return [...bands.values()];
  }

  fit() {
    const width = this.map.clientWidth;
    if (!width || width === this.width) return;
    this.width = width;
    const bands = this.bands(), breadth = new Map();
    for (const band of bands) for (const [n, ids] of band) breadth.set(n, Math.max(breadth.get(n) || 1, Math.ceil(ids.length / MOST_ROWS)));
    const levels = [...breadth.keys()].sort((a, b) => a - b), columns = 4 + levels.reduce((sum, n) => sum + breadth.get(n), 0);
    this.place = new Map();
    this.across = width / columns >= 142;
    if (this.across) this.placeAcross(bands, levels, breadth, width / columns);
    else this.placeDown(bands);
    this.map.classList.toggle("tight", Math.min(...[...this.place.values()].map((p) => p.w)) < 172);
    this.map.style.height = `${this.height}px`;
    this.svg.setAttribute("viewBox", `0 0 ${width} ${this.height}`);
    this.drawCards();
    this.drawEdges();
    this.paint();
  }

  placeAcross(bands, levels, breadth, pitch) {
    const row = 86, size = Math.min(224, pitch - (pitch < 190 ? 26 : 36)), column = new Map();
    let next = 2, top = 34;
    for (const n of levels) { column.set(n, next); next += breadth.get(n); }
    const x = (n) => pitch * (n + 0.5);
    const rows = bands.map((band) => Math.min(MOST_ROWS, Math.max(...[...band.values()].map((ids) => ids.length))));
    this.height = Math.max(bands.length ? 330 : 250, 68 + rows.reduce((a, b) => a + b, 0) * row);
    top = (this.height - rows.reduce((a, b) => a + b, 0) * row) / 2;
    bands.forEach((band, i) => {
      for (const [n, ids] of band) ids.forEach((id, k) => {
        const lane = Math.floor(k / MOST_ROWS), here = Math.min(MOST_ROWS, ids.length - lane * MOST_ROWS);
        this.place.set(id, { x: x(column.get(n) + lane), y: top + (rows[i] * row) / 2 + ((k % MOST_ROWS) - (here - 1) / 2) * row, w: size });
      });
      top += rows[i] * row;
    });
    [["job", 0], [this.root.id, 1], ["checks", next], ["result", next + 1]].forEach(([id, n]) => this.place.set(id, { x: x(n), y: this.height / 2, w: size }));
  }

  placeDown(bands) {
    const row = 88, most = this.width < 520 ? 2 : 4;
    let y = 50;
    const line = (ids) => {
      for (let i = 0; i < ids.length; i += most) {
        const part = ids.slice(i, i + most);
        part.forEach((id, k) => this.place.set(id, { x: (this.width / part.length) * (k + 0.5), y, w: Math.min(230, this.width / part.length - 12) }));
        y += row;
      }
    };
    line(["job"]);
    line([this.root.id]);
    for (const band of bands) for (const n of [...band.keys()].sort((a, b) => a - b)) line(band.get(n));
    line(["checks"]);
    line(["result"]);
    this.height = y - row + 50;
  }

  // ---- What stands on the stage

  drawCards() {
    const kept = new Set(["job", "checks", "result"]);
    for (const id of ["job", "checks", "result"]) if (!this.cards.has(id)) {
      const icon = shape("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }), name = el("span", { class: "name" }), state = el("span", { class: "state" }), ticks = el("span", { class: "ticks" });
      icon.append(shape("path", { d: ICONS[id] }));
      this.cards.set(id, { node: el("div", null, icon, el("span", { class: "words" }, name, state, ticks)), name, state, ticks });
    }
    for (const a of this.shown) {
      // A planned piece keeps its card when an agent begins with it, though it gets another id then.
      const key = a.piece ? `${a.parent}/${a.round}/${a.piece}` : a.id;
      kept.add(key);
      if (!this.cards.has(key)) {
        const name = el("span", { class: "name" }), state = el("span", { class: "state" }), card = { name, state };
        card.node = el("button", { type: "button", click: () => { chosen = card.id; drawTask(); } }, el("i"), el("span", { class: "words" }, name, state));
        this.cards.set(key, card);
      }
      this.cards.get(key).id = a.id;
    }
    this.card = new Map();
    for (const [key, card] of this.cards) {
      if (!kept.has(key)) { card.node.remove(); this.cards.delete(key); continue; }
      const id = card.id || key, at = this.place.get(id);
      this.card.set(id, card);
      card.node.style.left = `${at.x - at.w / 2}px`;
      card.node.style.top = `${at.y - 32}px`;
      card.node.style.width = `${at.w}px`;
      if (!card.node.parentNode) this.map.append(card.node);
    }
    if (!this.more) this.map.append(this.more = el("p", null));
    this.more.hidden = !this.hidden;
    change(this.more, `${this.hidden} more in the list below`);
  }

  curve(from, to) {
    const a = this.place.get(from), b = this.place.get(to);
    if (this.across && b.x - a.x > a.w) {
      const x1 = a.x + a.w / 2, x2 = b.x - b.w / 2, bend = Math.max(13, (x2 - x1) / 2);
      return `M${x1} ${a.y}C${x1 + bend} ${a.y} ${x2 - bend} ${b.y} ${x2} ${b.y}`;
    }
    if (!this.across && b.y > a.y) return `M${a.x} ${a.y + 32}C${a.x} ${a.y + 62} ${b.x} ${b.y - 62} ${b.x} ${b.y - 32}`;
    return `M${a.x} ${a.y}Q${(a.x + b.x) / 2 + 40} ${(a.y + b.y) / 2 - 40} ${b.x} ${b.y}`;
  }

  drawEdges() {
    this.svg.replaceChildren();
    this.edges = [];
    const add = (from, to, kind) => {
      if (!this.place.has(from) || !this.place.has(to)) return;
      const path = shape("path", { d: this.curve(from, to) });
      this.svg.append(path);
      this.edges.push({ from, to, kind, path });
    };
    add("job", this.root.id, "");
    for (const a of this.shown) {
      for (const need of a.needs) add(need, a.id, " need");
      if (a !== this.root && !a.needs.some((id) => this.byId.has(id))) add(a.parent, a.id, "");
    }
    for (const a of this.last) add(a.id, "checks", "");
    add("checks", "result", "");
  }

  // ---- How things stood after a number of beats

  until(n) {
    const state = { cards: new Map(), checks: null, end: null, last: null };
    for (const beat of this.v.beats.slice(0, n - this.v.skipped)) this.add(state, beat);
    return state;
  }

  add(state, beat) {
    const card = (id) => { if (!state.cards.has(id)) state.cards.set(id, { state: "", tone: "wait", act: "", files: [], passed: null }); return state.cards.get(id); };
    for (const [id, words, tone] of beat.set) Object.assign(card(id), { state: words, tone });
    const me = card(beat.id), root = beat.id === this.root.id;
    if (["think", "use", "check", "trouble"].includes(beat.kind)) me.act = beat.text;
    if (beat.kind === "question") me.act = "Asks a teammate";
    if (["hand", "back", "answer", "plan", "end", "checked"].includes(beat.kind)) me.act = "";
    if (beat.kind === "did") me.files.push(...beat.files);
    if (beat.kind === "checked") me.passed = beat.passed;
    if (root && beat.kind === "check") state.checks = "work";
    if (root && beat.kind === "checked") state.checks = beat.passed;
    if (root && beat.kind === "end") state.end = beat;
    state.last = beat;
  }

  paint() {
    const { v, state } = this, live = this.at >= this.total;
    const tones = new Map();
    for (const a of this.shown) {
      const card = this.card.get(a.id), then = state.cards.get(a.id), key = `map:${a.id}`;
      const tone = live ? a.tone : then ? then.tone : "later", passed = then && then.passed;
      let words = live ? a.state : then ? then.state : "";
      if (tone === "work" && then && then.act) words = then.act;
      else if (["good", "bad"].includes(tone) && passed) words += `, ${passed.filter(Boolean).length}/${passed.length} checks`;
      tones.set(a.id, tone);
      dress(card.node, `card t-${tone}${a === this.root ? " root" : ""}`);
      change(card.name, a.piece || a.name);
      change(card.state, words);
      const pressed = String(a === this.agent);
      for (const [name, value] of [["data-key", key], ["aria-pressed", pressed], ["aria-label", `${a.piece || a.name}, ${a.state}`], ["title", label(a)]]) if (card.node.getAttribute(name) !== value) card.node.setAttribute(name, value);
    }
    const ended = state.end || (live && v.finished ? { good: v.tone === "good", files: [] } : null);
    const checks = state.checks, all = Array.isArray(checks) && checks.every(Boolean);
    const extra = (id, tone, name, words) => { tones.set(id, tone); const card = this.card.get(id); dress(card.node, `card step t-${tone}`); change(card.name, name); change(card.state, words); return card; };
    extra("job", "good", "Job", v.name || "Your task");
    const box = extra("checks", checks === null ? "wait" : checks === "work" ? "work" : all ? "good" : "bad", "ORBIS checks", checks === null ? "Waits for the result" : checks === "work" ? "Checking the result" : `${checks.filter(Boolean).length} of ${checks.length} passed`);
    const ticks = Array.isArray(checks) ? checks.slice(0, 12).map(Number).join("") : "";
    if (box.shown !== ticks) {
      box.shown = ticks;
      box.ticks.replaceChildren(...[...ticks].map((t, i) => { const tick = el("i", { class: t === "1" ? "yes" : "no" }); tick.style.animationDelay = `${i * 110}ms`; return tick; }));
    }
    // The files that the checks look at come first: they are what the task is about.
    const asked = (f) => (this.root.checks.some((c) => c.what.includes(f)) ? 0 : 1);
    const files = [...((ended && ended.files) || [])].sort((a, b) => asked(a) - asked(b));
    extra("result", !ended ? "wait" : ended.good ? "good" : "bad", "Result", !ended ? "Not there yet" : ended.good ? parcel(files) || "Done" : v.finished && v.tone !== "good" ? v.state : "Not accepted").node.title = files.join("\n");
    for (const { from, to, kind, path } of this.edges) {
      const a = tones.get(from), b = tones.get(to);
      dress(path, `edge${kind}${b === "work" || b === "ask" ? " busy" : ["good", "bad"].includes(b) && a !== "later" ? " past" : ""}${[from, to].includes(this.agent.id) ? " near" : ""}`);
    }
    this.slider.max = this.total;
    this.slider.min = v.skipped;
    this.slider.value = this.at;
    this.slider.setAttribute("aria-valuetext", `Step ${this.at} of ${this.total}`);
    change(this.button, this.playing ? "Pause" : live ? "Replay" : "Play");
    this.tell();
  }

  tell() {
    const beat = this.state.last, speaker = beat && (beat.kind === "reply" ? beat.to : beat.id), who = beat && this.v.agents.find((a) => a.id === speaker);
    const words = beat && ["say", "question", "reply"].includes(beat.kind) ? `“${beat.text}”` : beat ? beat.text : "";
    if (this.told === beat) return;
    this.told = beat;
    this.now.replaceChildren(el("b", null, who ? who.piece || who.name : ""), ` ${words} `, el("span", null, beat ? `after ${duration(beat.at - this.v.started)}` : ""));
  }

  // ---- Movement

  press() {
    if (this.playing) this.stop();
    else {
      if (this.at >= this.total) { this.seek(this.v.skipped); this.again = true; }
      this.playing = true;
      this.run();
    }
    this.paint();
  }
  stop() { clearTimeout(this.timer); this.timer = 0; this.playing = this.again = false; this.pace = 0; }
  seek(n) {
    for (const node of this.box.querySelectorAll(".comet, .parcel")) node.remove();
    this.at = n;
    this.state = this.until(n);
    this.paint();
  }
  run() {
    if (!this.playing || this.timer) return;
    this.timer = setTimeout(() => { this.timer = 0; this.step(); }, 60);
  }
  step() {
    if (!this.playing || !this.box.isConnected) return;
    const left = this.v.beats.slice(this.at - this.v.skipped), beat = left[0];
    if (!beat || (document.hidden && !this.again)) { this.stop(); this.seek(this.total); return; }
    if (!this.pace) { // fast enough to reach the end in good time, however much is left to show
      const all = left.reduce((sum, b) => sum + PACE[b.kind], 0), most = this.again ? 26000 : this.v.finished ? 14000 : 4000;
      this.pace = Math.min(1, most / all);
    }
    this.at += 1;
    this.add(this.state, beat);
    this.paint();
    if (!calm.matches) this.move(beat);
    this.timer = setTimeout(() => { this.timer = 0; this.step(); }, PACE[beat.kind] * this.pace);
  }

  move(beat) {
    const me = beat.id, root = me === this.root.id, target = this.byId.get(beat.to), files = parcel(beat.files);
    if (beat.kind === "start" && root) this.send("job", me, files);
    if (beat.kind === "hand") {
      const needs = target ? target.needs.filter((id) => this.byId.has(id)) : [];
      if (!needs.length) this.send(me, beat.to, files);
      for (const id of needs) { const from = this.state.cards.get(id); this.send(id, beat.to, from ? parcel(from.files.slice(-1)) : ""); }
    }
    if (beat.kind === "back" && this.last.every((a) => a.id !== beat.to)) return; // its files travel on to whoever needs them
    if (beat.kind === "back") this.send(beat.to, me, files);
    if (beat.kind === "question") this.send(me, beat.to, "Question", "talk");
    if (beat.kind === "reply") this.send(beat.to, me, "Answer", "talk");
    if (beat.kind === "check" && root) for (const a of this.last) this.send(a.id, "checks", "");
    if (beat.kind === "checked" && root && !beat.passed.every(Boolean)) this.send("checks", me, "Not yet", "no");
    if (beat.kind === "end" && root) this.send("checks", "result", beat.good ? files : "", beat.good ? "" : "no");
  }

  send(from, to, text, kind = "") {
    if (!this.place.has(from) || !this.place.has(to)) return;
    const there = this.edges.find((e) => e.from === from && e.to === to), back = !there && this.edges.find((e) => e.from === to && e.to === from);
    const d = (there || back) ? (there || back).path.getAttribute("d") : this.curve(from, to);
    const time = { duration: Math.max(650, 1150 * Math.sqrt(this.pace || 1)), easing: "ease-in-out", fill: "both" };
    const comet = shape("path", { d, pathLength: 100, class: `comet ${kind}` });
    this.svg.append(comet);
    const path = back ? [-100, 16] : [16, -100];
    comet.animate(path.map((x) => ({ strokeDashoffset: x })), time).onfinish = () => comet.remove();
    if (!text || !CSS.supports("offset-path", "path('M0 0L1 1')")) return;
    const chip = el("span", { class: `parcel ${kind}`, "aria-hidden": "true" }, text);
    chip.style.offsetPath = `path("${d}")`;
    this.map.append(chip);
    const steps = back ? ["100%", "0%"] : ["0%", "100%"];
    chip.animate([{ offsetDistance: steps[0], opacity: 0 }, { opacity: 1, offset: 0.18 }, { opacity: 1, offset: 0.8 }, { offsetDistance: steps[1], opacity: 0 }], time).onfinish = () => chip.remove();
  }
}
addEventListener("resize", () => { if (flow && flow.box.isConnected) flow.fit(); });
