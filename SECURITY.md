# Security policy

ORBIS exists to keep AI agents inside limits, so a way around those limits is a security problem, and we
want to hear about it.

## Reporting a vulnerability

**Please do not open a public issue, discussion or pull request about a vulnerability.**

Report it privately through GitHub: open this repository's **Security** tab and choose
**Report a vulnerability**. Only you and the maintainers can see the report.

Please include:

- what an agent, task file, MCP server or other input can do that it shouldn't;
- the ORBIS version (`orbis version`) or commit, your operating system and Python version;
- the smallest task, agent and policy files that show it, or the steps to reproduce it;
- whether you have told anyone else.

Never include real API keys or private data in a report. Made-up values are enough.

## What to expect

ORBIS is a small, pre-alpha, volunteer project, so there is no guaranteed response time. We will
acknowledge your report, keep you updated, and credit you when a fix is published, unless you would rather
not be named. Please give us a reasonable chance to fix a problem before you talk about it publicly.

## Supported versions

Only the newest [release](https://github.com/Miles-Bruce/Project-Orbis/releases) and the `main` branch get security fixes. There are no
fixes for older versions, so please update.

## What counts

In scope, for example:

- a task, agent genome or model reply that gets a tool, permission, path, budget or time limit the
  operator's policy does not allow;
- reading or writing outside a run's workspace (path escapes, links, junctions);
- `orbis apply` changing files it should not, or overwriting your own changes;
- an API key or other configured secret reaching the trace, a recording, an evidence bundle, or an MCP
  server it wasn't given to;
- a run marked `succeeded` without its verifiers passing;
- an edited trace, checkpoint or evidence bundle that the tamper checks fail to detect, where the docs say
  they should detect it;
- a sensitive tool call that runs without a person's approval;
- any network access during tests or replay.

Known limits, already documented and not vulnerabilities in themselves (see the README's
"Known limitations" and [docs/threat-model.md](docs/threat-model.md)):

- the trace is tamper-*evident*, not tamper-*proof*: someone who can write to `.orbis/orbis.db` can rebuild
  the whole chain;
- an MCP server runs with your permissions; ORBIS controls which tool calls are made, not what the server
  program does inside;
- whatever is in a prompt is sent to the model provider you chose;
- evidence bundles are not signed.

A way to break one of those limits beyond what the documentation describes is still worth reporting.
