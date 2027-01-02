# coding-rules

The owner's global agent instructions, and a default way of working with several LLMs on every change to a repository, in Claude Code, Codex, agy, opencode, and pi.

A change gets a review by a model from a different family, unless Jev is at least 90% confident it needs none (a document that records a decision, or an edit that cannot change behavior): `review-change` picks the reviewer by live quota, writes its brief from the diff and the spec, runs it, and prints the findings, without asking. The reviewer checks the change against the spec with the installed `code-review` skill (ADR 0013). When every reviewer family already wrote part of the change, a fresh model from the family that wrote the smaller share reviews it, with a note (ADR 0007). It asks only when no reviewer is left at all or the reviewer's quota fails the capacity check (see [Live quota](#live-quota)).

In Claude Code and Codex, the orchestrator starts at `specify`. It writes a task file from a clear request or ticket, using the installed `grilling` skill only for open decisions that affect the change. For bugs, it uses `diagnosing-bugs` to reproduce the bug and prove its cause before planning. The original reproduction runs again in `check`. See [ADR 0015](docs/adr/0015-specify-before-planning.md).

Every change except a tiny one is done by workers (implementers, test writers, scouts) from the same role table, and you approve one launch plan per task. Jev (typesafe.ai) picks the task's tier (tiny, routine, or hard) from the owner's request and the orchestrator's short spec; the orchestrator may move it up, never down. In the same call Jev decides whether the change needs a review and tests (ADR 0010); skipping either when it requires them needs your approval. Code then picks each worker and its account. Other harnesses (agy, opencode, pi, cursor) never start workers; they run `review-change` after every change.

```
Launch plan (2 workers):
  Implementer-hard  gpt-6.2-sol / medium        via codex   (quota 26%)
  Test-writer       claude-sonnet-5-6 / medium  via claude  (quota 22%)
Approve?
```

For work that exceeds one change, the owner can use `/wayfinder`, `/to-spec`, or `/to-tickets`.

## What is here

| Path | What it is |
| --- | --- |
| [instructions/AGENTS.md](instructions/AGENTS.md) | Global instructions every harness loads, including the Multi-LLM default rule and the rules for captain threads |
| [hooks/](hooks/) | Global commit message checks and pass-through hooks for repository hooks |
| [roles.json](roles.json) | The role table generated from `factory/`: candidates per role, the tier, review, and tests rules Jev applies, effort caps, excluded families, worker limit, and the quota names and limits of each provider |
| [factory/](factory/), [schemas/](schemas/) | The roles, candidates, limits, and workflow in Open Factory Spec format, plus the workflow text, with their validation schemas |
| [bin/build-factory](bin/build-factory) | Validate a factory and write its generated files, `roles.json`, `skills/multi-llm-default/SKILL.md`, and `skills/multi-llm-default/references/review.md` (the reviewer's text), or check them with `--check` |
| [skills/multi-llm-default](skills/multi-llm-default/SKILL.md) | The generated skill, its handwritten `references/brief.md`, and its handwritten scripts: `review-change` (the review of a change), `plan-workers` (the launch plan), `launch-worker` (runs a worker's CLI non-interactively), `merge-change` (merges a [captain-run](#captain) change) |
| [skills/report-coding-rules-friction](skills/report-coding-rules-friction/SKILL.md) | Owner-invoked skill that files friction reports into this repo's issues, for triage |
| [skills/home-thread](skills/home-thread/SKILL.md) | Owner-invoked skill for one pinned T3 thread that starts work in any repo, this machine only |
| [workflows/crew.ts](workflows/crew.ts) | Durable T3 workflow that takes one change from the owner's words to a merged PR, and the watcher that reports how it ended ([crew](#crew)) |
| [frontend/](frontend/) | A T3 Code custom frontend with one more page, Cooking: workflow runs and threads in one list ([Cooking page](#cooking-page)) |
| [scoring/](scoring/RUN.md) | The weekly re-scoring of the role table from T3 history |
| [GLOSSARY.md](GLOSSARY.md), [docs/adr/](docs/adr) | Vocabulary and the decisions behind the design |

## Install

On each machine:

```sh
git clone https://github.com/auss/coding-rules ~/coding-rules
~/coding-rules/bin/link-instructions
npx skills add mattpocock/skills --skill code-review --global
npx skills add mattpocock/skills --skill grilling --global
npx skills add mattpocock/skills --skill diagnosing-bugs --global
```

`link-instructions` links `instructions/AGENTS.md` into every installed harness, `roles.json` to `~/.agents/roles.json`, and every skill of this repo into `~/.agents/skills` (read by Codex, opencode, and pi), `~/.claude/skills`, and `~/.gemini/config/skills` (read by agy). It sets global `core.hooksPath` to this clone's `hooks/` directory unless another global hooks path is already configured. It repairs stale links, never overwrites a real file or folder, refuses to run from a git worktree, and is safe to re-run.

Update this repo's files with one command, `git -C ~/coding-rules pull --ff-only`. The clone is only pulled, never edited. Re-run `link-instructions` when a pull adds a skill, and after you sign in to a CLI for the first time: it skips a CLI whose settings folder does not exist yet, and some CLIs create theirs at the first sign-in. The skills from mattpocock/skills do not update by themselves: run `npx skills update code-review grilling diagnosing-bugs -g` on each machine.

Installing and updating need no GitHub sign-in. The skills `report-coding-rules-friction` and `home-thread` use `gh`, so run `gh auth login` before you use them.

Do not install this repo's skills with `npx skills`: it would put copies where the links go. On a machine that still has such copies, `link-instructions` refuses to replace them. Check that they hold no edits of your own, remove them once with `npx skills remove multi-llm-default report-coding-rules-friction -g`, and re-run it.

Jev needs a key. Put it in `~/.config/coding-rules/env`, readable only by you:

```sh
mkdir -p ~/.config/coding-rules && install -m 600 /dev/null ~/.config/coding-rules/env
```

Then add the line `TYPESAFE_API_KEY=<your key>` with an editor, not with `echo`, which would leave the key in your shell history. The key is sent only as the request header to `api.typesafe.ai`.

Without the key, or when Jev times out, fails, or is unsure, the launch plan says `Jev skipped` and the orchestrator picks the tier and decides on the review and the tests itself.

### Install with an agent

Paste this prompt into an agent:

```text
Install coding-rules on this machine. Unless ~/coding-rules already exists, clone it with `git clone https://github.com/auss/coding-rules ~/coding-rules`. Then follow the section "Install with an agent" of ~/coding-rules/README.md.
```

Steps for the agent:

1. **Clone.** Run `git -C ~/coding-rules status --short`. If it lists local edits, report them to the owner and stop; never stash or discard them. Otherwise run `git -C ~/coding-rules pull --ff-only`. Done when the pull exits 0.
2. **Links.** Run `~/coding-rules/bin/link-instructions` and read every line. `not installed, skipped` is normal for a harness this machine does not have. Done when it exits 0 and the `git hooks` line ends with `set` or `ok`. Otherwise stop and ask the owner:
   - `refused: a real file is there` or `a real folder is there`: show the path, and move or remove it only with the owner's approval. Then re-run.
   - `refused: could not read` or `could not set`: show the Git error.
   - `skipped: global core.hooksPath is already ...`: ask whether to keep that path or use this repo's hooks. To use this repo's, run `git config --global --unset core.hooksPath` and re-run. To keep it, go on once the exit code is 0.
3. **Skills.** Run the three `npx skills add` commands from [Install](#install) without prompts: start each with `npx -y` and end it with `-y`. Done when `npx -y skills list -g` lists all three.
4. **Jev key.** If `~/.config/coding-rules/env` does not exist, create it with the command in [Install](#install); on an existing file that command would erase the key. Get the key through the harness's secret prompt and write it to that file as `TYPESAFE_API_KEY=<key>` without printing it. Without a secret prompt, ask the owner to run `${EDITOR:-nano} ~/.config/coding-rules/env` and add that line. Never ask for the key in chat or print the file. Done when the owner says the key is set or chooses to go without it.
5. **Test.** In `~/coding-rules`, run `~/.agents/skills/multi-llm-default/scripts/plan-workers scout`. Done when it exits 0 and prints a launch plan. It starts no worker.
6. **Report.** Tell the owner what was linked and skipped, and to restart open agent sessions so that they load the instructions. If a CLI is still to be installed or signed in to for the first time, `link-instructions` must run again after that.

## Captain

A captain is a [T3 Code](https://github.com/pingdotgg/t3code) thread that only talks with you and delegates; it has no shell. It starts one child thread in its own git worktree for each change. That child is the Orchestrator and follows `multi-llm-default`: Spec, launch plan, workers, gate, review, and PR. Such a change is captain-run ([ADR 0021](docs/adr/0021-captain-run-changes-merge-through-a-script.md)).

**Setup.** [Install](#install) this repo on the machine where T3 runs, so that the captain and its children load the global instructions. The child needs `git`, `t3`, and a signed-in `gh` or `glab` on its `PATH`. Then start a captain thread in T3 and write your requests there. There is nothing else to configure. Answer the launch plan and the merge question yourself, in T3's web or mobile app: the captain may not answer them for you.

**Merging.** A captain-run change is merged only by the script `merge-change`, run by the child:

```sh
~/.agents/skills/multi-llm-default/scripts/merge-change --pr <PR URL> --commit <full sha> --question <file>
```

The file holds the exact text of the merge question. The script merges exactly that commit, and refuses when one of these does not hold:

- **State**: the PR is open, the commit is its head, and it is no draft and has no conflicts. GitHub or GitLab names nothing that blocks it, such as a missing approval.
- **Checks**: the PR has at least one check, and every check, optional ones too, passes or is skipped. On GitLab, a job that may fail and an optional manual job do not block.
- **Repository**: the remote `origin` of the checkout is the PR's repository.
- **Review**: only documentation changed since the last finished review in that checkout: `README.md`, `GLOSSARY.md`, and `CHANGELOG.md` in any folder, and `.md` files under `docs/adr/` or `docs/research/`. A PR that changes nothing else needs no review while that checkout has no finished review. Once it has one, even of an earlier change, the PR's commit is compared with what that review saw, and when code differs, for example after a rebase on newer code, the script asks for a new review. No option skips this: when you decide that a code change goes without a review, merge it on GitHub or GitLab yourself.
- **Approval**: T3 recorded your own answer `Merge`, from the web or mobile app, to the question that names the PR and the commit. A newer `Hold`, other text, a message that only quotes the question, or an answer by an agent is no approval.

Exit 0 means merged, 2 that something failed, 3 refused, and 4 that GitHub or GitLab accepted the merge but has not finished it. `merge-change --help` has the details.

**Opt-out.** To let captain-run changes of a project merge without the question, put this exact line in the AGENTS.md at its root, on the default branch:

```text
Captain-run changes merge without asking the user.
```

It drops only the approval. The line counts only once it is on the default branch of `origin`, so a PR cannot opt itself out. A project whose AGENTS.md says that the user merges keeps that rule.

**Limits.** This guards against mistakes and is no security boundary: the agents run as your user with your `gh` or `glab` login, so one that ignores its instructions could merge a PR itself. For a real boundary, use branch protection on GitHub, or protected branches and required approvals on GitLab. [crew](#crew) stays until a restart with a worker in the middle of an edit and a GitLab change have been tested with a captain.

## crew

`crew` is a durable [T3 Code](https://github.com/pingdotgg/t3code) workflow for one change to a GitHub or GitLab repository: Spec, launch plan, tests, implementation, check, cross-family review, PR, and merge. It uses the scripts of `multi-llm-default`, works in its own git worktree, and asks every question in the thread that started it, not on T3's Workflows page.

To install it:

1. Turn on workflows in T3: Settings → Labs → Workflows.
2. Copy the file. T3 loads it by itself:

   ```sh
   mkdir -p ~/.t3/workflows && cp ~/coding-rules/workflows/crew.ts ~/.t3/workflows/
   ```

3. Pin a thread in T3's "No project" space and run `/home-thread` in it once. From then on, write your requests there. The questions of `crew` appear there too.

Copy it again after a pull that changes it, but only when `t3 workflow list` shows no unfinished run of `crew` or `crew-watch`: a run replays the file from the top, so a changed file can break it. That is also why it is a copy and not a link.

**Questions.** While a question is open, a message that you type in the thread counts as its answer. A merge question has the options Merge, Send back and Hold. Any other text sends the change back with that text as the reason. Hold, or no answer, leaves the PR open. `crew` also asks when the review still has open findings after two rounds of fixes (Fix again, Open the PR anyway, Stop) and when the checks of the PR fail or do not finish (Fix the checks, Look again, Leave the PR open). Text that you type there goes to the implementer as instructions.

**Current base.** Before each check and review, `crew` merges the current default branch into its own branch when that has moved. The implementer resolves conflicts. It never force-pushes. When the default branch moves while a merge question is open, the check does not run again: GitHub's own rule "Require branches to be up to date" covers that. A GitLab project that merges by fast-forward refuses such a merge; `crew` then brings the default branch in, checks and reviews again, and asks again.

**How you learn that a run ended.** Each run starts a small second workflow, `crew-watch`. It posts a notice in the same thread when the run has ended (merged or not, why, and the PR) and when the run is paused and needs you. It says nothing about ordinary progress, or about a pause that T3 ends by itself. It looks every few minutes and waits while a question is open in the thread, so a notice can come later than the event. If the watcher cannot start, the change goes on and the launch plan says so. If it gives up, it says that in the thread.

**What a merge question stands for.** The check and the review have seen the commit it names. When somebody else pushes to the PR, `crew` takes that commit over, checks and reviews it, and then asks. When the branch was rewritten, it stops and leaves the PR open. A launch plan without a review counts only while nothing but documentation (`.md`, `.txt`) changes.

**Merging.** `crew` merges only when T3 has recorded your own answer `Merge`, from the web or mobile app, to the question that names the PR and its commit, while that commit is still the head and every check of the PR, optional ones too, passes or is skipped. A PR without any checks is never merged. This is a convention that guards against mistakes, not a security boundary: the agents run as your user with your `gh` or `glab` login, so one that ignores its instructions could merge a PR itself. For a real boundary, use branch protection on GitHub, or protected branches and required approvals on GitLab.

**GitLab.** `crew` looks at the URL of the remote `origin`: a host with "github" in its name is used through `gh`, any other host through `glab`, also a self-hosted one. Sign in once with `glab auth login --hostname <host>`. "PR" then means a merge request (MR) in the project of `origin`; a fork gets it in the fork. The checks are the pipeline of the MR and its jobs. A job that failed but may fail (`allow_failure`) does not block, and the merge question names it. Optional manual jobs do not block; a manual job that the pipeline waits for does. A project with merged results pipelines is not supported: its pipelines run on another commit than the one the merge question names. `crew` never approves an MR. When GitLab still needs an approval or an answered discussion, the merge question says so, and the MR stays open.

## Cooking page

[`frontend/`](frontend/) adds one page, Cooking, to T3 Code's own desktop app. The page lists T3 workflow runs and T3 threads from every connected computer. It has three groups:

- **Needs you**: a run with an open question, or paused until you resume it; a thread that waits for you or failed. The longest wait is first.
- **Running**: runs and threads in progress.
- **Recent**: runs and threads that ended in the last 24 hours.

Open a row to go to that run or thread inside T3. Press `/` to filter by text. When a source fails, is off, or still loads, the page says so. Open the page from the pot icon at the bottom of the sidebar, or with **Open Cooking** in the command palette.

This is an unofficial build. It is not affiliated with T3 Tools. A custom frontend runs with the desktop app's permissions: it can read your conversations and run commands on connected computers. Build it from a checkout you trust.

**Build.** You need git, Python 3.9 or later, Node.js, and pnpm or npx. T3 Code names the Node.js version it is made for in its `package.json` (26.15.1 for the pinned version); Node.js 22.23.4 also builds it.

```sh
frontend/build
```

The script fetches T3 Code at the tag in `frontend/T3CODE_VERSION`, adds our files and a small patch, and writes `frontend/dist`. The tag must match the version in **About T3 Code**. For another version, give its tag: `frontend/build <tag>`.

**Load it in the desktop app.** The app needs the folder on its own computer. If you built on another computer, copy the folder first, for example:

```sh
rsync -a --delete <build-computer>:coding-rules/frontend/dist/ ~/t3code-cooking/
```

Save your drafts, because the window reloads. Choose **View > Use Custom Frontend...** (on Windows and Linux, Alt shows the menu), paste the absolute path of the folder, and choose **Trust and Use**. T3 Code remembers the choice. Keep the folder at that path: without it, T3 Code opens its own frontend at the next start.

**After a T3 Code update.** Run `frontend/build <new tag>`, copy the folder again, and restart T3 Code. The pinned tag in `frontend/T3CODE_VERSION` is changed with a PR, not in `~/coding-rules`. When the patch no longer fits, the script says so and keeps the old `frontend/dist`. Use T3 Code's own frontend until the patch is updated.

**Go back.** Choose **View > Restore Bundled Frontend**.

**Limits:**

- It works in the desktop app only, not in the mobile app.
- Workflow runs are shown only where workflows are on, in **Settings > Labs**.
- A run that another run started is shown only when it needs you. A paused run that T3 resumes by itself is in **Running**.
- A run shows the repository or project it is about only when its workflow names one. `crew` has the name of the project's folder in its title.
- T3 gives the page the 500 newest runs, without counting skipped ones, and older runs that wait for you. An older run that still works is not shown. When T3 leaves out runs that wait for you, the page says so.
- The page's own text is in English in every language.

## Live quota

`plan-workers` reads the raw limits of every provider in the role table (percentage left, reset time, length) and calculates its own spend priority and capacity check from them. It asks T3 (`t3 usage limits`, at most 30 seconds) and `quota-axi` at the same time and takes the first valid number for each account: T3's, then quota-axi's. T3's number is valid when:

- it is at most 30 minutes old, and no limit that counts has reset since;
- it belongs to the login the worker will use: a T3 instance of its own or, for a login behind CLIProxyAPI, an account of that proxy;
- for Cursor, it holds Cursor's own limits. T3 can show a proxy's Grok quota in the same place.

T3 refreshes its numbers only while someone uses it, and the scripts never force it. The terminal's own agy login is read from quota-axi only. Without T3, quota-axi alone is used. The scripts ignore quota-axi's `spendPriority`, scopes, and runway.

- **Spend priority**: how much of a candidate's quota would expire unused at the current pace, relative to the time left until the reset. Limits of a day or shorter do not count, so a candidate with only such limits gets 0.
- **Capacity check**: every limit that applies has at least the quota floor left, and at the average pace so far it lasts 30 minutes or until its reset.

A candidate with a limit at 0% is dropped. The rest are ordered like this, with ties in table order:

1. Passes the check and has a spend priority: highest first, then most quota left.
2. Passes, but a limit lacks its reset time or length: most quota left first.
3. Quota unknown.
4. Fails the check. The plan says which limit and asks you before using it.

Every limit counts for every model of its provider, except those `providers` in [factory/factory.yaml](factory/factory.yaml) lists. The plan names a limit that pushes a candidate down or out, so a new one cannot be missed. If it does not belong to that model, add it to the list.

An unknown quota never stops a plan and asks nothing extra. The plan explains it in its own block, also for candidates that were not chosen, so that an expired login does not hide behind the others:

```
  Quota unknown:
    codex (chosen: reviewer): T3's number is 3 hours old; quota-axi: sign-in required. Open T3's Usage page, then plan again.
    claude (not chosen): T3 shows no number for the login claudeAgent; quota-axi: sign-in required. Check the account claudeAgent in T3, then plan again.
    zai (not chosen): quota-axi: failed (rate limited). Plan again later.
```

It gives one reason for each source that was tried, and one action: T3's when T3 answered, otherwise quota-axi's. An [account pool](#account-pools) is listed by its name, also when it has a number but some of its accounts could not be read. It then says how many, and gives the reasons and the action for each such login. When T3 shows only a proxy's quota for Cursor, quota-axi's action counts too. Anything the scripts do not recognize counts as a failed source, and the sources' own text is never printed, because it can hold an email. A provider that no source can read is listed only when it is chosen. In the plan's JSON the block is `unknownQuota`, with fixed reason codes (`sign_in_required`, `source_failed`, `old_number`, `login_not_matched`, `login_not_found`, `no_source`, and [those of logins behind CLIProxyAPI](#logins-behind-cliproxyapi)). `review-change` prints the block for its reviewer.

To add or remove a provider, edit `factory/` and run `bin/build-factory`. It refuses a `quota` name that neither quota-axi nor T3 knows (`quotaSources` lists the names), unless the provider is marked `noSource: true`; its quota is then always unknown. A provider that quota-axi can read also needs `signIn`, the command the plan names when its login has expired.

## Commit hook

The commit hook rejects em dashes and agent `Co-Authored-By` trailers. The diff below the scissors line of `git commit -v` is ignored, and so are comment lines unless `commit.cleanup` is `verbatim` or `whitespace`, which keep them in the commit. It never rewrites the message. Bypass it once with `git commit --no-verify`.

The hooks apply globally to every repository on the machine via `core.hooksPath`. Each repository's own `.git/hooks/<name>` still runs with the same arguments and stdin, and its exit code wins; `commit-msg` runs only after the global checks pass. Linked worktrees use the common Git directory's hooks. Repositories that set a local `core.hooksPath`, such as husky, are unaffected because Git prefers the local value.

## Accounts

Accounts come from T3's settings (`~/.t3/userdata/settings.json`), not from `roles.json`. To add a second login, add a T3 provider instance with its own `CODEX_HOME` or `CLAUDE_CONFIG_DIR` folder. All logins of one provider are one candidate, its [account pool](#account-pools).

### Gemini accounts

Every Antigravity instance that is switched on in T3 is an account of the pool `agy-pool` ([ADR 0018](docs/adr/0018-gemini-workers-run-on-t3s-stored-logins.md)). Its workers run the official `agy` on the login that T3 stores for it. There is nothing to configure here: add the account in T3 and sign in there.

- **Start**: `launch-worker --account <instance>` gives each run a private home folder in `~/.local/state/coding-rules/agy-homes`. It holds links to everything in your home folder except `.gemini`, and a private copy of the stored login. T3's stored logins and the terminal's are only read.
- **Permissions**: the worker follows your own agy settings (`~/.gemini/antigravity-cli/settings.json`). With `toolPermission: always-proceed` there, agy's plan mode does not keep a reviewer or scout from writing files. Without it, agy denies shell commands and the run fails without a report.
- **End**: when the worker ends, also after an error, a timeout, Ctrl-C, or SIGTERM, everything it started is stopped, and the login copy is removed with the rest of the folder's `.gemini`, which includes agy's own logs and conversations. The next start removes what a killed run left behind. A file that the worker made directly in its home folder stays there, and `launch-worker` prints where.
- **Quota**: T3's number for that instance. Only when that is not valid does quota-axi read the account, in a private home folder of the same kind.
- **Login not found**: when T3's stored login is missing, or T3 uses its "unified" login file, the account is not used. The `Quota unknown:` block says so (`login_not_found`). Sign in to that account again in T3.
- **agy terminal login**: the login of `agy` in your terminal is used only when T3 has no account with a usable stored login, for example on a machine without T3. An account that is spent, excluded, or of unknown quota does not bring it in.

### Account pools

When a provider has several logins, they are one candidate, the account pool `agy-pool`, `codex-pool`, or `claude-pool` ([ADR 0020](docs/adr/0020-all-logins-of-a-provider-are-one-pool.md)). It holds the main login, every T3 instance with another login, and the accounts behind CLIProxyAPI. You do not have to care which login is which, and there is nothing to configure. A provider with a single direct login has no pool.

- **Spend priority**: the mean of the accounts that are not spent.
- **Quota left**: the best account's.
- **Capacity check**: passes when one account passes. The pool is dropped when every account is at 0%.
- **Start**: a worker starts on the best login for its model that is not spent. Several workers in one plan are spread over the logins that pass the check. The plan names the login as `account`; without one, the worker starts on the main login.
- **Unknown quota**: an account that cannot be read is left out of the numbers and counted in the `Quota unknown:` block.
- **Exclude**: `--exclude-account codex_2` skips that T3 instance and `--exclude-account codex-main` the main login; the rest of the pool stays usable. `--exclude-account codex-pool` skips the provider.

In the JSON, an entry of a pool in `unknownQuota` also has `pool`, `accounts` (how many it shows), and `accountsRead`. When the pool has several logins, each reason also has `login`.

### Logins behind CLIProxyAPI

Claude Code and Codex can run through CLIProxyAPI (CPA), which picks one of its accounts for each request. All its accounts of that provider are in the account pool, and the login is rated on them when it is compared with the pool's other logins ([ADR 0017](docs/adr/0017-accounts-behind-a-proxy-are-one-pool.md)).

There is nothing to configure here. A login is behind a CPA when its CLI has another base address than the vendor's own: `ANTHROPIC_BASE_URL` in Claude Code's `settings.json`, else in the shell, or `openai_base_url` in Codex's `config.toml`. The CPA must be a usage source in T3 with the same host and port. Only T3 can read these accounts; quota-axi is not asked. When several logins use the same CPA, a worker starts on the main login if it is one of them, otherwise on the first T3 instance.

| Code | Meaning | What to do |
| --- | --- | --- |
| `t3_not_running` | T3 is not running | Start T3 |
| `cpa_not_a_source` | No enabled source in T3 has the CPA's address | Add it as a source in T3 |
| `cpa_not_readable` | T3 shows no account of this provider from the CPA; an HTTP status is quoted | Check the CPA source in T3. After a 404, also check whether CPA was updated to a release without `v0` |
| `account_not_readable` | Some accounts could not be read | Check their sign-in in CPA, or open T3's Usage page when only a limit has reset |
| `old_number` | Every number is too old | Open T3's Usage page |

**Updating CPA:** update it only to a release that still has the `v0` management API, or after the installed T3 has [PR 55686](https://github.com/pingdotgg/t3code/pull/55686) or an equal fix, because T3 cannot read CPA's `v8` API before that. If an update cannot wait, the quota of Claude and Codex is unknown until then.

## Per-project override

A project can put `.agents/roles.json` at its root. It replaces roles one by one, can allow only some model families (`families`) or block more (`limits.excludeFamilies`), and may tighten the limits but never relax them:

```json
{
  "families": ["claude"],
  "roles": {"scout": [{"model": "claude-haiku-5-5", "effort": "low"}]}
}
```

A role entry gives a `model` that is already in the global table, and optionally an `effort`; its family, quota, and the rest come from there. The limits it may tighten are `maxWorkers`, `quotaFloor`, `excludeFamilies`, and `effortCaps`. `plan-workers` refuses to plan, and names the problem, when the file has an unknown key, model, or family, tries to relax a limit (an effort above the cap included), or tries to change the tier, review, or tests rules. When a capped model is listed without an effort, the cap is used.

With a single family allowed, the reviewer and the test writer come from that family too. Each is a model that is not an author model, or else a fresh session of an author model; a test writer is never the implementer's own model. A review by a fresh session of an author model is weaker than a cross-family review. The launch plan says so (ADR 0014).

## Vendor list per machine

On a machine where only some AI vendors are approved, list their model families in `~/.config/coding-rules/machine.json`:

```json
{"families": ["gpt", "claude"]}
```

It means the same as `families` in a project override and applies to every project on the machine: no worker or reviewer comes from another family, and a project override can cut the list further but never add a family back. The launch plan names the allowed families. When the file is present but wrong, `plan-workers` and `review-change` stop and name the problem. Create it before you install anything else, because a script cannot tell which vendors are approved on a machine. Without the file nothing is restricted.

## Weekly scoring

Set up a weekly T3 scheduled task, "Weekly role table scoring", that runs [scoring/RUN.md](scoring/RUN.md) against the default branch. It reports suggested role table changes and never edits `roles.json`.

## Develop

To change a role, a limit, the workflow, or the reviewer's text, edit `factory/`, run `uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/build-factory`, and commit the factory changes with the generated files, `roles.json`, `skills/multi-llm-default/SKILL.md`, and `skills/multi-llm-default/references/review.md`.

The gate needs [uv](https://docs.astral.sh/uv/), which installs Python 3.9 and the packages pinned in `requirements-dev.txt` on its first run.

```sh
uv run --no-project --python 3.9 --with-requirements requirements-dev.txt python bin/gate
```

## License

[MIT](LICENSE). [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) names the parts that come from other projects, with their licenses.
