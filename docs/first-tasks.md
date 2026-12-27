# First tasks

Small, real pieces of work for people who are new here. Each one is open unless an
[issue](https://github.com/Miles-Bruce/Project-Orbis/issues) says that someone has started. Open an issue to say that you take one. Then nobody
does the same work twice.

Read [CONTRIBUTING.md](../CONTRIBUTING.md) first: how to set up, how to run the tests, and why each commit needs a sign-off
(`git commit -s`). All tests run offline and cost nothing.

## Without writing code

### 1. Try the page where we can't

**Why:** the page of `orbis open` is tested in Chromium, Edge, Firefox and WebKit by a program. Nobody has tried it in Safari itself or with a
screen reader.
**Do:** follow [Try it](../README.md#try-it-in-two-minutes) with Safari, or with VoiceOver, NVDA or Orca. Start the example task
and open one agent.
**Done when:** an issue says what you used, what worked, and what you could not do or hear.

### 2. Try ORBIS on a Mac

**Why:** the automatic tests run on Linux and Windows only.
**Do:** set up as in CONTRIBUTING.md and run `python -m pytest`.
**Done when:** an issue holds the last lines of the result, your macOS version and your Python version. If all is well, a pull
request can add a Mac to [ci.yml](../.github/workflows/ci.yml).

### 3. Commands that work in PowerShell

**Why:** long commands in the documentation are split with `\`, which works in bash but not in Windows PowerShell.
**Where:** [guide.md](guide.md), [page.md](page.md) and the README files in [examples/](../examples/).
**Done when:** a reader on Windows can copy every command. One way is to write each on a single line.

## A little code

### 4. The bars in dark mode

**Why:** on the page, the unused part of the "Tokens" and "Model turns" bars is bright white in dark mode, at least in Chromium.
**Where:** `.meters progress` in [page.css](../src/orbis/page_files/page.css).
**Done when:** the bars fit both light and dark mode in Chromium and Firefox. A picture of each in the pull request is enough.

### 5. A check for the length of a text

**Why:** "at most 200 words" is a common wish, and no [check](guide.md#writing-your-own-agents-and-tasks) can test it well.
**Where:** the checks are described in [contracts.py](../src/orbis/contracts.py) (see `FileContainsAll`) and carried out in
[verify.py](../src/orbis/verify.py).
**Done when:** a task can say `type: file_word_count` with `min`, `max` or both, wrong settings are refused, there are tests in
[test_verifiers.py](../tests/test_verifiers.py), also for an empty and a missing file, and the manual lists it.

### 6. Another local model server

**Why:** ORBIS should work with any server that speaks the OpenAI-compatible format. With a real model, we have only tried Ollama.
**Where:** copy [examples/local/](../examples/local/) for LM Studio, vLLM or llama.cpp's server.
**Done when:** the `hello-file` task runs with your files, and a short text says how to start the server and which model you used.
A run that fails honestly is a result too.

### 7. An example from your own work

**Why:** real jobs show best what ORBIS is good for.
**Where:** a new folder in [examples/](../examples/), like [hello-file](../examples/hello-file/), with a task, an agent and a script of
prepared answers. No private data.
**Done when:** it runs free and offline, and its checks fail if the result is wrong.

## Bigger: please propose it first

Open an issue with a short plan before you build one of these.

- **Export of the record to OpenTelemetry,** so that organisations can see runs in the tools they have.
- **A command that removes old runs.** Today you delete the state folder by hand. Evidence must not disappear by accident.
- **A run of our [evaluations](../evaluations/) with a stronger model.** Each folder's README says how to run it. Write down before the
  first run what you expect.
