# The review checks a change against its spec, with an installed skill

The reviewer got only a free-text goal, so no stage compared the result with what the owner asked for, although the tickets already had acceptance criteria. Now `review-change` requires the spec as a file, and its brief tells the reviewer to run the installed `code-review` skill from [mattpocock/skills](https://github.com/mattpocock/skills) on it. That skill checks the change against the spec and against the repository's standards, in two separate sub-agents. Our brief adds only what is ours: look for bugs, run the checks, stay read-only, and list what could not be verified. The orchestrator then proves those requirements itself in the stage `check`, or reports them as open.

We tested this on 2026-12-24 with three merged changes of this repository. In a copy of each we removed the work for one acceptance criterion and added one behavior nobody asked for; the tests still passed.

| Reviewer's instructions | Model | Planted problems found |
|---|---|---|
| The old brief, without the spec | Gemini | 2 of 6 |
| Superpowers' task reviewer prompt | Gemini | 6 of 6 |
| The spec prompt of `code-review` | Gemini | 6 of 6 |
| The whole `code-review` skill, one change per model | Sol, Opus, Gemini | 6 of 6 |

Superpowers' reviewer raised no false alarm on the three unchanged originals. The whole skill also ran, with its sub-agents, through `launch-worker` on Codex and Claude.

## Considered options

- **Copy a proven prompt into our brief.** Rejected: the copy misses the author's updates.
- **Superpowers' task reviewer.** Rejected: it is a template inside a larger workflow, not a skill that can be called, so using it means a copy or a path to an internal file.
- **A separate verifier worker before the review.** Rejected: the skill already keeps the spec check apart from the code check, and one reviewer found all the planted problems.
- **Keep `--goal` next to `--spec`, or make the spec optional.** Rejected: agents would leave the spec out, and the reviewer would guess the intent again.

## Consequences

- The change under review is now `git diff --merge-base`, as the skill reads it. With a plain `git diff` against a base that had moved on, the brief and the skill described different changes.
- The skill must be installed on every machine. Without it `review-change` stops and prints the install command.
- An update of the skill can change the quality of reviews without a change here, so `review-change` prints the version it uses (the start of the file's SHA-256).
- One review uses more quota, because the skill starts two sub-agents. They are of the reviewer's own family.
- The test is small: three changes of one repository, one run each. The old brief had no spec, so the spec itself may explain much of the gain. One criterion in the first two rounds had a hint left in a test file.
- False alarms were not measured for `code-review`. It also reports judgement calls on style, which the orchestrator has to weigh.
- Codex's read-only sandbox has no writable temporary folder, so a reviewer there may be unable to run the repository's tests. The stage `check` runs them anyway.
