# Jev decides whether a change needs a review and tests, not only its tier

The multi-LLM default applied to "every code change" without defining one, so an orchestrator planned two workers and a reviewer for an ADR, and `plan-workers` added a test writer whose only possible output was tests pinning document wording. The glossary now defines a code change, and the orchestrator runs `plan-workers` for every change to a repository, not only for code. In the same call that picks the tier, Jev answers two more questions against owner-maintained rule text in `roles.json`: does the change need a cross-family review (a code change does, unless the edit cannot change behavior; other changes do not), and does it have behavior a test can check. Only a "no" with confidence at least 0.9 counts. It drops the reviewer, or it drops the test writer and takes `testsFirst` candidates out of the implementer pool (ADR 0004), and the launch plan says so. Any other answer keeps them. Delivery (branch, PR, merge) no longer depends on the term: every change that passes the gate is delivered.

This widens [ADR 0009](0009-jev-picks-the-tier-code-picks-the-worker-and-account.md) (Jev answers three questions, not one) and [ADR 0006](0006-workers-by-default.md) (the tier applies to every change, not only code). It amends [ADR 0005](0005-scripts-decide-only-claude-and-codex-orchestrate.md): harnesses that do not orchestrate run `review-change` after every change, not only after a code change.

## Considered options

- **A file-type rule (docs are exempt, code is not).** Rejected: an agent runs skills and run books unattended, so a one-line `RUN.md` step needs review while a comment-only edit in a script does not. The line is about whether the edit can change behavior, which file types do not show.
- **A `--drop-role` flag the orchestrator passes.** Rejected: it puts the judgment back on the orchestrator, which in that case invented tests to fit the plan instead of questioning it, and it would let an orchestrator drop the test writer from real code.
- **Ask Jev at review time, from the diff.** Rejected: ADR 0009 sends Jev only the Request and Spec, and a second call would send code to typesafe.ai.

## Consequences

- The orchestrator may always add a reviewer or a test writer. Dropping a reviewer or test writer that Jev's answer requires needs the owner's approval in the launch plan.
- A review or tests answer below 0.9 is not a skip: it keeps the reviewer or test writer. Jev is skipped only when it does not answer (no key, an error). Then the orchestrator decides both questions itself and records each decision in the launch plan: it runs `review-change` unless the change is not a code change under the glossary definition, and passes `--no-tests "<why>"` to drop the test writer. The owner approves both with the plan. No flag drops a reviewer.
- The planning-time answer is not final in one direction: if a change planned as needing no review grows to touch code, the orchestrator runs the review anyway and says so in its report.
- The tier applies to every change, so a large docs rewrite may get workers even when it needs no review.
- Harnesses that do not orchestrate (agy, opencode, pi, cursor) never call Jev and review every change.
- The glossary and ADRs are not code, so a change to them alone needs no review, even though agents follow them.
