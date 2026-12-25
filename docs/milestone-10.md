# Milestone 10: a page to watch and steer your agents

> Status: **chosen by the owner on 2026-12-24** (D-032). Steps 1 to 3, watching, answering and starting, are
> built and published in v0.7.0. The owner tried the page (step 4) and asked for a clearer look, which came with it.

## Status: step 1, 2026-12-24

`orbis open` starts a server on 127.0.0.1, opens the page and shows a list of tasks, the team as a map and as a list, the
checks, what happened, and what the agents wrote. It can't change anything: the server refuses every request that isn't for
reading, and its database connection refuses to write.

| Checked | How |
|---|---|
| Who gets in: `Host`, `Origin`, the key, a link that works once | `tests/test_page.py`, on every pull request |
| What it shows: a created team, a question that waits, a failed task, a task whose process died, a changed trace | the same |
| In real browsers (Edge on Windows; Chromium, Firefox and WebKit, which Safari is made of, on Linux): hostile text stays text, nothing is loaded from elsewhere, no sideways scrolling at 360 pixels, the keyboard keeps its place while the page updates | `tests/test_page_browser.py`, on every pull request, with Playwright (D-033) |
| Safari itself, a phone, a screen reader | **not checked** |

## Status: step 2, 2026-12-24

`orbis open task.yaml --agent agent.yaml` also starts that task, inside the same command. Its questions appear on the page,
whole, with "Yes, allow this once" and "No". Any task that is at work can be stopped from the page. Ctrl+C in the terminal
stops the task that was started with the page.

- A question has a random name of its own. A button answers that question only, once, and only while the task still waits.
- The buttons do nothing in the first second, so that a click meant for something else approves nothing.
- Tasks started with `orbis run` still ask in their terminal. The page says so.

Tested in `tests/test_page.py` with a team of scripted agents: yes, no, silence, an old button, another page's request, and
stopping while a question is open. A real browser does the same in `tests/test_page_browser.py`.

## Status: step 3, 2026-12-24

**Starting.** "Start a task" offers the task and agent files of the folder where you run `orbis open` (or that you name:
`orbis open my-folder`), or a form for a new task. "Check it" shows the whole Task Contract, the tools, the limits and the most
it can cost. "Start it" starts exactly that, once, even if the file changes in between. At most three tasks at a time.

**Saving.** A finished task shows its files. Each can be downloaded. If the task worked on a copy of one of your folders and
passed its checks, "Save these changes" copies them there, after the same checks as `orbis apply`. If the folder or the
result is no longer what you were shown, nothing is copied.

- The page can only name files that ORBIS found in that folder, never a path of its own.
- The policy comes from `--policy` or the state folder. A policy file that lies among the tasks is not used, because a
  downloaded folder could then give itself rights.
- The form is simple on purpose: one file to make, and texts that must stand in it. For more, write a task file.

Tested in `tests/test_page.py`, and in four browsers in `tests/test_page_browser.py`: from an empty form to the saved file, with
the mouse and with the keyboard alone. On 2026-12-26 the owner used the
page with a real AI model for the first time (`qwen3:4b-instruct`, on a laptop): the task passed its 5 checks at the first try.

## The idea in one minute

Today ORBIS works in the terminal only. You start a task with a command, watch lines go by, and type `y` when an agent
asks you something. With this milestone you type one command, `orbis open`, and a page opens in your browser:

1. **You see the team.** The planner is in the middle. Each agent it creates appears around it, with what it is doing now,
   and lines show who gets whose files.
2. **You answer in place.** "Start this team?", "Run this program?": the whole question, with two buttons.
3. **You start tasks.** Pick one of your project's tasks, or fill in a form: what to do, which files, what must be true at
   the end.
4. **You get the result.** Which checks passed, the files, what would change in your folder, and a button to save them.

The page is on your computer only. It isn't a website, needs no account, and nothing is sent anywhere.

## Why this one

- The live view in the terminal shows 12 agents at most, one line each, and can't be clicked.
- Milestone 8 can create many agents and Milestone 9 runs their programs. Both ask you questions that are long: a team
  plan, or a whole program. A page can show them properly.
- People who don't use a terminal every day can use ORBIS then.

The roadmap says: a dashboard only if the terminal view proves insufficient. No user has told us that yet. This plan rests
on our own judgement, and that should be said openly.

## What it builds

| Part | How |
|---|---|
| **The server** | The local server of [Milestone 6](milestone-6.md), extended: address 127.0.0.1, limits on size, time and connections. Python's standard library only |
| **The page** | One HTML file, one style sheet and one script, written by hand, inside the package. No framework, no build step, nothing loaded from the internet. **No new dependency** |
| **What it shows** | Only what is in the trace, as in the live view. Runs started in a terminal appear too |
| **Approvals** | The same question, with the same details and the same time limit, as in the terminal. Only for tasks started from the page: a run in a terminal keeps asking there |
| **Starting tasks** | An ordinary Task Contract. The form writes one and shows it before the start. The same policy and limits apply |
| **Saving results** | The same code as `orbis apply`, with the list of changes first |

**Not part of it:** use from another computer or a phone, accounts, several people, editing policies or keys in the page, and
a chat with the agents.

## Safety

The page can approve and start things, so it matters who can press its buttons.

| Danger | Defence |
|---|---|
| **A web page you visit presses a button** by sending requests to 127.0.0.1 | Every request for data or an action needs a key that exists only while `orbis open` runs. `Host` must be this server's own, and `Origin` too where a browser sends one. No cookies. The page can't be shown inside another one |
| **The key leaks** | The browser gets it in the part of the address after `#`, which is never sent anywhere, and the page removes it from the address at once. It isn't logged or written to the trace. It ends with the server |
| **An agent's text takes over the page**, for example a file name that contains a script | Text is only ever inserted as text. A strict content policy forbids any script, style or address that isn't the page's own. Hostile texts are part of the tests, in a real browser |
| **An agent's text imitates a question or a "passed"** | Questions and results come from event types, never from text, and stand in their own place. Agents' text is marked as theirs |
| **You approve something else than you read** | A button belongs to one question and carries its fingerprint. If the question is gone or different, nothing is approved. Each question can be answered once |
| **You press "Yes" by habit** | No "approve all", nothing is chosen beforehand, and the Enter key alone approves nothing |

**What remains:** a program that runs under your user name can read the page's key or your files anyway. ORBIS can't protect you
from that.

## Build order

| Step | What | Size |
|---|---|---|
| 1 | `orbis open` to **watch**: list of runs, the team, results. Can't change anything | about 1 day |
| 2 | **Answer** questions of tasks started with `orbis open <task file>`; stop a task | about 1 day |
| 3 | **Start** tasks from the page; save results to your folder | about 1 to 2 days |
| 4 | Example, documentation, and a try by the owner on their laptop | half a day |

Each step is its own pull request, and useful without the next one. The sizes are guesses.

**Added on 2026-12-26, asked for by the owner:** the map became a moving flow with a replay (`src/orbis/flow.py`). The page
gets one "beat" for each step in the trace and invents none, so the picture can't show what didn't happen.

## Exit test

1. The owner starts a task, approves a team and saves the result in the page alone, without help.
2. In CI, in real browsers on Linux and Windows: the whole way from start to saved file, with scripted agents.
3. In CI: every danger in the table above has a test that tries it.
4. The page works with the keyboard alone, with a screen reader's names for all buttons, and at 360 pixels width.
5. A finished task has the same trace, whether it was started in the terminal or on the page.

A browser for the tests is needed in CI only (Playwright, a development tool). ORBIS itself doesn't depend on it.

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Build this next? | **Yes,** the owner chose it on 2026-12-24 |
| 2 | Approve from the page? | **Yes,** from step 2. Otherwise you would have to go back to the terminal for each question |
| 3 | Playwright as a development tool in CI? | **Yes,** the owner agreed on 2026-12-24 (D-033) |
| 4 | Phone or other computers? | **No.** That needs HTTPS, sign-in and a plan of its own |
