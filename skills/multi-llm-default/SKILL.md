---
name: multi-llm-default
description: Multi-LLM default for every change to a repository. Use for every task that changes files in a repository, code or not, and whenever you are about to hand work to another model.
---

<!-- By bin/build-factory from factory/. Never edit this file by hand: edit factory/ and run bin/build-factory. -->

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
- Write each brief from [the brief template](references/brief.md), with every rule the worker must follow inside it.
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

## Stages

Start with `specify`.

## Stage: specify

Settle what to build and write the task file before planning.

Run by: you

Look up the facts yourself, including what the code and ticket already tell you.

If the work is too big or too vague for one change, stop. Ask the owner to run `/wayfinder` when the way is unclear, `/to-spec` to capture an agreed direction, or `/to-tickets` to split large, understood work. Only the owner can start these three skills.

For a clear request or ticket, write the task file without asking the owner.

When a decision that changes what gets built is still open, load the installed `grilling` skill and have the owner settle it before you plan. Use the skill only on those points. Ask each round, and the confirmation the skill ends with, through your question tool instead of as chat text, which the owner may not see. Each question stands alone, with the recommended answer first. When a round has more questions than one call of the tool takes, make more calls. Never settle such a decision yourself and only mention it in the launch plan. A captain's suggestion does not settle it either.

For a bug, where behavior differs from what was intended, use the installed `diagnosing-bugs` skill through the proven cause. Start with the way the user encounters the bug, then minimize the reproduction. Keep throwaway reproductions and debug output out of the repository. The fix comes after planning. In the Spec, record the original reproduction command, the minimal reproduction, the expected and actual results, the cause with evidence, and what must be true after the fix. If diagnosis points to a design problem, write a normal Spec for the design change and ask the owner first if it changes behavior they rely on.

If the bug cannot be reproduced, explain what you tried and what you need to continue diagnosis. The fix requires a proven cause. When nobody is available to answer a required question, state what is open and stop. On a ticket, add `needs-info` and comment with the questions.

If a needed skill is missing, show the owner `npx skills add mattpocock/skills --skill <name> --global`.

### Write the task file

Write a short Markdown file, outside the repository (for example in your scratch directory), with these two sections, Request first:

```markdown
## Request
<the owner's request, verbatim>

## Spec
<what must be true when the change is done, one line each, so that somebody else can check it>
<a few lines: the files you expect to change, the blast radius, any migration, concurrency, security-sensitive path, or public interface>
```

Only these two sections are sent to Jev (typesafe.ai), which picks the task's tier and decides whether the change needs a review and tests. The Request runs up to the `## Spec` heading, so headings inside a pasted request are kept; put anything else after the Spec, where it is not sent. Put no secrets in either. Without a ticket, this file is also the spec that the review checks the change against.

Result: The task file with Request and Spec.

**Gate `owner_questions`** opens when: The owner is available and only they can answer a question needed to specify the change.
- Do: Ask the open questions needed to finish the Spec or reproduce the bug.
- Answers: The owner's answers or the information needed to continue.

Next:
- `plan`: The task file is ready.
- `end` (finished): The work is too big or too vague for one change, or required answers are unavailable, including for a bug that cannot be reproduced.

## Stage: plan

Print the launch plan and get it approved when needed.

Run by: you

### Print the launch plan

```sh
"$SKILL_DIR/scripts/plan-workers" --task FILE [--author-model M] [--no-tests WHY] [ROLE ...]
```

It reads the task file, the role table, the project override, and live quota, and prints the launch plan. The plan's first note names the tier:

- `tiny`: you work alone, with no implementer.
- `implementer-routine` or `implementer-hard`: the plan adds that implementer. You coordinate, integrate, and verify.

The tier binds. You may move a task up (tiny to routine, routine to hard) by passing the higher implementer role with `--raise-reason "<why>"`; the reason appears in the plan. `plan-workers` rejects moving a task down.

The `review:` note says whether the change needs a cross-family review:

- `review: none`: it needs none. You may still review.
- `review: required`, or no `review:` note: it needs one. No flag drops it: skipping it needs the owner's approval, asked for at the gate `launch_plan`.
- `review: Jev skipped`: you decide. A code change under the glossary definition needs a review; other changes do not. When in doubt, it does. Write your decision and the reason under the launch plan you show the owner at the gate.

Add the other roles you need:

- `test-writer`: the change has behavior to test and needs new tests. For a tiny bug, the orchestrator writes the test in `change-alone`. Never ask for tests that only pin the wording of a document.
- `scout`: read-only research or code exploration.

The `tests:` note says whether the change has behavior a test can check. After `tests: none` no test writer is added and no implementer that works tests first is planned; you may still ask for a `test-writer`. After `tests: required`, or without a `tests:` note, dropping a test writer from the plan needs the owner's approval, asked for at the gate. After `tests: Jev skipped`, you decide: when the change has no behavior to test, pass `--no-tests "<why>"`, and the plan shows your reason to the owner. `plan-workers` refuses `--no-tests` when Jev answered.

When Jev has no key, fails, is unsure, or finds no listed tier, it is skipped and the tier is yours to pick: pass the implementer role yourself. Without one, `plan-workers` exits 2 and says so; with one, the plan's first note says `Jev skipped` and why. You may work alone only when the change is at most about 20 lines in one or two files and touches no schema migration, concurrency, security-sensitive code, or public interface. When in doubt, it is not tiny. Use `implementer-routine` when the change is specified and the files are known, and `implementer-hard` for an unclear blast radius, concurrency, migrations, security-sensitive paths, or work that already failed once.

Pass `--author-model` with your own model id, so workers and the reviewer avoid your family. If the plan notes that no cross-family reviewer is left, it names the same-family fallback reviewer; the owner approves that with the plan. That reviewer defaults to your family, because you delegate the code and so usually write the smaller share. If a planned worker will write less than you, rerun `plan-workers` with `--minor-author <that worker's model from the plan>`. Do not pick models yourself and do not edit either table. The finished change still goes through the stage `review`.

When only one model family is allowed, by the machine's vendor list or by the project override, no other family can review or write the tests. The plan then takes both from that family, and its notes say so. Each is a model that is not an author model, or else a fresh session of an author model. A test writer is never a planned implementer's own model, and with no implementer in the plan you make the change yourself, so then no author model writes the tests. A review by a fresh session of an author model is weaker than a cross-family review.

### Get one approval

A plan without workers needs no approval, unless you made a decision Jev was skipped for (the review, or `--no-tests`), or you ask to skip a review or tests the plan requires. Otherwise ask once. Put the launch plan, as printed, in the question, because the dialog may hide your earlier text. List approve first and reject second. A `Quota unknown:` block is information for the owner: leave it in the plan, and ask no extra question about it. A plan over the worker limit says so, and the owner must approve that explicitly.

Result: The launch plan - the tier, the workers it names, and whether the change needs a review and tests.

**Gate `launch_plan`** opens when: The plan starts any worker other than a lone reviewer, you made a decision Jev was skipped for (the review, or --no-tests), or you ask to skip a review or tests the plan requires.
- Do: Show the launch plan as printed and ask the owner to approve or reject it.
- Answers: approve, or reject with or without what to change.

Next:
- `specify`: launch_plan is reject and changes what to build.
- `plan`: launch_plan is reject and says what else to change.
- `end` (finished): launch_plan is reject without a change. Nothing is started.
- `scout`: The plan names a scout.
- `write-tests`: The plan names a test writer.
- `implement-hard`: The plan names implementer-hard.
- `implement-routine`: The plan names implementer-routine.
- `change-alone`: The plan names no implementer.

## Stage: scout

Research a question or explore the code, read-only.

Run by: a worker, role scout

Put this in the brief:
> Research the question or explore the code, read-only.

Next:
- `end` (finished): The owner asked only for research.
- `write-tests`: The plan names a test writer.
- `implement-hard`: The plan names implementer-hard.
- `implement-routine`: The plan names implementer-routine.
- `change-alone`: The plan names no implementer.

## Stage: write-tests

Write the failing tests that the implementer must make pass.

Run by: a worker, role test-writer

Put this in the brief:
> Write the failing tests for the behavior the change must have. Write none that only pin the wording of a document.
>
> For a bug, make the first test the minimal reproduction and show that it fails for the cause in the Spec before fixing it. If no test can reach the bug, explain why and leave out the test.

Next:
- `implement-hard`: The plan names implementer-hard.
- `implement-routine`: The plan names implementer-routine.
- `change-alone`: The plan names no implementer.

## Stage: implement-routine

Make a specified change in known files.

Run by: a worker, role implementer-routine

Put this in the brief:
> Make the change. When a test writer ran first, its failing tests are your acceptance criteria: make them pass without editing them.

Next: `check`

## Stage: implement-hard

Make a change with an unclear blast radius or a sensitive path.

Run by: a worker, role implementer-hard

Put this in the brief:
> Make the change. When a test writer ran first, its failing tests are your acceptance criteria: make them pass without editing them.

Next: `check`

## Stage: change-alone

Make a tiny change without an implementer.

Run by: you

Make the change and verify it yourself. For a bug, follow the regression test rule in `write-tests` yourself before fixing it.

Next: `check`

## Stage: check

Integrate the work, fix what is wrong, and run the repository's checks.

Run by: you

Integrate the work, verify it, and fix what is wrong, review findings included. Go on when the change is ready and its checks pass.

- For a bug, rerun the original reproduction from the Spec and confirm the expected result. Remove temporary debug output.
- Before a review starts, commit the change on its own branch, rebase it on the current remote default branch, and run the project's full gate on that commit. Start the review only when the gate passed.
- After any later code change (the glossary's **Code change**), however small, run the gate again and have the change reviewed again. That includes a fix for a review finding, a fix for CI, and a rebase that brings in code.
- Make at most two rounds of review fixes. When the review after the second round still needs a code change, stop at the gate `fix_rounds`.
- The review also lists the requirements it could not verify. Prove each one yourself, for example by running the change or checking the machine, or report it as open.
- Skip the stage `review` only when the plan says `review: none`, or the owner approved skipping it.
- If work planned with `review: none` grows to touch code (the glossary's **Code change**), review it anyway and say so in your report.

**Gate `fix_rounds`** opens when: The review after the second round of review fixes still needs a code change.
- Do: Show the owner the open findings and what the two rounds changed, and ask how to go on.
- Answers: one more round of fixes, deliver with the findings reported as open, or stop.

Next:
- `end` (finished): fix_rounds is stop.
- `deliver`: fix_rounds is deliver with the findings reported as open.
- `review`: The change needs a review and has not had one, or code changed since the last review.
- `review`: The change was planned without a review, grew to touch code, and has not had a review.
- `deliver`: No review is needed, or its findings are settled, no code changed since the last review, and each requirement it could not verify is proven or reported as open.

## Stage: review

Review the finished change against its spec and for bugs, with a model from a family that wrote none of it.

Run by: a worker, role reviewer

`review-change` writes the brief, from [references/review.md](references/review.md).

Result: Findings with file, line and severity, or "no findings", and the requirements it could not verify.

**Gate `reviewer_choice`** opens when: review-change exits 3.
- Do: Show the owner the message review-change printed and ask how to review.
- Answers: The owner's decision on who reviews, or that this change goes without a review.

Next:
- `check`: There are findings or requirements it could not verify.
- `deliver`: There are no findings and every requirement is verified, or the owner decided that the change goes without a review.

## Stage: deliver

Report, open the PR, and see it merged.

Run by: you

Follow the Delivery section of your global instructions. A later code change, also one for CI or a PR comment, goes back to the stage `check`.

### Merge a captain-run change

Merge a captain-run change only with `merge-change`: never with `gh`, `glab`, a T3 tool, or auto-merge. When the project's AGENTS.md says the owner merges, the gate `owner_merge` applies instead.

1. Wait until the PR is green and mergeable.
2. Ask the merge question, at the gate `captain_merge`. When AGENTS.md on the default branch has the line `Captain-run changes merge without asking the user.`, ask nothing and go on with step 3.
   - Use the blocking question tool, with this as the only question in the dialog.
   - The question stands alone, because the owner may see nothing else. It lists the review findings with how each was settled, and every commit made after the last review, or says that there are none.
   - Write its text to a file outside the repository first, and ask exactly that text: `merge-change` compares the two.
   - Its last line is exactly `Merge <PR URL> at commit <full sha>?`, with the full 40-character SHA of the PR's head.
   - The options are `Merge` first, then `Hold`, with exactly these labels.
3. Run this in the checkout of the change, with the same URL and SHA as in the question. Leave out `--question` only when the project opted out:

   ```sh
   "$SKILL_DIR/scripts/merge-change" --pr <PR URL> --commit <full sha> --question <file>
   ```

   - Exit 0: it is merged.
   - Exit 2: a command failed or an argument is wrong. Fix the cause and run it again.
   - Exit 3: refused, and the message names the reason. Settle that reason, never work around it. When the PR's head changed, ask the merge question again.
   - Exit 4: the forge has accepted the merge but not finished it. Run it again later.

`merge-change` refuses code that has no review. When the owner decided that a code change goes without one, tell them to merge it on the forge.

**Gate `owner_merge`** opens when: The project's AGENTS.md says the owner merges.
- Do: Tell the owner that the PR is ready to merge.
- Answers: merged, or what to change first.

**Gate `captain_merge`** opens when: The change is captain-run, its PR is green and mergeable, and the project neither opted out of the question nor says that the owner merges.
- Do: Ask the merge question as described above.
- Answers: Merge, Hold, or what to change first.

Next:
- `check`: Code must change, or changed since the last review.
- `end` (finished): The PR is merged, or the owner left it open.
