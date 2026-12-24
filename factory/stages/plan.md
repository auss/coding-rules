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
