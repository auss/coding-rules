# Gemini workers run on T3's stored logins

T3 can hold several Antigravity accounts, but workers used only the login of `agy` in the terminal, because agy keeps one login per home folder and ADR 0009 refused the rest. Workers can run at the same time on different accounts when each has its own `HOME`. So now every Antigravity instance switched on in T3 is an account, told apart by its name, and a worker runs the official `agy` on the login that T3 stores for it. (Since ADR 0020 these accounts are one candidate, `agy-pool`, not one each.)

- **Stored login**: `providers/antigravity/<SHA-256 of the instance's name>/antigravity-acp/antigravity-oauth-token` beside T3's settings file. When it is missing, a link, or not a regular file, or T3 marks that it uses its "unified" login file, the account is never planned or started, and the plan says why. (Since ADR 0020 it is counted as an unreadable account of the pool.)
- **Private home folder**: one per run, in `~/.local/state/coding-rules/agy-homes`, mode 0700. It holds links to every entry of the real home folder except `.gemini`. Its own `.gemini` holds links to `AGENTS.md`, `skills`, and `config`, and a copy of the login with mode 0600.
- **Cleanup**: when the worker ends, on a timeout, and on SIGINT, SIGTERM, or SIGHUP, everything it started is stopped, and then the links and the whole `.gemini` are removed. Files the worker made directly in the home folder stay, but no login file among them. The cleanup works on open folders, enters only real ones, and unlinks everything else, so it cannot reach through a link.
- **Permissions**: the worker follows the owner's own agy settings, passed with `--settings`, which agy reads but never saves to. Without them agy 1.6.4 denies a worker's shell commands in plan mode, and can end with exit code 0 and an empty report. The owner chose this.
- **Killed runs**: a run holds a lock on its folder, and its worker inherits it. The next start cleans every folder without a holder.
- **Quota**: T3's row for the instance, under the rules of ADR 0016. Otherwise quota-axi reads the account in a private home folder of the same kind.
- **agy terminal login**: a candidate only when T3 has no account with a usable stored login. Its quota comes from quota-axi. (Since ADR 0020 it is then the login that `agy-pool` starts on, when T3 has accounts without one.)

## Considered options

- **Through CLIProxyAPI, as for Claude and Codex.** Rejected: Google's terms forbid it with Antigravity logins, and accounts get blocked for it.
- **A Gemini API key.** Left out until it is needed: it is billed per use.
- **Point agy at another folder with `GEMINI_HOME`.** Not possible: agy ignores it for its login.
- **One home folder per account.** Rejected: the first worker to finish would remove the login of a second one on the same account.
- **Find killed runs by process id.** Rejected: ids are reused, and a lock ends with its last holder.
- **Allow only `git` and `gh`.** Rejected: one denied command ended the run without a report, and a reviewer runs the repository's own checks.
- **agy's `--sandbox`.** Rejected: it did not stop file writes in a test, and `gh` lost its sign-in.
- **A link to the settings file.** Rejected: agy could save to it.
- **Keep agy's state in `.gemini` after a run.** Rejected: its logs hold the account's email, and every run would leave a folder behind.
- **A temporary folder of the system.** Rejected: its place can differ between two starts, and then a killed run's login would stay.

## Consequences

- This depends on T3's internal folder layout. When it changes, the accounts are not used, and the plan says that their stored login was not found.
- A login that agy refreshes during a run is refreshed in the copy only.
- The worker reaches the real home folder through the links, as any worker does.
- A program that replaces a file directly in `HOME` replaces the link, so its change stays in the run's folder.
- With `toolPermission: always-proceed` in the agy settings, plan mode does not make a reviewer or scout read-only: in a test it created files inside and outside the repository. Only its brief forbids that, on the terminal login too.
- `launch-worker` counts an empty report as a failure, on every route.
- After SIGKILL the login copy stays until the next start of `launch-worker`. A worker that outlives its launcher keeps its copy until it ends.
- Outside Linux, a process that left the worker's process group and lost its parent is not stopped.
