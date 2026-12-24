"use strict";
// Starting a task: choose or write one, look at all of it, then start exactly that. Uses the helpers in page.js.
function field(label, hint, input) {
  return el("label", { class: "field" }, el("span", null, label), hint ? el("small", null, hint) : "", input);
}
function choice(options, first) {
  const box = el("select", null, first ? el("option", { value: "" }, first) : "");
  for (const [value, text] of options) box.append(el("option", { value }, text));
  return box;
}
const short = (text, n = 90) => (text.length > n ? `${text.slice(0, n - 3)}...` : text);

async function openStart() {
  starting = moved = true;
  document.title = "Start a task";
  let kit;
  try { kit = await ask("/api/kit"); } catch (error) { starting = false; notice(error.message); return; }
  notice("");
  const tooBig = kit.everything ? "" : el("p", { class: "soft" }, `${kit.folder} is too large to look through completely. If a file is missing here, close ORBIS and name its folder: orbis open my-folder`);
  const back = el("button", { type: "button", class: "plain", click: () => open(null) }, "Back");
  if (!kit.agents.length) {
    main.replaceChildren(el("h1", null, "Start a task"), el("p", null, `There is no agent file in ${kit.folder}. Make a first agent in a terminal, then run orbis open in its folder:`), el("pre", null, "orbis new my-agent"), tooBig, el("p", null, back));
    return;
  }
  const NEW = "";
  const which = choice(kit.tasks.map((t) => [t.file, `${t.file}: ${short(t.objective)}`]), "Write a new task");
  if (kit.tasks.length) which.value = kit.tasks[0].file;
  const agent = choice(kit.agents.map((a) => [a.file, `${a.name}: ${short(a.purpose, 70)}`]));
  const script = choice(kit.scripts.map((s) => [s, `Answers written in advance: ${s} (free)`]), "");
  const goal = el("textarea", { maxlength: 4000 });
  const file = el("input", { type: "text", placeholder: "report.md", maxlength: 300 });
  const contains = el("textarea", null);
  const inputs = el("input", { type: "file", multiple: "" });
  const root = choice(kit.roots.map((r) => [r, r]), "No folder: use only the files I choose here");
  const own = el("div", { class: "side" },
    field("What shall the agent do?", "", goal),
    field("Which file shall it make?", "ORBIS checks that this file is there.", file),
    field("What must stand in that file?", "One text per line. ORBIS checks each. Leave empty to check only that the file exists.", contains),
    field("Files to work with", "The agent gets a copy.", inputs),
    kit.roots.length ? field("Or a copy of a whole folder", "Only folders that your policy names.", root) : "");
  const model = el("option", { value: "" });
  script.prepend(model);
  script.value = "";
  const update = () => {
    own.hidden = which.value !== NEW;
    model.textContent = `The agent's own model: ${kit.agents.find((a) => a.file === agent.value).model}`;
  };
  which.addEventListener("change", update);
  agent.addEventListener("change", update);
  const look = el("div", { "aria-live": "polite" });
  const check = el("button", { type: "submit", class: "plain" }, "Check it");
  const form = el("form", null, field("Task", `From ${kit.folder}`, which), own, field("Agent", "", agent), field("Who answers for the agent?", "", script), el("div", { class: "row" }, check, back), look);
  form.addEventListener("input", () => look.replaceChildren()); // what was checked is no longer what is written
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    look.replaceChildren();
    const wish = { agent: agent.value, script: script.value };
    try {
      if (which.value === NEW) {
        wish.form = { objective: goal.value.trim(), file: file.value.trim(), contains: contains.value.split("\n").map((x) => x.trim()).filter(Boolean), root: root.value, inputs: [] };
        for (const f of inputs.files) wish.form.inputs.push({ path: f.name, content: new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer()) });
      } else wish.task = which.value;
    } catch { look.replaceChildren(el("p", { class: "bad" }, "One of the files is not plain text, so an agent can't read it.")); return; }
    if (check.getAttribute("aria-busy")) return; // not "disabled": the keyboard would lose its place
    check.setAttribute("aria-busy", "true");
    try { look.replaceChildren(plan(await ask("/api/prepare", "POST", key, wish))); }
    catch (error) { look.replaceChildren(el("p", { class: "bad text" }, error.status === 413 ? "These files are too large together. The limit is about 1 MB." : error.message)); }
    check.removeAttribute("aria-busy");
  });
  main.replaceChildren(el("h1", null, "Start a task"), tooBig, form,
    kit.broken.length ? el("details", null, el("summary", null, `Files that can't be used: ${kit.broken.length}`), el("ul", null, ...kit.broken.map((b) => el("li", { class: "text" }, `${b.file}: ${b.why}`)))) : "");
  update();
  settle();
}

function plan(p) {
  const free = p.model.startsWith("scripted/");
  const start = el("button", { type: "button", class: "plain main", click: async () => {
    start.disabled = true;
    try { open((await ask("/api/start", "POST", key, { draft: p.draft })).task); }
    catch (error) { notice(error.message); }
  } }, "Start it");
  return el("section", { class: "box" }, el("h2", null, "This is what will start"),
    el("p", null, `Agent ${p.agent}, ${free ? "with answers written in advance" : `on ${p.model}`}. At most ${number(p.limits.turns)} model turns, ${number(p.limits.tokens)} tokens and ${duration(p.limits.seconds)}. `,
      el("b", null, free ? "It costs nothing." : `It can cost up to $${p.limits.cost.toFixed(2)}, by the prices in your policy.`)),
    el("p", null, p.tools.length ? `It may use: ${p.tools.join(", ")}.` : "It may use no tools."),
    p.notes.length ? el("ul", null, ...p.notes.map((n) => el("li", null, n))) : "",
    el("details", null, el("summary", null, "The whole task, with its checks"), el("pre", { tabindex: "0" }, p.contract)),
    el("p", { class: "below" }, start));
}
