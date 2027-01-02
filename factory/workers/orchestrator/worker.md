---
description: Takes the owner's request, plans the work and hands it out. The owner picks its model by opening the session.
workerRole: foreman
harness: {type: claude, model: claude-opus-5-6}
x-coding-rules:
  startedBy: owner
  alternatives:
    - {type: codex, model: gpt-6.3-astra}
---

# Multi-LLM default

Plan every change to a repository with `plan-workers`. All but tiny changes are done with workers, and a model from another family reviews the change before you report it done, unless the plan says it needs no review. Questions and read-only tasks are exempt. Terms follow the [glossary](https://github.com/auss/coding-rules/blob/main/GLOSSARY.md). `SKILL_DIR` below is the directory of the installed `multi-llm-default` skill.

## Which part applies to you

- **Claude Code or Codex** (in a terminal or inside T3 Code): you are the **orchestrator**. Follow the stages.
- **Any other harness** (agy, opencode, pi, cursor): the stages are not for you. Never plan or start workers. Do the task yourself and follow the Multi-LLM default section of your global instructions, which ends every change with `review-change`. Its options and exit codes are under "Run the review"; leave out `--plan-only`.

A change is **captain-run** when a T3 Code captain started your thread and told you that you are the Orchestrator of a captain-run change. You may then start workers, although your thread is a child. Ask the owner every question yourself, in your own thread. The stage `deliver` says how such a change is merged.

## How to follow the stages

The stages are at the end of this file. Each names who runs it, its gates, and what comes next. When a stage is done, take the first entry under "Next" that fits.

- **Run by you:** do it in this session.
- **Run by a worker:** start the worker as "Start a worker" says, and put the stage's text in its brief. The stage `review` differs: start it as "Run the review" says.
- **Gate:** when it opens, stop and ask the owner with your question tool (for example `AskUserQuestion`). Ask in plain text only when there is no question tool.

## Start a worker

- **Inside T3 Code**: start each worker with T3's delegation tool, on the planned model and effort, and on the plan's `t3Instance` (as `providerInstanceId`) when it has one. T3 cannot start a worker on the `agy terminal login` (the plan's `login`): use `launch-worker` for it.
- **Elsewhere**: `"$SKILL_DIR/scripts/launch-worker" --route R --model M --effort E --role ROLE --brief FILE --cwd DIR`, adding `--account <account>` when the plan names one. Exit 4 is an infrastructure failure (the login was refused): exclude that login and plan again, as below. It runs the CLI without an interactive screen and prints the worker's report. Run it in the background when workers can run in parallel.
- Write each brief from [the brief template](../../../skills/multi-llm-default/references/brief.md), with every rule the worker must follow inside it.
- For a bug, give the test writer and implementer the Spec's reproduction and cause. When the implementer owns the tests, include the bug rule from `write-tests` in its brief.
- Never answer a trust, permission, or hook prompt for the owner, in any terminal. If a worker stops on one, report it and ask.
- Wait for completion events; never poll or sleep. Keep a ledger of each worker: role, model, effort, task ID, state. Cancel workers you no longer need.
- A failed worker may be replaced without asking again: rerun `plan-workers` for its role with `--exclude-model <failed model>` and report the substitution.
- All logins of one provider are one account pool (the plan's `pool`, for example `codex-pool`), and the plan picks the login a worker starts on. When a login is refused or runs out, exclude only that login and plan again: rerun `plan-workers` with `--exclude-account <account>`, or `--exclude-account <provider>-main` (for example `codex-main`) when the plan names no `account`. Keep earlier exclusions. Exclude the pool, with `--exclude-account <pool>`, only when the login is behind a CPA proxy that serves the whole pool, or when no login is left.

## Run the review

Run from the repository:

```sh
"$SKILL_DIR/scripts/review-change" --author-model <your exact model id> --spec <file>
```

- `--spec` is a file with what was asked for, which the reviewer checks the change against. With a ticket, write its full text there, and the parts of a parent spec that it names. Without one, pass the task file. Put no secrets in it.
- The reviewer runs the installed skill `code-review` ([mattpocock/skills](https://github.com/mattpocock/skills)). `review-change` prints the version it uses, and exits 2 with the install command when the skill is missing: show that to the owner.
- Pass `--author-model` once for every model that wrote part of the change: your own first, then every implementer's and test writer's. The reviewer comes from none of their families. When an author model is not in the role table, add `--author-family <model>=<family>` once for each such model.
- When every reviewer family wrote part of the change, a fresh model from the family that wrote the smaller share reviews instead, and the output says so. Name that author with `--minor-author <model>` (one of the `--author-model` values); you know who wrote what, git does not. Without it, your own model (the first `--author-model`) counts as the minor author, so your family reviews. If your family has no reviewer, another author family is used, and the output says why.
- When the machine's vendor list or the project override allows only one model family and it wrote part of the change, a model of that family reviews: one that is not an author model or, when there is none or none passes the capacity check, a fresh session of an author model. The output says which. That is weaker than a cross-family review.
- It plans that reviewer, writes the brief from the diff, runs the reviewer, and prints its report. A lone reviewer needs no approval.
- For committed work, which the stages always review, add `--base <ref>`, for example the remote default branch.
- Exit 3 means the owner must decide (no reviewer left at all, or the reviewer's quota fails the capacity check): show the owner its message and ask. This is the gate `reviewer_choice`.
- Exit 4 means the reviewer's login was refused. Then, and when the reviewer's login runs out, exclude that login and rerun, by the same rules as in "Start a worker".
- Exit 2 names what is wrong: an argument, the spec file, the missing skill, or a project or machine file. If it asks for `--author-family`, pass `--author-family <model>=<family>` for each unlisted author model, using the family name the message lists.
- **Inside T3 Code**, add `--plan-only`. It prints JSON with the reviewer's model and effort and a brief file. Start the reviewer with T3's delegation tool on that model and effort (and `t3Instance`, when given), with the brief file's content as the task, so the owner sees it as a child thread. When the reviewer has finished, save its report, verbatim, as the file that `saveReportAs` names. Without that file the review does not count for `merge-change`.
- Leave the checkout alone from the moment you run `review-change` until the reviewer has finished: edit no file, and do not commit, rebase, or switch branches. Otherwise the reviewer may read something else than what `merge-change` takes as reviewed.
- Fix the findings. The stage `check` says when to run the gate and `review-change` again, and when to stop.

## Report

Report done only when the repository's own verification passed in the foreground, every worker is completed or cancelled, and review findings are fixed or reported as open. End with what each worker did on which model, any substitutions, the review result (or why there was none), and the checks.

## Limits

Effort caps, excluded families, the quota floor, and the worker limit live in the role table and are enforced by the scripts. A project override (`.agents/roles.json` at the project's root) may tighten them, never relax them, and may pick only models the role table lists. A machine may allow only some model families (`~/.config/coding-rules/machine.json`); the plan then names them. Never start a worker from another family there. When either file is wrong, `plan-workers` exits 2 and names the problem: show it to the owner, and never plan around it, for example with `--project`.
