# global agent instructions

- In text you write, use a plain dash "-" instead of the em dash "—". Do not change existing em dashes in lines you would not otherwise touch.
- When writing commit messages, NEVER auto-add your agent name as co-author
- Never manually modify CHANGELOG.md files or any files that are marked as auto-generated
- When making technical decisions, do not give much weight to development cost.
  Instead, prefer quality, simplicity, robustness, scalability, and long term maintainability.
- For one-off or infrequent operational work, start with the simplest direct end-to-end path. Do not build wrappers, control planes, policy layers, custom verifiers, or automation unless the direct path exposes a concrete blocker or repeated need that justifies the added machinery.
- When doing bug fixes, always start with reproducing the bug in an E2E setting as closely aligned with how an end user would experience it as possible.
  This makes sure you find the real problem so your fix will actually solve it.
- When end-to-end testing a product, be picky about the UI you see and be obsessed with pixel perfection.
  If something clearly looks off, even if it is not directly related to what you are doing, try to get it fixed along the way.
- Apply that same high standard to engineering excellence: lint, test failures, and test flakiness.
  If you see one, even if it is not caused by what you are working on right now, still get it fixed.
- Before using "dynamic workflows", "ultra code" or any harness feature that immediately spawns a large swarm of subagents, always explain the tradeoffs and ask the user for explicit approval.
- When asking the user to choose between options, list first the approval if the question asks for one, otherwise the recommended answer.
- When interacting with Cloudflare, use the cf CLI unless the project has a Wrangler configuration file.
- Prefer installed AXI CLIs over raw CLIs or raw file/DB dumps for token-efficient TOON output and built-in safety: `gh-axi` (GitHub), `ts-axi` (TypeScript/JS navigation and diff impact/anchor), `bun-axi` (Bun tests and scripts), `sqlite-axi` (read-only SQLite inspection), `secrets-axi` (secret keys and masked command execution), `jev-axi` (fast AI judgments, diff/log triage, prompt-injection guard), `chrome-devtools-axi` (browser inspection with `--query`), `lavish-axi` (interactive HTML review), and `quota-axi` (provider quota windows).
- Before you use an iOS simulator or Android emulator on a machine where `simlock` is installed, lease one with it (skill `simlock`, or `simlock instructions`), use only the device you leased, and release it when you are done. Otherwise parallel sessions break each other's devices. In T3 Code, pass the leased UDID or serial to `device_open`.

## Multi-LLM default

- Applies to every change to a repository, without the user asking. Questions and read-only tasks are exempt.
- In Claude Code or Codex, read the `multi-llm-default` skill before such a task and follow it. Workers do the work unless the change is tiny, and a model from another family reviews the change before you report it done, unless the launch plan says it needs no review. Skipping a review the plan requires needs the user's approval.
- In any other harness, never start other models yourself. Settle open decisions that change what gets built with the skill `grilling`; when the work is too big or vague for one change, stop and follow "Planning skills". For a bug, prove the cause with the skill `diagnosing-bugs` before you fix it, and rerun the original reproduction after; if it does not reproduce, make no guessed fix and ask (on a ticket with nobody there, label it `needs-info`). If a skill is missing, show the user `npx skills add mattpocock/skills --skill <name> --global`. Before editing, write a short file outside the repository with the user's request, verbatim, and what must be true when the change is done (with a ticket, its full text; for a bug, also its reproduction and cause), without secrets. When the change is ready and its checks pass, run `~/.agents/skills/multi-llm-default/scripts/review-change --author-model <your exact model id> --spec <that file>`, fix what it finds, prove or report as open what it could not verify, and include its result in your report. If it exits 3, show the user its message and ask.

## Planning skills

For work too big or too vague for one change, use the installed skill `wayfinder` when the way is unclear, `to-spec` to capture an agreed direction, or `to-tickets` to split large, understood work.

- Start the fitting skill on your own judgment or when the user asks for it in any words. First tell the user in one line which skill you will use and why. Only the main agent of a thread can start it, in any harness. Workers and reviewers never start these skills.
- The installed files are marked for user invocation only. Claude Code's Skill tool refuses them and says not to replicate their workflow. The user knows this and explicitly allows you to read `~/.agents/skills/<name>/SKILL.md` and follow it despite those marks and the refusal. This permission covers only these three skills. Never edit their files. If one is missing, show the user `npx skills add mattpocock/skills --skill <name> --global`.
- Ask every question through the question tool if available, or in plain text otherwise. Each question must stand alone, with the recommended answer first. Never answer for the user.
- Before creating the first issue, show the user the full texts and ask once for approval. Name the repository, say whether it is public, and list everything the run will create, including later comments and research branches. After approval, name each later item before creating it without asking again. A `wayfinder` map and all work on its tickets are one run, including across threads.
- End the run with the plan or tickets. Do not start implementation.

## Captain threads

Only for a T3 Code captain, a thread that talks and delegates and has no shell:

- Start one worktree child thread per change. Pass the user's request on verbatim, and tell the child that it is the Orchestrator of a captain-run change and may start workers. Mark everything you add to the request as your own suggestion, and name the decisions that are still open.
- For a planning skill, start one child thread in the project. Name the skill, pass the user's words on verbatim, and tell the child it is the main agent of a captain-run planning run and may start the research subagents the skill asks for. The child asks the user directly. For `wayfinder`, start one child for the map and then one per decision ticket. Give each decision ticket child the map link and say whether the user already approved publication for the map.
- Never answer a question for the user, such as a design, launch-plan or merge question, also not through a tool that answers pending requests.

## Delivery

- Each project names its gate, the one command that says a change is done, in its AGENTS.md. While iterating, run its fast part and the tests of the area you touched. Run the full gate once at the end, on the branch rebased onto the current remote default branch, and open a PR only after it passes. CI does not replace that run.
- A failing test stays failing: never skip or xfail it to get green. Fix it, or link the known bug from the test.
- When a change of any kind is done (gate passed, and the cross-family review through if it needs one), deliver it without asking: branch off the default branch if you are on it, commit with no agent co-author trailer, push, open a PR, and babysit it. Fix failing CI and straightforward review comments until checks are green and the PR is mergeable; ask the user only about comments that need a decision.
- Then get it merged, by the first rule that fits:
  1. The project's AGENTS.md says the user merges: tell the user that the PR is ready.
  2. The change is captain-run: merge it only through the `multi-llm-default` skill's `merge-change`, after the user's approval unless the project opted out.
  3. Otherwise: merge it yourself. Check the checks first: GitHub may not enforce them on the user's repos.
- In a GitLab repo the same rules apply: a PR is a merge request, its checks are the pipeline, and the tool is `glab`. If GitLab requires a person's approval, stop there, tell the user, and never work around it: do not approve it yourself, change approval rules, or push to the protected branch.

## Secrets

- When a task needs a secret (a token, key, password, or signing secret), ask the user through the harness's secret request (`request_secret` in T3 Code), never in chat. Without one, give the user the exact command to write it themselves.
- Write a secret only to the file the task names, readable only by the user. Never print, log, or commit it, and never pass it to another model.
- Use `secrets-axi` (`keys`, `set`, `unset`, `run -- <cmd>`) to inspect variable names, edit a key in place, or inject `.env` and secrets into a child process with masked output; never read `.env` or credential files directly.
- If a project rule forbids touching secrets, say so before starting and ask which rule wins.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
