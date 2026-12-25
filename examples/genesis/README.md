# Agents that create agents

A buyer has three offers for 40 chairs, each written differently ([task.yaml](task.yaml)). A **planner** splits the work,
creates a specialist for each kind of it, and the specialists build on each other's files.

1. The planner proposes a team of six pieces. ORBIS shows you all of it and asks for your yes.
2. Three readers, all made from the new agent `offer-reader`, read one offer each, **at the same time**.
3. When they are done, a `cost-calculator` and a `rules-checker` start side by side, and then a `report-writer`.
4. The reader of the third offer left a note: its prices are in dollars. The calculator **asks that reader** whether the
   delivery is in dollars too. It is, so the calculator doesn't compare this offer, and the report has no recommendation yet.
5. The planner reads the notes and asks for a **second round**: a new `currency-converter`, and the report-writer again.
   You are asked again. Then the report is complete, and the task's checks pass.

## Try it (free, offline)

From the repository's top folder, in a terminal (without someone to say yes, no team starts):

```bash
orbis run examples/genesis/task.yaml --agent examples/genesis/agents/planner.yaml \
  --policy examples/genesis/policy.yaml --script examples/genesis/script.yaml --live --record
orbis trace <run id> --tree               # who was created by whom, who waited for whom, what it used
orbis agents                              # the five agents that were created
orbis agents keep <run id> offer-reader   # read one's full text, and keep it as a file
```

Replay it from the recording it printed: the same command with `--replay <recording>` in place of
`--script examples/genesis/script.yaml --record`. A replay asks nobody.

| Rule | Where |
|---|---|
| Who may create agents, how many, and what they are made from | [policy.yaml](policy.yaml), the operator's file |
| Whether agents may ask each other, and how often | `max_questions` in [policy.yaml](policy.yaml) |
| One budget for everyone, divided before a round starts | `limits` in [task.yaml](task.yaml) |
| A created agent gets low-risk tools only, and can't create agents | enforced by ORBIS |

**What a scripted run does not prove:** every agent's lines are written in advance ([script.yaml](script.yaml)). The run
shows that ORBIS checks the plan, starts agents in the right order, and passes files, notes and costs around correctly.
It doesn't show that a real model would plan a good team, or that a team beats one agent.
