# What tests and reviews caught in this repository so far

Research for [issue 25](https://github.com/auss/coding-rules/issues/25). It covers the 19 pull requests merged from 2026-12-25 to 2027-01-02, up to [`f3a0c32`](https://github.com/auss/coding-rules/commit/f3a0c32e0c388865d4187e34eb066889052bfd39). Sources: PR descriptions, commits, comments, reviews, CI runs, diffs, ADRs and code. It recommends no levels.

## Short summary

- **Recorded reviews found the most in new scripts and in logic that decides something.** Reviews led to a fix in behavior or in a rule in 6 of the 13 PRs that record a review: [#5](https://github.com/auss/coding-rules/pull/5), [#6](https://github.com/auss/coding-rules/pull/6), [#8](https://github.com/auss/coding-rules/pull/8), [#11](https://github.com/auss/coding-rules/pull/11), [#15](https://github.com/auss/coding-rules/pull/15) and [#19](https://github.com/auss/coding-rules/pull/19).
- **The other seven recorded reviews changed little.** Size alone does not explain this: [#6](https://github.com/auss/coding-rules/pull/6) and [#19](https://github.com/auss/coding-rules/pull/19) are small too, and their reviews found something to fix. Three recorded reviews found nothing ([#3](https://github.com/auss/coding-rules/pull/3), [#4](https://github.com/auss/coding-rules/pull/4), [#21](https://github.com/auss/coding-rules/pull/21)). Four more led to no fix in the product's behavior: a lost test case and two nits ([#1](https://github.com/auss/coding-rules/pull/1)), two nits left alone ([#2](https://github.com/auss/coding-rules/pull/2)), one nit about help text ([#14](https://github.com/auss/coding-rules/pull/14)), and one finding that changed no code ([#16](https://github.com/auss/coding-rules/pull/16)).
- **One PR shows both the value and the price of repeated review.** [#15](https://github.com/auss/coding-rules/pull/15) was reviewed ten times, and its description reports findings from reviews 1 to 9 and three more that stayed open after the last one. [#16](https://github.com/auss/coding-rules/pull/16) then settled those three.
- **Tests are recorded as proof more often than as a discovery.** Five PRs say that new tests failed before the change ([#8](https://github.com/auss/coding-rules/pull/8), [#11](https://github.com/auss/coding-rules/pull/11), [#14](https://github.com/auss/coding-rules/pull/14), [#15](https://github.com/auss/coding-rules/pull/15), [#16](https://github.com/auss/coding-rules/pull/16)). No PR says that an existing test caught a mistake made in that PR. That can mean that it did not happen or that nobody wrote it down.
- **CI caught nothing that is visible.** Of 21 CI runs on these PRs, 20 passed and one was cancelled by a newer push. The local gate runs before the PR is opened, so failures there leave no public trace.
- **For removals the record cannot answer the question.** None of the three removals ([#13](https://github.com/auss/coding-rules/pull/13), [#17](https://github.com/auss/coding-rules/pull/17), [#18](https://github.com/auss/coding-rules/pull/18)) says whether it was reviewed or what a review found.
- **Only one PR clearly had to be corrected by a later one:** [#15](https://github.com/auss/coding-rules/pull/15) by [#16](https://github.com/auss/coding-rules/pull/16), for findings that were already known at the merge.

The sample is small: 19 PRs in 9 days, by one owner, in one repository. Most kinds of change have only two to four examples.

## How to read the table

- **Size** is added/deleted lines without the three generated files (`roles.json`, `SKILL.md` and `references/review.md` of the skill `multi-llm-default`). The part in `tests/` is in brackets. Counted from the merge commits.
- **Tests** says what the diff does in `tests/`. It does not say who wrote them or whether they were written first, unless the PR says so.
- **Review** is only what the PR or its commits say. "Not recorded" does not mean that there was no review, or that it found nothing.
- **Corrected later** looks only at merged PRs up to [#21](https://github.com/auss/coding-rules/pull/21). A planned extension or a removal is not a correction.
- The kinds were assigned for this note. A PR can fit more than one.

## All merged pull requests

| PR | Kind of change | Size (of it tests) | Tests | What a review is recorded to have found | Corrected later |
|---|---|---|---|---|---|
| [#1](https://github.com/auss/coding-rules/pull/1) | Role table, a decision of the owner | +35/-9 (+25/-3) | Added and changed | Three findings: one lost test case and two nits, all fixed. Same-family reviewer | No correction found |
| [#2](https://github.com/auss/coding-rules/pull/2) | Refactoring of tests, for speed | +29/-2 (+29/-2) | Changed, no case removed | Two nits about possible future misuse, neither changed | No correction found |
| [#3](https://github.com/auss/coding-rules/pull/3) | Bug fix, one limit | +5/-5 (+2/-2) | One existing test changed | No findings | No correction found |
| [#4](https://github.com/auss/coding-rules/pull/4) | Instruction text for workers and reviewers | +10/-8 (+6/-4) | Changed | No findings | Not for a recorded mistake. [#15](https://github.com/auss/coding-rules/pull/15) rewrote parts of the same text for a new rule |
| [#5](https://github.com/auss/coding-rules/pull/5) | New script, `bin/gate` | +397/-9 (+209/-5) | 13 added | Two problems, both fixed: a file that ended early with exit code 0 could count as passed, and the Ctrl-C cleanup depended on the location and output of `ps`. Two nits left. The fixes were not reviewed again | Partly. [#11](https://github.com/auss/coding-rules/pull/11) made the gate independent of a machine's git hooks and Python cache. It is not recorded that [#5](https://github.com/auss/coding-rules/pull/5) caused this |
| [#6](https://github.com/auss/coding-rules/pull/6) | CI workflow | +38/-0 (none) | None. The step was run locally with a fake `gh` in six cases | First review: an earlier version could skip files that were never tested, which led to a new design. Second: no blockers. One rule was added after it, without a review | No correction found |
| [#8](https://github.com/auss/coding-rules/pull/8) | Redesign of planning logic | +730/-346 (+401/-131) | Added and changed | One problem, fixed with a test that failed first: a main login with a T3 instance took every worker of a plan. Two nits left | No correction found |
| [#9](https://github.com/auss/coding-rules/pull/9) | New workflow, `crew` | +4211/-3 (+3151/-0) | Added | Not recorded | Extended, not clearly corrected: [#11](https://github.com/auss/coding-rules/pull/11) added GitLab, where its first step failed. Removed by [#17](https://github.com/auss/coding-rules/pull/17) |
| [#10](https://github.com/auss/coding-rules/pull/10) | New feature, the Cooking page | +2346/-2 (+757/-0) | Added, plus 12 browser scenarios outside the gate | Not recorded. Two later commits in the PR fix how answers are compared, without saying what found it | Not recorded as a correction. [#13](https://github.com/auss/coding-rules/pull/13) removed part of it, [#18](https://github.com/auss/coding-rules/pull/18) the rest |
| [#11](https://github.com/auss/coding-rules/pull/11) | Extension and bug fix, GitLab support | +1593/-98 (+1255/-4) | Added and changed | Several findings, fixed in [`a249a57e`](https://github.com/auss/coding-rules/commit/a249a57e39236457f16ca42ad28d47e0c05a068f): which MR may be reused, which repository is named and pushed to, and which pipeline counts at the merge | No correction found before its removal by [#17](https://github.com/auss/coding-rules/pull/17) |
| [#13](https://github.com/auss/coding-rules/pull/13) | Removal of a part | +144/-558 (+126/-173) | Changed and removed | Not recorded | No correction found before [#18](https://github.com/auss/coding-rules/pull/18) |
| [#14](https://github.com/auss/coding-rules/pull/14) | Bug fix in two scripts' arguments | +144/-14 (+102/-0) | Added, failed first | One nit about help text, fixed | No correction found |
| [#15](https://github.com/auss/coding-rules/pull/15) | New script `merge-change`, with stricter instructions | +2903/-75 (+2175/-48) | Added and changed, failed first | Ten reviews. Findings of 1 to 9 fixed or accepted as limits, three from the last one left open | **Yes**, by [#16](https://github.com/auss/coding-rules/pull/16). [#19](https://github.com/auss/coding-rules/pull/19) also widened one of its rules |
| [#16](https://github.com/auss/coding-rules/pull/16) | Bug fix and two text fixes | +43/-1 (+38/-0) | Three added, one of them failed first | One finding about a message, no code changed for it | No correction found |
| [#17](https://github.com/auss/coding-rules/pull/17) | Removal of a workflow and a skill | +50/-5795 (+7/-4427) | Removed, one rewritten to keep its coverage | Not recorded. A second commit makes the cleanup steps safer, without saying what found it | No correction found |
| [#18](https://github.com/auss/coding-rules/pull/18) | Removal of a feature | +8/-1928 (+0/-708) | 41 removed | Not recorded | No correction found |
| [#19](https://github.com/auss/coding-rules/pull/19) | Instruction text | +5/-3 (none) | None: "they could only pin wording" | First review: one finding, fixed. Second: none | Not for a recorded mistake. [#21](https://github.com/auss/coding-rules/pull/21) changed the same section for a new rule |
| [#20](https://github.com/auss/coding-rules/pull/20) | Instruction text, one line | +1/-0 (none) | None | Not recorded | No correction found |
| [#21](https://github.com/auss/coding-rules/pull/21) | Instruction text with an ADR | +46/-7 (none) | None: "they could only pin wording" | No findings | Nothing was merged after it yet |

## Patterns by kind of change

### New scripts, workflows and features (4 PRs: [#5](https://github.com/auss/coding-rules/pull/5), [#9](https://github.com/auss/coding-rules/pull/9), [#10](https://github.com/auss/coding-rules/pull/10), [#15](https://github.com/auss/coding-rules/pull/15))

- Two of the four record a review, and both reviews found real problems. In [#5](https://github.com/auss/coding-rules/pull/5), the gate itself could report success for a file that had not finished; the fix and its test are in [`c2f2533d`](https://github.com/auss/coding-rules/commit/c2f2533d19945ee98fa08ea1b0bd4b988d0dc23d).
- In [#15](https://github.com/auss/coding-rules/pull/15), the findings were about approval, race conditions and unknown states. Examples: a chat message that quotes the merge question could pass as an approval ([`8ff61403`](https://github.com/auss/coding-rules/commit/8ff61403d718c0ecda485c82cf196c0b420688a1)), and a "Hold" given during the last look did not count ([`a235e2d9`](https://github.com/auss/coding-rules/commit/a235e2d9085c35045c71bd158432aa7f069db5e0)).
- Some later findings in [#15](https://github.com/auss/coding-rules/pull/15) concern steps that earlier fixes had added. The second look came in [`4ce62532`](https://github.com/auss/coding-rules/commit/4ce625328ef8c6cfeb8079742fc4487fada689eb), and [`a235e2d9`](https://github.com/auss/coding-rules/commit/a235e2d9085c35045c71bd158432aa7f069db5e0), [`aecfd2cb`](https://github.com/auss/coding-rules/commit/aecfd2cbc566124cca33646f88968fd9eb198053) and [`37c608c0`](https://github.com/auss/coding-rules/commit/37c608c033920f1fa6c3d46bedc90ba5c34699b9) then changed what may happen during it. This is a reading of the commits; the PR does not say it.
- The price was visible too: 11 commits over about 95 minutes, from [`6e404a4a`](https://github.com/auss/coding-rules/commit/6e404a4a5bfd110746dcd161243a179029009e9a) to [`37c608c0`](https://github.com/auss/coding-rules/commit/37c608c033920f1fa6c3d46bedc90ba5c34699b9). The PR says of the last three findings that none of them can merge a wrong commit.
- Many tests did not replace the review. [#5](https://github.com/auss/coding-rules/pull/5) came with a new test file, and [#15](https://github.com/auss/coding-rules/pull/15) with about 2,000 lines of tests for the script, and reviews still found gaps. The fixes then got tests, with one stated exception: the `ps` cleanup in [#5](https://github.com/auss/coding-rules/pull/5).
- [#9](https://github.com/auss/coding-rules/pull/9) and [#10](https://github.com/auss/coding-rules/pull/10) are the two largest additions and record no review result.

### Changes to existing logic and CI (3 PRs: [#6](https://github.com/auss/coding-rules/pull/6), [#8](https://github.com/auss/coding-rules/pull/8), [#11](https://github.com/auss/coding-rules/pull/11))

- All three record a review that found a real problem. Size did not predict it: [#6](https://github.com/auss/coding-rules/pull/6) adds only 38 lines, but its first version could have skipped tests for files that were never tested.
- [#6](https://github.com/auss/coding-rules/pull/6) said that the skip was not yet proven on GitHub. The record now shows it: the [first run on `main` after the merge](https://github.com/auss/coding-rules/actions/runs/51978467983) skipped the tests and named the PR run it relied on. All 14 runs on `main` from then to [#21](https://github.com/auss/coding-rules/pull/21) skipped them.
- [#11](https://github.com/auss/coding-rules/pull/11) records a problem that only another machine showed: on a Mac with a global git hook, 7 test files failed, also on `main`. CI runs on Linux only ([workflow](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/.github/workflows/test.yml)).

### Bug fixes (3 PRs: [#3](https://github.com/auss/coding-rules/pull/3), [#14](https://github.com/auss/coding-rules/pull/14), [#16](https://github.com/auss/coding-rules/pull/16))

- Each has a reproduction or a test that failed before the fix. [#3](https://github.com/auss/coding-rules/pull/3) reproduced the timeout with the real command under load, [#14](https://github.com/auss/coding-rules/pull/14) reports 12 test failures before the change, and [#16](https://github.com/auss/coding-rules/pull/16) names the failing test.
- The reviews led to one help text fix in total. [#3](https://github.com/auss/coding-rules/pull/3) had no findings, [#14](https://github.com/auss/coding-rules/pull/14) one nit, [#16](https://github.com/auss/coding-rules/pull/16) one finding without a code change.
- Two of the three bugs came from outside the tests: [#3](https://github.com/auss/coding-rules/pull/3) from a real plan on a loaded machine, and [#16](https://github.com/auss/coding-rules/pull/16) from the last review of [#15](https://github.com/auss/coding-rules/pull/15). [#14](https://github.com/auss/coding-rules/pull/14) does not say how the problem was noticed.

### Refactoring (1 PR: [#2](https://github.com/auss/coding-rules/pull/2))

- The only pure refactoring changed tests, not product code. Its review gave two nits that were left alone. One example shows no pattern.

### Instruction texts (4 PRs: [#4](https://github.com/auss/coding-rules/pull/4), [#19](https://github.com/auss/coding-rules/pull/19), [#20](https://github.com/auss/coding-rules/pull/20), [#21](https://github.com/auss/coding-rules/pull/21))

- Three record a review. Two found nothing ([#4](https://github.com/auss/coding-rules/pull/4), [#21](https://github.com/auss/coding-rules/pull/21)). [#19](https://github.com/auss/coding-rules/pull/19) had one finding that was fixed; the PR does not say what it was. Its second commit, [`6bd60a44`](https://github.com/auss/coding-rules/commit/6bd60a44d083b4e484abee44fe66ae7b4bdc41ea), widens a rule so that a captain answers no question for the user, and is probably that fix.
- [#19](https://github.com/auss/coding-rules/pull/19) and [#21](https://github.com/auss/coding-rules/pull/21) added no tests because those could only pin wording. [#4](https://github.com/auss/coding-rules/pull/4) changed tests that check the brief's text and template version.
- What neither step could show is whether agents follow the text. [#4](https://github.com/auss/coding-rules/pull/4), [#19](https://github.com/auss/coding-rules/pull/19) and [#21](https://github.com/auss/coding-rules/pull/21) say so themselves. No later PR reports a measured effect.

### Role table (1 PR: [#1](https://github.com/auss/coding-rules/pull/1))

- The review found that the change had lost a test case. This is the only recorded case where a review found missing test coverage as its main result.

### Removals (3 PRs: [#13](https://github.com/auss/coding-rules/pull/13), [#17](https://github.com/auss/coding-rules/pull/17), [#18](https://github.com/auss/coding-rules/pull/18))

- No review result is recorded for any of them, so the record shows neither a benefit nor wasted work.
- The gate passed each time. [#17](https://github.com/auss/coding-rules/pull/17) rewrote one test that had used the removed skill, so that linking a skill stays covered.
- The risks that [#17](https://github.com/auss/coding-rules/pull/17) and [#18](https://github.com/auss/coding-rules/pull/18) describe lie outside the repository: leftover links, copies and build output on machines that had installed the removed parts. The described gate runs do not show such leftovers.
- No later PR restored anything or fixed a reference. All three are at most two days old.

## Where the steps cost work

- [#2](https://github.com/auss/coding-rules/pull/2) reports 112 timed full test runs from 22 to 25 December, about 3.2 hours. It does not say how many found a problem.
- [#4](https://github.com/auss/coding-rules/pull/4) reports that three agents, each adding one Markdown file, ran 9 full suites in 15 minutes. Eight failed because of the wrong Python command, not because of the change.
- [#6](https://github.com/auss/coding-rules/pull/6) reports that in an older private repository 48 of 53 pushes to `main` tested the same files again.
- [ADR 0010](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/docs/adr/0010-jev-decides-review-and-tests.md) describes a plan with two workers and a reviewer for one ADR, where a test writer could only have produced tests that pin wording. That led to today's questions about review and tests.

[#5](https://github.com/auss/coding-rules/pull/5) adds that the median local run of the suite grew from 37 s to 128 s between 22 and 24 December. All these numbers are from before these steps were made cheaper. No PR gives the time or cost of a review.

## Evidence from ADRs, apart from the 19 PRs

- [ADR 0013](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/docs/adr/0013-review-checks-the-spec-with-an-installed-skill.md) has the only controlled test. In three changes, six problems were planted while the tests still passed. A reviewer without the spec found 2 of 6; reviewers with a spec-based prompt found 6 of 6. The ADR calls the test small and did not measure false alarms for the chosen skill.
- [ADR 0004](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/docs/adr/0004-tests-first-and-brief-template-for-cheaper-implementers.md) says that reviews caught edge-case bugs in one cheaper worker's changes. It gives no numbers.
- [ADR 0006](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/docs/adr/0006-workers-by-default.md) describes a large change with a schema migration that one agent wrote alone, with only a review. It does not say that this caused a defect.
- [ADR 0021](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/docs/adr/0021-captain-run-changes-merge-through-a-script.md) replaced two separate review sub-agents with one reviewer that does both parts, and says that the effect was not measured.

## What the public record does not show

- **Reviews themselves.** No PR has a comment, a review or an inline comment on GitHub. Everything here about reviews is the author's own summary, often without severity or exact wording.
- **Six PRs without any review result:** [#9](https://github.com/auss/coding-rules/pull/9), [#10](https://github.com/auss/coding-rules/pull/10), [#13](https://github.com/auss/coding-rules/pull/13), [#17](https://github.com/auss/coding-rules/pull/17), [#18](https://github.com/auss/coding-rules/pull/18) and [#20](https://github.com/auss/coding-rules/pull/20). It is not recorded whether they were reviewed.
- **Problems found before the PR.** Failed local gate runs, and what workers or test writers found, are mostly not mentioned. Most PRs have one commit, so fixes made before it are invisible.
- **False alarms and cost.** Rejected findings are rarely listed, and no PR gives the time, tokens or price of its reviews or tests.
- **The levels that were used.** No PR names the tier, or the answers about review and tests, that it was given. So results cannot be compared with the levels.
- **Missed problems.** "No correction found" covers a few days at most, and a few minutes to hours for the newest PRs. Several parts were removed before they could show faults: `crew` and the Cooking page lasted about two days.
- **Earlier history.** The repository starts with one commit, [`e1c9274`](https://github.com/auss/coding-rules/commit/e1c9274c638626c5874b431ab5e65ffce6225acc), so older changes are not public. Number 7 is neither a visible issue nor a visible PR.
- **What would have happened without a step.** Apart from the small test in ADR 0013, nothing compares the same change with and without tests or a review.
