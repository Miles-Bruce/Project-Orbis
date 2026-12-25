# Milestone 11: agents that ask each other

> Status: **accepted** 2026-12-25 ([D-034](decisions.md)). Steps 1 to 4 are done, and it is off unless you switch it on. Not in a
> published version yet.

## The idea in one minute

In a created team, agents hand each other files and a short note. If the note leaves something open, the next agent has
to guess. With this milestone it can **ask the agent whose work it builds on**, and that agent still remembers what it
read and why it decided something.

**Example.** One agent reads twelve contracts and writes a table. The next one writes the report and sees "end date: open"
for one contract. Today it guesses, or the planner starts a new round. Now it asks: "Is there no end date in contract 7,
or could you not read it?" The first agent answers: "The contract says it runs until one side ends it."

```mermaid
sequenceDiagram
    participant A as Contract reader (finished)
    participant O as ORBIS
    participant B as Report writer (working)
    A->>O: files and note, checks passed
    O->>B: files and note
    B->>O: question for the contract reader
    O->>O: allowed? enough budget?
    O->>A: its own conversation, then the question
    A->>O: answer in a few sentences
    O->>B: the answer, marked as a claim
```

## The rules

| Rule | Why |
|---|---|
| Off unless your policy says so: `genesis: max_questions: 2` | More talk costs more, and we haven't measured yet whether it helps on tasks that weren't built for it |
| An agent can ask **only those whose work it builds on** | They have finished. So nobody waits in a circle, and a recorded team can be repeated exactly |
| With `ask_planner: true` it can also ask **the planner who made the team**, out of the same number of questions | The planner waits while its team works, so the same holds for it. This has its own switch, because the planner's conversation is often the longest, so its answers cost the most |
| The one who asks pays: one of its turns, and at most half of the budget it has left | A talk can't use up the task's budget, and the agent can still finish |
| One question, one answer in text. The asked agent can't use a tool or change its files | Its checked work stays as it was checked |
| Every question starts from the same point. The asked agent doesn't see the others, and the planner never learns that it was asked | It makes no difference who asks first |
| The answer is marked as another agent's claim | It can be wrong. Your task's checks still decide |

This is a question, not a chat. Milestone 8 left out an open chat, because every message costs tokens for everyone who reads
it, chats can go in circles, and a replay couldn't repeat them. Those reasons still hold.

## Build order

| Step | What | State |
|---|---|---|
| 1 | Ask the agents you build on. Budget, trace, live view, record and replay | Built, tested with pre-written answers only |
| 2 | An example that runs free and offline, and the questions and answers on the page of `orbis open` | Built: [examples/genesis](../examples/genesis/README.md) |
| 3 | Ask the planner: "What did you mean by …?" It waits while its team works, so it can answer | Built, tested with pre-written answers only |
| 4 | A first real test: the same team with and without questions ([method](../evaluations/questions/README.md)) | Done, with a small free model: with a missing fact, 8 of 10 teams passed if they could ask, and 0 of 10 if not. Nobody asked without need |
| 5 | The test that decides about the default: large tasks that weren't built for questions | |

## Exit test

1. **Free, in CI:** random teams that ask random questions never go over a limit of the root task, and a repeated one comes
   out the same whoever was faster.
2. **With a real model:** teams with questions pass more of the tasks than teams without, or make fewer mistakes, for at
   most a third more tokens. **Otherwise it stays off by default,** and the docs say so.

## What it can't do

- **Agents that work at the same time can't ask each other.** Who has got how far would depend on the computer's speed.
- **The asked agent can't look something up again.** It answers from what it remembers.
- **Asking again and again doesn't build a talk.** Each question must say all that is needed.
- **The planner can't change the plan in an answer.** If an answer shows that the plan is wrong, the agent has to say so in its
  note, and the planner can start another round.
- **It isn't free.** An answer reads the asked agent's whole conversation again. For a long one that is thousands of tokens.

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T75 | **Agents talk without end, or spend the budget on talking** | Off by default; a fixed number of questions for each agent; only backwards, so never in a circle; each answer is counted, and may use at most half of what the asking agent has left |
| T76 | **A question or an answer carries bad instructions** | Both are marked as data from another agent. The asked agent can only write text, and the asking one keeps its own tools and limits. **Residual:** the asked agent may repeat something that the asking agent didn't get, and a planner may know more than files, such as notes from its memory. Both work on the same task, for the same person, with low-risk tools |

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve this plan? | **Yes,** accepted on 2026-12-25 (D-034) |
| 2 | Off by default until the real test? | **Yes** |
| 3 | Test it on your computer with a free model? | **Done** on 2026-12-25. The test of step 5 would need a new question |
