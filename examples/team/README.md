# A small team

Three agents make one short report. The person writes one task ([task.yaml](task.yaml)); the team can't go
beyond its limits, tools or checks.

1. The **coordinator** can't write files. It hands the writing to the **builder** with the `delegate` tool.
2. The builder works in its own workspace. Its report comes back only because its checks passed.
3. When the coordinator says it is done and the machine checks pass, ORBIS starts the **reviewer**. It sees
   `data.csv`, `report.md` and the criteria, and nothing else.
4. The first report names the wrong region. The reviewer's finding goes back to the coordinator, which asks for
   a correction. The second review passes, and so does the task.

## Try it (free, offline)

From the repository's top folder:

```bash
orbis run examples/team/task.yaml --agent examples/team/agents/coordinator.yaml \
  --policy examples/team/policy.yaml --script examples/team/script.yaml --record
orbis trace <run id> --tree             # who did what, why, and what it used
orbis trace <run id> --tree --verify    # every run's trace, and the links between them
```

Replay the whole team from the one recording it printed: the same command with
`--replay <recording>` in place of `--script examples/team/script.yaml --record`.

| Rule | Where |
|---|---|
| Who may help whom, how many child runs, how deep | [policy.yaml](policy.yaml), the operator's file |
| One budget: helpers and reviews are paid from the task's limits | `limits` in [task.yaml](task.yaml) |
| A helper gets no tool that the task doesn't allow | `allowed_tools` in the task |
| The reviewer can't work on the task, and is never the only check | enforced by ORBIS |

**What a scripted run does not prove:** the agents' lines are written in advance ([script.yaml](script.yaml)).
The run shows that ORBIS passes work, files, findings and costs around correctly. It doesn't show that a real
model would delegate sensibly, that a real reviewer would notice the mistake, or that a team beats one agent.
