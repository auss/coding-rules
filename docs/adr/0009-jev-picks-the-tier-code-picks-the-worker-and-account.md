# Jev picks the task's tier; code picks the worker and its account

Orchestrators misjudge how big a task is (ADR 0006), and worker selection saw one login per provider, so a second account with quota to spare would sit unused while the roles of its model family were avoided for lack of quota. So selection now has two halves. Jev (typesafe.ai) reads the owner's request and the orchestrator's short spec and picks the tier: tiny, routine, or hard. A clear answer binds, except that the orchestrator may move a task up, never down. Code then ranks the tier's candidates across every account by quota and spend pace. Accounts are the enabled T3 provider instances read from T3's settings file, one per distinct login, and a worker planned on an account starts there or not at all. `roles.json` names only providers. Both halves are ported from Firstmate's dispatch resolver and account pin (MIT, Kun Chen) rather than shared with it, so this repo stays independent of Firstmate's home layout.

## Considered options

- **Jev ranks models directly.** Rejected: Jev knows nothing about models or quota. Firstmate measured the split used here (rule from Jev, every gate in code) at 0 wrong profiles on clear results.
- **Declare accounts in `roles.json`.** Rejected: T3 already names each login and its folder, and a second list would drift from it.
- **T3's Usage → Limits as the quota source.** Rejected for now: it has no CLI or agent interface, it shows pooled numbers that refresh at most every five minutes, and it lacks agy and `spendPriority`. quota-axi stays the source. This also corrects ADR 0002, which says T3 has no remaining-quota view. (Replaced by ADR 0016: T3 now has a command for its limits and is the first source.)
- **Switch agy's global login (agy-cli-manager).** Rejected: switching changes the account under a running worker. An agy instance with its own folder is refused until a per-process login is proven. (The refusal is replaced by ADR 0018: each run gets its own login through a private home folder.)

## Consequences

- Worker selection depends on T3's `settings.json` format: `providerInstances[*].driver`, `enabled`, `config.homePath`, and the instance's `CODEX_HOME` or `CLAUDE_CONFIG_DIR`. Without the file, behavior falls back to the main logins. (Since ADR 0017 the logins behind one proxy are one account pool, and it depends on `usageLimitSources` and the CLIs' own settings too.)
- Each launch plan sends the request and spec to `api.typesafe.ai`. When Jev is unavailable or unsure, or answers that no listed rule applies, planning falls back to the orchestrator's choice and ADR 0006's "when in doubt, not tiny".
- Within a role, an account with a bounding scope spent (0% or `exhausted_now`) is dropped, and the rest are ranked by the lowest `spendPriority` of their bounding scopes. A candidate below the quota floor is not dropped: it ranks last and the plan flags it, so the owner decides, as before. The ranking applies to every role, including the reviewer `review-change` picks. (Replaced by ADR 0012: the ranking uses our own spend priority, and a capacity check replaces the floor.)
- The `tiny` rule declares `min_confidence: 0.9`. In a test, a three-line token-lifetime change matched `tiny` at probability 0.77 under the first wording; with security examples in the rule texts and the floor, it resolved to `implementer-hard` at 0.98.
