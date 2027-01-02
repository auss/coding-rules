# Worker brief

Write every worker brief in this shape, keeping the first line exactly as shown: the weekly scoring uses it to compare results by template version. Put every rule the worker must follow in the brief itself. A rule that lives only in a linked document is a rule the worker may miss.

```text
Brief template: v4

Goal: <one sentence: the deliverable>
Role: <implementer | test writer | reviewer | scout>
Workspace: <absolute path of the only checkout to work in>, branch <name>

Must:
- Do not use `multi-llm-default` and do not start workers or subagents. You are one worker in a run that already plans, reviews, and delivers, whatever your global instructions say about a change.
- <each required step, one per line>
- Run <verification command>, exactly as written here, and report its exit code. Never run two test suites at the same time, and do not edit files while one runs. Wait for it with one long wait, not repeated short checks.
- In lines you add, use a plain dash "-" instead of the em dash. Leave existing lines unchanged, even if they contain em dashes.

Never:
- Approve, skip, override, or mark as an exception any failing check, including your own pipeline steps.
- Add suppressions (nosemgrep, noqa, type: ignore, skipped tests) unless this brief names the exact line.
- Change files outside: <list>. Add public names beyond: <list>.
- Commit, push, open PRs, or publish unless this brief says so. No co-author or agent trailers.

If a rule blocks you, or the task needs something this brief forbids: stop and report it. Do not decide on your own.

Acceptance:
- <named test or observable check>, one per line. For a tests-first implementer: make the tests in <path> pass without editing them.

Context: <files, issues, specs to read, as absolute paths>

Report, in this order:
1. What changed (files).
2. Each check you ran: the command and its exit code. Write "not run" for any you skipped.
3. Deviations: every Must or Never you did not follow, and why. Write "none" if there are none.
4. What is left undone.
```

For a review, run `review-change`, which writes a reviewer brief in this shape from the diff. Write one by hand only for a reviewer of something other than the current diff: replace Must, except its first line, and Acceptance with what to review and the verdict format, and keep Never and Report. A reviewer never edits files.
