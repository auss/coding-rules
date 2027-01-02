# coding-rules

The owner's default way of working with several LLMs on every development task, in whichever agent CLI the task starts.

## Factory

**Factory**:
The owner's whole way of working with agents, in every repository, written down as Open Factory Spec (OFS) files. OFS has its own words for some of ours: an OFS "worker" is the definition of a Role, not a Worker, and its "foreman" is the Orchestrator. Use the OFS words only for its file names and fields.
_Avoid_: software factory, pipeline

**Blueprint**:
The route a task takes through the factory, from request to delivery, including where it stops for the owner.
_Avoid_: workflow (when meaning the route), flow

**Specify**:
The first stage of the blueprint: the orchestrator settles what to build and writes the task file. Open decisions go to the owner, work too big or vague for one change stops here, and a bug is reproduced and its cause proven before anything is planned. The original reproduction runs again after the fix.
_Avoid_: planning (that is the next stage), discovery

**crew**:
The durable T3 workflow that takes one repository change through the blueprint, from the owner's words to a merged PR (on GitLab, a merged merge request), without an orchestrator session. It asks its questions as cards in the main thread, the thread that started it, and merges only on the owner's own answer. Its companion `crew-watch` posts a notice there when the run ends or needs a person.
_Avoid_: team, fleet, launch plan (that is the list of workers the owner approves)

**Benchmark**:
A controlled comparison that gives several models the same past task from the same starting commit. The weekly scoring is not one: it judges work that happened anyway.
_Avoid_: scoring, eval

## Agents

**Harness**:
An agent CLI the owner talks to directly: Claude Code, Codex, agy, opencode, or pi.
_Avoid_: tool, client, agent (when meaning the CLI)

**Orchestrator**:
The agent that received the owner's request in Claude Code or Codex, directly or passed on by a captain; it owns the task end to end and assigns work to workers. Agents in other harnesses never orchestrate: they only run the cross-family review of their own change.
_Avoid_: root, parent, control plane, step orchestrator

**Captain**:
A T3 Code thread that only talks with the owner and delegates; it has no shell. It passes each request on verbatim to one child thread per change, which is that change's Orchestrator, and never answers a question for the owner.
_Avoid_: orchestrator (that is the child), home thread, crew

**Worker**:
A separate model session the orchestrator assigns a bounded piece of work to.
_Avoid_: child, subagent, delegate

**Account**:
One subscription login a harness can run workers on, with its own quota; a harness may have several. Two places that hold the same login are one account. A worker starts on the account that the launch plan names or not at all.
_Avoid_: profile, home, lane, instance (when meaning the login)

**Stored login**:
The login that T3 keeps for one of its Gemini accounts. A worker gets a private copy of it for one run; T3's own is only read.
_Avoid_: token, credentials

**agy terminal login**:
The login that `agy` uses in the owner's terminal. Workers use it only when T3 has no Gemini account with a usable stored login.
_Avoid_: main login (for agy), default account

**Account pool**:
All accounts of one provider together, when there are several, each used directly or through a proxy that picks the account for each request. A worker is planned on the pool, and the scripts choose the login it starts on.
_Avoid_: proxy account, shared account

**Model family**:
The vendor lineage of a model (GPT, Claude, Gemini, GLM, DeepSeek, ...), regardless of which harness serves it.
_Avoid_: provider (when meaning the vendor)

## Work

**Code change**:
A change to anything a machine or an agent executes: source, scripts, tests, configuration, hooks, and instructions an agent follows as steps (skills, AGENTS.md, run books). A change that touches both docs and code is a code change as a whole. ADRs, the glossary, READMEs, changelogs, and research notes are not code.
_Avoid_: docs-only change (when it adds a step an agent runs)

**Captain-run change**:
A change that a captain handed to a child thread, its Orchestrator. It is merged only through `merge-change`: after the owner's own recorded answer "Merge" to the question that names the PR and its commit, or without that question when the project opted out. Where the project says the owner merges, the owner does.
_Avoid_: captain change, delegated change

**Multi-LLM default**:
The rule that every change to a repository is planned with Jev, done by workers unless it is tiny, and given a cross-family review unless Jev is confident it needs none, without the owner asking. The rule Jev applies: a code change needs a review unless the edit cannot change behavior; other changes need none. In harnesses that do not orchestrate, every change gets a review and Jev is not asked. Questions and read-only tasks are exempt.
_Avoid_: council mode, opt-in multi-LLM

**Cross-family review**:
A review of a change against its spec, and for bugs, by a worker whose model family differs from every author of the change; `review-change` runs it. When every reviewer family already wrote part of the change, a fresh model from the family that wrote the smaller share reviews instead (the same-family fallback, ADR 0007). Unless told otherwise, that is the orchestrator's family. Where only one family is allowed, a model of that family reviews instead, in a fresh session when it is an author model (ADR 0014).
_Avoid_: cross-provider review, second opinion, council

**Tier**:
How much of the multi-LLM default a task needs: tiny (the orchestrator works alone), routine, or hard. Jev reads it from the task file; the orchestrator may move a task up a tier, never down.
_Avoid_: size, complexity, difficulty (as labels)

**Spec**:
What was asked for, in requirements somebody else can check: a ticket with its acceptance criteria, or the task file. The review checks the change against it. The `Spec` section of a task file is only a part of it.
_Avoid_: goal, brief

**Task file**:
The file the orchestrator writes in `specify` before planning. Request holds the owner's request verbatim. Spec holds outcomes to verify, the scope of the change, and, for a bug, its reproduction and proven cause. Only these two sections go to Jev. Without a ticket, the task file is also the spec.
_Avoid_: brief (a brief is what a worker gets)

**Role**:
A kind of work the orchestrator assigns to a worker: Implementer (routine or hard), Test writer, Reviewer, or Scout.
_Avoid_: phase, job

**Implementer**:
The role that writes the production change; routine when the change is specified in known files, hard when blast radius, concurrency, migrations, or security are involved.

**Test writer**:
The role that writes the failing tests for a change; its model family differs from the implementer's. Where only one family is allowed, a different model of that family writes them, never the implementer's own (ADR 0014).

**Reviewer**:
The role that reviews a change without editing it; its model family differs from every author's, or, when no such family is left, a fresh model from the family that wrote the smaller share. Where only one family is allowed, a model of that family reviews, in a fresh session when it is an author model (ADR 0014).
_Avoid_: final reviewer, adversarial reviewer

**Scout**:
The role that does read-only research or code exploration and reports back.

**Role table**:
The owner-maintained list of candidate models and efforts for each role, and the rules Jev applies to a task (tier, review, and tests); at run time the candidate whose quota should be spent soonest (spend priority, then quota left) is chosen.
_Avoid_: dispatch, crew config, model catalog

**Spend priority**:
How much of a candidate's quota would expire unused at the current pace, relative to the time left until the reset. Limits of a day or shorter do not count.
_Avoid_: headroom (that is only the quota left), pace

**Capacity check**:
Whether a candidate's quota lasts for a run: every limit that applies has the quota floor left and, at the average pace so far, lasts 30 minutes or until its reset. The owner is asked before a candidate that fails it is used.
_Avoid_: quota floor (when meaning the whole check)

**Unknown quota**:
The state of a candidate for which neither T3 nor quota-axi gave a valid number for this plan: a recent one that belongs to the login the worker will use. It ranks after the candidates that pass the capacity check and before those that fail it, and the launch plan gives the reason and, when something can be done, one action.
_Avoid_: unmeasured, no quota (that is a spent candidate)

**Project override**:
A project's own role table entries and model-family allowlist that replace the global table role by role; it may tighten the owner's limits but never relax them.
_Avoid_: project config, local table

**Vendor list**:
The model families allowed on one machine, in a file on that machine; it applies to every project there, and a project override can only cut it further.
_Avoid_: allowlist, machine override

**Launch plan**:
The list of workers, roles, and models the orchestrator shows the owner for one approval before starting any worker on a task. A lone reviewer needs none.
_Avoid_: dispatch plan

**Infrastructure failure**:
A worker run that ended on quota, rate limits, or a provider error rather than on the quality of its work.
_Avoid_: worker failure (when the cause is quota)

**Cooking page**:
The page that `frontend/` adds to T3 Code's desktop app: workflow runs and threads from every connected computer, in the groups Needs you, Running, and Recent.
_Avoid_: dashboard, status page

## Improvement

**Friction**:
Anything this repo ships (instructions, skills, scripts, role table) that caused wrong work, wasted time, or a block in a real task. Bugs and unclear rules both count; problems in the project's own code, third-party tools, or harnesses do not, unless a rule here led the agent into them.
_Avoid_: bug (when meaning any friction), feedback, issue

**Friction report**:
The GitHub issue in this repo that records a friction, with a reference to the thread where it happened and the evidence quoted from it; it waits for triage.
_Avoid_: bug report, feedback ticket

**Retrospective**:
The owner's session that reviews recent threads and files friction reports for what went wrong.
_Avoid_: retro (in docs), post-mortem
