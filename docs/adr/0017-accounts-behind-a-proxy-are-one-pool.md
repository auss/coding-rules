# Accounts behind a proxy are one account pool

Claude Code and Codex can run through CLIProxyAPI (CPA), which holds several logins and picks one for each request. Their quota stayed unknown after ADR 0016: quota-axi cannot read a login behind a proxy, and T3's rows for the proxy's accounts did not count. Now all accounts of one provider behind one CPA are one candidate, an account pool. (Extended by ADR 0020: the pool holds all logins of the provider, also direct ones and those behind another CPA.)

- **Detection**: a login is behind a CPA when its CLI has another base address than the vendor's own: `env.ANTHROPIC_BASE_URL` in the `settings.json` of a Claude Code folder, else the shell's `ANTHROPIC_BASE_URL`, and the top-level `openai_base_url` in the `config.toml` of a Codex folder. Claude Code's settings win over the shell (tested on 2026-12-24 with version 2.1.347).
- **Matching**: T3's settings give the address of each usage source, and its host and port must equal the CLI's. A row of `t3 usage limits` belongs to the source whose key its `id` holds. Only these rows count for the pool, and quota-axi is not asked.
- **Numbers**: each account is checked and rated on its own. The pool's spend priority is the mean of the accounts that are not spent and have one, and its quota left is the best account's. It passes the capacity check when one account does, and it is spent when all are. An account that cannot be read is left out, and the plan says how many were. When none can be read, or the readable ones are all spent, the quota is unknown.
- **Start**: a worker starts on the main login when that one uses the CPA, otherwise on the first T3 instance that does. `--exclude-account codex-pool` drops the pool. Excluding an instance only means that no worker starts on that login. (Replaced by ADR 0020 when the pool has other logins too: the best one is chosen, and `codex-pool` drops the whole provider.)

## Considered options

- **One candidate per account in the CPA.** Rejected: CPA picks the account, so the plan would promise one that the worker may not get.
- **Configure the CPA in `roles.json`.** Rejected: the CLI's settings already say where it connects, and a second place would drift from them.
- **Match by T3's `sourceLabel`.** Rejected: it is free text that the owner can change. The host is only its default.
- **Read CPA's management API ourselves.** Rejected: it needs the management key, and T3 already reads it.
- **The best account's spend priority for the whole pool.** Rejected: CPA spreads the requests, so one account's surplus is not the worker's.

## Consequences

- Only T3 can measure a pool. When it is not running or does not have the CPA as a source, the quota is unknown, and the plan names the fix in T3 or CPA, never a sign-in command of the CLI.
- Any address that is not the vendor's own counts as a CPA, also another kind of gateway. Its quota is then unknown.
- The mean assumes that CPA spreads requests evenly (`round-robin`, its default).
- T3 shows Claude accounts that share an email as one row ([T3 issue](https://github.com/pingdotgg/t3code/issues/28142)), and an account it has never read not at all, so neither is in the count.
- T3 reads CPA's `v0` management API. The README says when CPA may be updated.
