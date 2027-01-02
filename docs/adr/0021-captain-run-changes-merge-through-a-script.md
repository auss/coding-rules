# Captain-run changes merge through a script that checks the owner's answer

A T3 Code captain is a thread that only talks and delegates and has no shell. It can do what the home thread and the workflow `crew` do together: take the owner's requests and run several changes at once. But `crew` is a program that decides on the merge itself, while a captain and its children are agents that could merge on a wrong reading of the rules. On 2027-01-02, after a trial, the owner decided to build a permanent setup on captains.

- **One child per change**: the captain starts one child thread in its own worktree and passes the request on verbatim. That child is the Orchestrator and runs `multi-llm-default`. The change is captain-run.
- **One way to merge**: `merge-change` merges exactly one commit, and only when the state of the PR, its checks, its review, and the owner's approval are in order. The approval is T3's record of the owner's own answer, never what an agent reports. As in `crew`, the script knows the whole question and compares it, because T3 shows an answer like any other message of the owner, and one of those could quote the question. The rules are those of `crew`, stricter in two points: a blocker that the forge names, a draft, or a conflict refuses before the merge call, and a GitLab job blocks when it runs again in a pipeline that has ended, or has a status that the script does not know.
- **The review is tied to the content**: `review-change` records the git tree it gives to the reviewer, and `merge-change` compares that tree with the commit's. Only documentation, by a fixed list of file names, may differ.
- **No "substantial" fix**: the gate runs before a review, and after any later code change the gate and the review run again. After two rounds of review fixes the owner decides.
- **Opt-out per project**: a fixed line in AGENTS.md on the default branch drops the question, and nothing else.
- **Workers start no agents**: the brief template and the reviewer's brief forbid `multi-llm-default`, workers, and subagents. This amends [ADR 0013](0013-review-checks-the-spec-with-an-installed-skill.md) on sub-agents: the reviewer now does both parts of the skill `code-review` itself, one after the other. Both briefs are template v4.

## Considered options

- **Only rules in the instructions, without a script.** Rejected: nothing would notice a stale review, a red optional check, or an approval for an older commit.
- **The child tells `merge-change` that the owner approved.** Rejected: an agent's word is what the script is there to check.
- **The captain asks the merge question or merges.** Rejected: it has no shell to run the script, and it would pass on the words of another agent.
- **A flag that skips the review.** Rejected: an agent could use it. When the owner wants no review of a code change, the owner merges on the forge.
- **Share the code with `crew`.** Rejected: T3 loads `crew.ts` alone as one file, so the rules are ported and each change must be made in both.
- **Remove `crew` now.** Rejected: see the last consequence.

## Consequences

- Lost against `crew`: exact resume. `crew` continues from its journal after a restart; a child thread continues from its files and its conversation.
- Lost against `crew`: the enforced fail-first check. `crew` runs the new tests itself and sees them fail before the implementation; now the instructions ask for it.
- Lost against `crew`: the enforced read-only reviewer check. `crew` looks whether the reviewer changed files; now only the brief forbids it.
- A reviewer that does both parts in one context may find less than two separate sub-agents. That was not measured.
- A rebase that brings in code from the default branch needs the gate, a review, and a new answer again.
- The script trusts that the saved report is the reviewer's. It guards against mistakes and is no security boundary, because the agents use the owner's login.
- `crew` stays until a restart with a worker in the middle of an edit and a GitLab change have been tested with a captain.
