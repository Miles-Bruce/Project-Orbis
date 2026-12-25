# Milestone 8: Agent Genesis, agents that create agents

> Status: **the owner approved the plan on 2026-12-24** ([D-030](decisions.md)), with a question before each new team.

## The idea in one minute

Today a person writes every agent file, and helpers work one after the other. With this milestone you write only the
task:

1. A **planner** agent reads it and decides whether one agent is enough. If not, it splits the work into pieces.
2. For each piece it uses an agent you already have, or **designs a new specialist** for exactly that piece.
3. ORBIS checks the plan, shows it to you with the most it can cost, and **asks you** before any of them starts.
4. The specialists work **at the same time** where they can, and hand their results to those who need them.
5. The planner sees the results. It can create more specialists for what is missing or went wrong.
6. Your task's own checks decide whether the job is done, as today.

```mermaid
flowchart TB
    you(["You: one task, one budget"]) --> planner["Planner"]
    planner -- "team plan" --> gate{{"ORBIS checks the plan,<br/>then asks you"}}
    gate --> a["Specialist A<br/>(created for this)"]
    gate --> b["Specialist B<br/>(created for this)"]
    gate --> c["An agent<br/>you already had"]
    a -- "files + note" --> d["Specialist D<br/>combines A, B and C"]
    b -- "files + note" --> d
    c -- "files + note" --> d
    d --> planner
    planner -- "something is missing:<br/>a new round" --> gate
    planner -- "says it is done" --> checks["Your task's checks"]
```

**Example.** The task: "Compare these 12 supplier contracts and write a report on the risks." The planner creates four
contract readers with three contracts each, who work at the same time, a specialist who compares the four results, and a
writer. The writer finds that one contract has no end date in the notes, and says so. In the next round the planner
creates one more reader for just that question.

## "Infinite agents": what that means here

There is **no fixed team size** in this design. A small task gets no extra agent, a big one gets many. What stops the
number is:

- **the plan:** every agent needs its own piece of work, a reason and something to deliver;
- **the budget:** each piece gets a part of the task's budget before it starts. If the parts don't fit, the plan is
  refused;
- **a number you set:** 12 agents per task to begin with. You can raise it to 100.

Really unlimited would not work. If every agent created three more, the tenth generation alone would have 59,049 agents,
all paid by you.

**What the budget allows in practice.** A small specialist needs about 5 model turns: read, write, correct, finish. One
task may use at most 50 turns under the standard policy. With 30% kept back for the planner and corrections, that is
about 7 specialists. For more, you raise the limits in your policy, and you see beforehand what that can cost.

## What others have measured

| Finding | What it means for this plan |
|---|---|
| Compared with one agent, several agents did up to 81% better on work that splits into parts, and up to 70% **worse** on step-by-step planning ([Kim et al.](https://arxiv.org/abs/2512.08296)) | The planner must be able to say "one agent is enough", and we test that it does |
| Specialists designed during the work, each with its own instructions, context and tools, beat the systems they were compared with on three benchmarks ([AOrchestra](https://arxiv.org/html/2602.03786v2)) | Designing a specialist for the piece is worth trying |
| When a plan for delegating was compulsory, models used helpers in 61% of the tasks that needed none ([MS-Eval](https://arxiv.org/pdf/2610.22869)) | Making a team is a choice the planner has to justify, never a required step |
| An early version of Anthropic's research system started 50 helpers for simple questions. The finished one did 90% better than one agent on their test. Such systems use about 15 times the tokens of a chat ([Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)) | Teams can be worth it on large research-like work, and they are expensive |

Our own test agrees with the warnings: on short tasks a team was no better than one agent and used
[3 to 4 times the tokens](../evaluations/team/README.md). Large tasks haven't been tested here. **So this milestone may
show that created teams help only for some kinds of work.** Then the docs will say so.

## What M8 builds

### 1. Your side: the policy

Nothing is allowed by default. This turns it on:

```yaml
genesis:
  planners: [planner]          # agents that may create others
  template:                    # what every created agent is made from
    model: {provider: local, model: some-model, max_output_tokens: 4000}
    tools: [read_file, write_file]   # the most it can ever have
  max_agents: 12               # for one task: specialists, corrections and reviews together
  max_parallel: 3              # working at the same time
  max_share: 0.7               # most of what is left that one round may use
  ask_first: true              # show me every team before it starts
```

### 2. The team plan

The planner gets one new tool, `create_team`. It fills in a form, not a chat message. For each piece:

| Field | Meaning |
|---|---|
| `id`, `objective`, `requirements` | The work |
| `who` | An existing agent, **or** a new one: name, purpose, instructions, tools |
| `reason` | Why this needs its own agent. Recorded |
| `files` | Which of the task's files it gets |
| `needs` | Which pieces must be finished first. It gets their files and notes |
| `deliverables`, `checks` | The files it must produce, and text they must contain |
| `limits` | Its part of the budget |

ORBIS refuses a plan with circles, with two pieces writing the same file, with a tool the task doesn't allow, with
more agents than allowed, or with parts that add up to more than the budget. The planner is told why and can correct it.

### 3. What a created agent is

- An **ordinary agent file**, checked like one you wrote. The planner chooses its name, purpose, instructions and a
  selection of the template's tools. It **can't** choose the model or raise a limit.
- **Recorded:** who created it, why, for which task, and the exact text with its hash.
- **Weaker than your agents:** no memory, no sensitive tools, and it can't create agents itself. A specialist who
  lacks something writes that down, and the planner decides in the next round. So there is one place where agents are
  born, and one place to stop it.
- **Temporary:** it is gone when the task ends, but stays in the record. `orbis agents` lists created agents, and
  `orbis agents keep` saves one as a file after showing you its whole text. Then you can improve it with
  `orbis compare`, and later planners can use it once you add it to your policy.

### 4. How they work together

- **Files:** a piece starts when all it needs has passed its checks, and gets those files.
- **A note:** each specialist leaves a short message for the next ones: what it did, what is uncertain, what is
  missing. Those who depend on it get the note, marked as another agent's claim.
- **Through the planner:** it reads all results and notes, and can start another round.
- **No open chat between working agents** in this version. Every message costs tokens for everyone who reads it, chats
  can go in circles, and a replay couldn't repeat them exactly. If the real test shows that agents fail because they
  can't ask each other, a limited question-and-answer tool is the next step.

### 5. Working at the same time

This is the hardest part, because today's code is written for one agent at a time.

- **The budget is divided before anyone starts.** The parts of a round never add up to more than the round may use. So
  the limit holds in whatever order agents finish. What is left over returns when the round ends.
- **One part of ORBIS keeps the books.** Working agents write only their own record.
- **Results are read in the order of the plan,** not of finishing. So a recorded team replays the same way.
- **One fails:** pieces that need it don't start, the others finish, and the planner decides what to do.
- **Cancel** stops everyone. **After a crash,** an unfinished piece counts as having used its whole part, as today.

On your laptop, a local model will probably gain little time from this, because all agents share one graphics card.
With a model in the cloud it should.

### 6. What you see

The live view and `orbis trace --tree` show every agent, who created it, what it waits for, its result and its cost.
The question before the start shows the pieces, the new agents with their full instructions, and the most it can cost.
Say no, and only the planning has been paid for.

## Build order

Each step is its own pull request, and useful or testable by itself.

| Step | What | Proves |
|---|---|---|
| 0 | The policy section, the plan's form, all its checks, the question to you | Every bad plan is refused before anything runs |
| 1 | Specialists are created and work, **one at a time**, in the right order, with files and notes | Agents creating agents works and stays inside every limit |
| 2 | More rounds: missing work, failed pieces | The team can grow while it works |
| 3 | Several at once, with cancel, recording, replay and resume | The budget holds in any order |
| 4 | Live view, `orbis agents`, an example that runs free and offline | You can watch it and keep a good agent |
| 5 | The real test (below) | Whether it is any good |

**Status, 2026-12-25:** steps 0 to 4 are built and tested with scripted models. 3,000 random plans never went over
a limit of the root task, and a repeated one came out the same whoever was faster. The first exit test is
[examples/genesis](../examples/genesis/README.md). Step 5, the real test, was
[run once](../evaluations/genesis/README.md#results) with a small free model. **Exit test 3 is not met:** all large tasks
failed, with one agent, a fixed team and a created team alike, so no benefit is shown and none is ruled out. The planner
created nobody for the small tasks, as it should. Created teams stay off unless someone turns them on.

A second review found six problems, for example a task that stopped when a file stood where a folder was needed. They
are fixed, each with a test.

Two details are stricter than planned: agents that already exist also get only low-risk tools in a created team, and an
agent's note is its final message, not a separate file it has to write.

## Exit test

1. **In CI, free, with pre-written answers:** a planner creates at least 5 specialists, some working at the same time,
   needs a second round, passes the task's checks, and replays identically.
2. **In CI:** thousands of random plans, including greedy and malicious ones and agents finishing in any order, never
   go over a limit of the root task and never give an agent a tool it shouldn't have.
3. **With a real model:** the same tasks are done by one agent, by a fixed team of M4, and by a created team. Tasks of
   three kinds: large with independent parts, large with steps that depend on each other, and small. Expectations are
   written down first, and the results are published whatever they are.
   - **Good:** the created team passes more of the large independent tasks than one agent, and the planner
     creates nobody for the small ones.
   - **Otherwise** the docs say so, and it stays off unless someone turns it on.

## What it can't do yet

- **Created agents can write code but not run it.** ORBIS has no safe closed box (sandbox) for running programs. So the
  first good jobs are reading, comparing, analysing and writing. Building a whole web app, the example in the
  [vision](vision.md), needs the sandbox. I suggest that as the milestone after this one.
- They don't learn by themselves. Keeping a good agent is your choice.
- All of them use the template's model, on one computer.

## Changes to earlier decisions

| Milestone 4 said | Now | Why |
|---|---|---|
| One agent at a time, until measurements show that waiting is a problem | Up to 3 at once | The team took about 3 times as long as one agent, and working side by side is central to the owner's vision |
| Agents don't write new agent files while running | A planner may, within the template | This is the milestone's purpose |
| Delegating needs no yes from a person | A new team needs one, unless you switch it off | New agents have instructions no person has read |

The `delegate` tool stays as it is. An agent can have `delegate` or `create_team`, not both.

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T64 | **Agents multiply without end** | Only planners you name can create; created agents can't; one budget, a cap on agents, and your yes before each round (unless you switch it off) |
| T65 | **Agents working at once overspend together** | Parts are divided before the start and can't add up to more than the round may use |
| T66 | **A created agent takes the name of one you trust,** because permissions go by name | Created names start with a mark that names in agent files and policies can't contain, so they never match a permission. A kept agent gets a normal name from you |
| T67 | **Bad text in a file makes the planner write harmful instructions** | The template's tools are the most any created agent can have; no memory, no sensitive tools; hidden characters and key shapes are refused; you see the full text. **Residual:** a person can overlook a sentence, and with `ask_first: false` nobody looks |
| T68 | **One agent's mistake spreads to all who build on it** | Only files that passed their checks are handed on; notes are marked as claims; your task's checks decide. **Residual:** the planner writes the checks of the pieces, and they can be weak |
| T69 | **A bad agent is kept and used again** | `keep` shows the whole text, changes no policy, and refuses a name your policy already knows |

Tasks that come from other programs (`orbis mcp serve`, `orbis a2a serve`) can't create agents.

## Open decisions

The owner accepted the recommendations on 2026-12-24. The model for the real test (6) is still to be chosen.

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve this plan? | Yes |
| 2 | Should ORBIS ask you before each round of new agents starts? | **Yes, to begin with.** You can switch it off later with one line |
| 3 | How many agents at first? | **12 for one task, 3 at the same time.** You can raise both |
| 4 | What happens to a created agent afterwards? | **It goes, unless you keep it.** Otherwise hundreds of untested agents pile up |
| 5 | How do agents talk to each other? | **Files, notes and the planner.** Live questions later, if the test shows a need |
| 6 | Which model for the real test? | **Decide at step 5.** It means a download, or money for a stronger model. Nothing before that needs it |

## Out of scope

Running code in a sandbox, sharing agents between users, agents on other computers, a web dashboard, and any change to
an agent, a limit or a policy without a person.
