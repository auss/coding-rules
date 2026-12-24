---
name: report-coding-rules-friction
description: Files friction reports about the coding-rules repo (global instructions, multi-llm-default skill and scripts, roles.json, scoring) into auss/coding-rules. Use only when the owner asks to report a friction.
disable-model-invocation: true
---

# Report coding-rules friction

File **friction reports** (see [GLOSSARY.md](https://github.com/auss/coding-rules/blob/main/GLOSSARY.md)) into `auss/coding-rules`. They are public.

## When

Run only when the owner invokes this skill, usually during a **retrospective**. The owner names one or more threads; if none are named, report on the current thread.

## Scope

A **friction** is anything this repo ships that caused wrong work, wasted time, or a block in a real task. Bugs and unclear rules both count. Problems in the project's own code, third-party tools, or harnesses do not, unless a rule here led the agent into them. Skip anything out of scope and tell the owner why.

## Gather

For each friction, collect these source fields before you draft:

- **Thread**: T3 thread id; outside T3, the harness session id. When the thread is on another machine, tell the owner the environment id in the conversation, never in the report.
- **Project**: for this repo or a public repo, the repo, plus branch or PR when relevant. For any other project, and on a machine with a vendor list, see [Private projects](#private-projects).
- **Agent**: harness, exact model id, role when the agent was a worker.
- **When**: date and approximate time.

Do not file without a thread reference.

## Evidence

Quote word for word, short, only what proves the friction: the command, its output or exit code, the excerpt where it went wrong. For a private project, quote only what [Private projects](#private-projects) allows. In every report, replace with `<redacted>` any secret, token, key, password, or private personal data, and also account, login, and T3 instance names, numbers of accounts, quota numbers, and host names. Keep one of these last items only when the friction cannot be understood without it, and point it out to the owner in the draft.

## Private projects

Every report is public: anyone can read this repo's issues. This section applies to every project except this repo and public repos, and to every project, without exception, on a machine with `~/.config/coding-rules/machine.json`. A repo is public only when anyone can open it without signing in. When unsure, treat the project as private.

The report names no project, repo, branch, PR or merge request, host, file path, ticket, person, employer or customer, and quotes no code of the project. This covers the title too. It wins over Gather and Evidence.

- Write `**Project**: a private project`, without repo, branch or PR. The thread id stays.
- Quote only this repo's own scripts and rules: their text, the commands that run them, and their output. Even there, replace everything listed above, the goal or task text, commit messages, and any quoted code of the project with `<redacted>`. Paths of this repo's own files stay, written from its root.
- Describe the rest in general words.

This holds for new issues and for comments on existing issues.

## Issue body template

Use this shape for a new friction report. Adapt the title: short, names the friction in glossary terms.

```markdown
## Source

- **Thread**: ...
- **Project**: ...
- **Agent**: ...
- **When**: ...

## Problem

(one paragraph)

## What happened

(facts; what it cost: time lost, extra diff, how long the owner was blocked; quoted evidence)

## Expected

(what should have happened instead)

## Reporter's guess

Optional; state that this section is the reporter's guess, not fact.

- **Cause**: file:line in this repo, if you have one
- **How the owner resolved it**: if they did
- **Proposed fix**: ...
- **Acceptance**: ...
```

## Dedup

Before drafting, search open issues:

```sh
gh issue list --repo auss/coding-rules --state open --search "<keywords>" --json number,title,labels
```

A match gets a comment with the new occurrence: the `## Source` and `## What happened` sections only, no Problem rewrite. Otherwise open a new issue. One issue per distinct friction.

## Approval

Show every draft (new issues and comments) together. File only after one approval from the owner. The owner may edit or drop drafts before approving.

## File

New friction report:

```sh
gh issue create --repo auss/coding-rules --title "..." --label friction --label needs-triage --body-file <file>
```

New occurrence on an existing issue:

```sh
gh issue comment <n> --repo auss/coding-rules --body-file <file>
```

After filing, print the link of every issue and comment you filed.
