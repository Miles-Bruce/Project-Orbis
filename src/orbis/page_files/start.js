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
const folder = (file) => file.slice(0, file.lastIndexOf("/") + 1);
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
  const answers = el("small", { id: "answers" });
  // An example brings its answers along, in the same folder. They fit its own task only.
  const beside = (file) => kit.scripts.find((s) => folder(s) === folder(file)) || "";
  let picked = false, yours = null; // the AI models on this computer, once they are known
  const MODEL = "model:"; // no file name of a script starts like this
  script.addEventListener("change", () => { picked = true; update(); });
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
  const update = () => {
    own.hidden = which.value !== NEW;
    const name = kit.agents.find((a) => a.file === agent.value).model;
    const none = name.startsWith("scripted/"), here = yours && yours.models.find((m) => m.name === name || m.name === `${name}:latest`);
    const gone = none || (yours && !here && yours.here.includes(name.split("/")[0]));
    model.textContent = none ? "This agent has no AI model of its own" : `The agent's own model: ${name}${!gone ? "" : yours.why ? " (not ready)" : " (not installed)"}`;
    if (!picked) {
      script.value = which.value === NEW ? "" : beside(which.value);
      const able = yours && yours.models.find((m) => m.tools);
      if (!script.value && gone && able) script.value = MODEL + able.name;
    }
    const chosen = script.value.startsWith(MODEL) ? yours.models.find((m) => MODEL + m.name === script.value) : script.value ? null : here;
    answers.textContent = explain(chosen, name, gone);
  };
  const explain = (chosen, name, gone) => {
    if (chosen) return `A real AI model on your computer does the work.${chosen.free ? " It is free." : ""}${script.value ? " You choose it for this task only. The agent's file stays as it is." : ""}`;
    if (script.value) return "Free, and no AI model is needed. Good for a first try. They fit only the task they were written for.";
    if (!gone) return `A real AI model does the work. ${name} must be set up on this computer. ORBIS looks before it starts.`;
    if (yours && yours.why) return yours.why;
    if (yours && yours.models.length) return "Choose one of the models on your computer.";
    if (name.startsWith("scripted/")) return "This agent has no AI model of its own.";
    return `It isn't on this computer.${name.startsWith("ollama/") ? ` To install it, run: ollama pull ${name.slice(7)}` : ""}`;
  };
  const listModels = async () => {
    try { yours = await ask("/api/models"); } catch { return; } // the check before the start still says what is wrong
    const size = (m) => (m.size ? `, ${(m.size / 1e9).toFixed(1)} GB` : "");
    if (yours.models.length) script.append(el("optgroup", { label: "AI models on your computer" }, ...yours.models.map((m) =>
      el("option", { value: MODEL + m.name }, `${m.name.slice(m.name.indexOf("/") + 1)}${size(m)}${m.free ? " (free)" : ""}${m.tools ? "" : " (can't use tools)"}`))));
    update();
  };
  which.addEventListener("change", update);
  agent.addEventListener("change", update);
  const steps = () => el("section", { class: "box" }, el("h2", null, "How it goes"), el("ol", null,
    el("li", null, "Check it: you see the whole job, what the agent may use, and the most it can cost."),
    el("li", null, "Start it: you watch the agent work, and it asks you when it needs a yes."),
    el("li", null, "ORBIS checks the result itself. Then you can read and download the files.")));
  const look = el("div", { class: "look", "aria-live": "polite" }, steps());
  const check = el("button", { type: "submit", class: "plain main" }, "Check it");
  const form = el("form", null, field("Task", `From ${kit.folder}`, which), own, field("Agent", "", agent), el("div", { class: "field" }, field("Who answers for the agent?", "", script), answers), el("div", { class: "row" }, check, back));
  form.addEventListener("input", () => look.replaceChildren(steps())); // what was checked is no longer what is written
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    picked = true; // what is checked stays chosen, also if the list of models arrives later
    look.replaceChildren();
    const wish = { agent: agent.value };
    if (script.value.startsWith(MODEL)) wish.model = script.value.slice(MODEL.length); else wish.script = script.value;
    try {
      if (which.value === NEW) {
        wish.form = { objective: goal.value.trim(), file: file.value.trim(), contains: contains.value.split("\n").map((x) => x.trim()).filter(Boolean), root: root.value, inputs: [] };
        for (const f of inputs.files) wish.form.inputs.push({ path: f.name, content: new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer()) });
      } else wish.task = which.value;
    } catch { look.replaceChildren(el("p", { class: "bad" }, "One of the files is not plain text, so an agent can't read it.")); return; }
    if (check.getAttribute("aria-busy")) return; // not "disabled": the keyboard would lose its place
    check.setAttribute("aria-busy", "true");
    try { look.replaceChildren(plan(await ask("/api/prepare", "POST", key, wish))); }
    catch (error) { look.replaceChildren(el("p", { class: "box bad text" }, error.status === 413 ? "These files are too large together. The limit is about 1 MB." : error.message)); }
    check.removeAttribute("aria-busy");
  });
  main.replaceChildren(el("h1", null, "Start a task"), el("p", { class: "soft" }, "Nothing starts before you have seen all of it."), tooBig, el("div", { class: "start" }, form, look),
    kit.broken.length ? el("details", null, el("summary", null, `Files that can't be used: ${kit.broken.length}`), el("ul", null, ...kit.broken.map((b) => el("li", { class: "text" }, `${b.file}: ${b.why}`)))) : "");
  update();
  settle();
  listModels();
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
      el("b", null, free || p.free ? "It costs nothing." : `It can cost up to $${p.limits.cost.toFixed(2)}, by the prices in your policy.`)),
    el("p", null, p.tools.length ? `It may use: ${p.tools.join(", ")}.` : "It may use no tools."),
    p.notes.length ? el("ul", null, ...p.notes.map((n) => el("li", null, n))) : "",
    el("details", null, el("summary", null, "The whole task, with its checks"), el("pre", { tabindex: "0" }, p.contract)),
    el("p", { class: "below" }, start));
}
