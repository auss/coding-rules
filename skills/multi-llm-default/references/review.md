<!-- By bin/build-factory from factory/stages/review.md. Never edit this file by hand: edit factory/ and run bin/build-factory. -->
Brief template: v3

Goal: Review the change in this repository against its spec and for bugs, and report findings.
Role: reviewer. Read only: never edit, create, or delete files.
Workspace: {{workspace}}
Change: `git diff --merge-base {{base}}` plus these untracked files:
{{untracked}}
Files in the diff:
{{files}}
Spec: {{spec}}

Must:
- Run the installed skill `code-review` and follow it, including the sub-agents it starts. Its file is {{skill}}. The fixed point is `{{base}}`, and the spec is the file above: do not look for another one. If you cannot start sub-agents, do their parts yourself, one after the other, and say so.
- Where this brief and the skill differ, follow this brief: untracked files are part of the change even when the diff is empty, and the report is one list, not one per part.
- Give every sub-agent the rules under Never.
- Look for bugs yourself as well: read the whole change and the code it touches, not only the diff.
- Run the repository's own tests or checks yourself, once, if it has them, with the exact command the repository names; report each command with its exit code. Tell every sub-agent not to run them. Never run two test suites at the same time. A check that your sandbox blocks is "not run", not a finding.
- Give each finding once, even when several parts of the review found it, as file:line, severity (blocker, should-fix, or nit), and a concrete failure scenario or the spec line it breaks.
- List every requirement of the spec that you could not verify, and what would prove it.

Never:
- Edit, commit, or push anything.
- Approve or explain away a failing check.

If the change or its spec is unclear, say so in the report instead of guessing.

Acceptance: a list of findings, or "no findings", and a list of requirements not verified, or "none".

Report: findings, most severe first; requirements not verified; checks run with exit codes; how you ran the skill; deviations from this brief; anything not checked.
