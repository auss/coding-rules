# All logins of a provider are one account pool

`plan-workers` ranked every login of a provider as its own candidate, and only accounts behind one CLIProxyAPI (CPA) counted as a pool (ADR 0017). On a machine with several Gemini accounts the plan therefore talked about single logins, and reported a spent one as left out although another could do the work. On 2026-12-26 the owner decided that a system with several subscriptions of one provider uses all of them, and that nobody has to care which one is which.

So when a provider has more than one login, they are one candidate, the account pool `<provider>-pool`: T3 instances, the main login, accounts behind a CPA, or a mix. A provider with a single direct login is planned as before.

- **Numbers**: the rules of ADR 0017, over all accounts. The spend priority is the mean of the accounts that are not spent, the quota left is the best account's, the capacity check passes when one account passes, and the pool is spent only when every account is known to be.
- **Start**: the scripts choose a login that can start, is not excluded, and is not spent, best first by the rank of ADR 0012. They choose per model, because the limits that count differ per model. A login behind a CPA is rated on the accounts there. Workers of one plan are spread over the logins that pass the capacity check: the least used one comes first, then the best.
- **Unreadable accounts**: they stay out of the numbers. The unknown-quota block counts them and gives each one's action, also for a missing stored login. A single account never gets a "left out" note.
- **Excluding**: `--exclude-account <instance>` removes one login, `<provider>-main` the main login, which has no `account` in the plan and can be without a T3 instance, and `<provider>-pool` the whole provider.
- **One login, one count**: T3 instances with the same login are merged as before. An account behind a CPA that is also a direct login, or behind another CPA, counts once in the pool.

## Considered options

- **Keep one candidate per login and hide the notes.** Rejected: the plan would still depend on which login is which.
- **A second kind of pool for direct logins, beside the CPA's.** Rejected: a provider with both would have two candidates again, and the rules would exist twice.
- **One pool per CPA, named with its host.** Rejected: it is the same provider, and the owner should not have to tell them apart.
- **The best login's spend priority for the pool.** Rejected: the pool stands for all subscriptions of the provider, and ADR 0017 already uses the mean.
- **Start every worker on the best login.** Rejected: workers that run at the same time would use up one account while others have quota.

## Consequences

- A provider is ranked by the mean, so one login with much quota to spare raises it less than before when the others have little.
- When the readable logins fail the capacity check and another login is unreadable, the pool fails the check, so the owner is asked, although the worker would start on the unreadable login.
- When every login that can start is spent and another has no usable stored login, the pool is not known to be spent, but no worker can start on it. It is not planned, and the unknown-quota block names the login to repair.
- A plan spreads only its own workers. It does not know what earlier plans started.
- A worker that ends because its login ran out costs one more plan, with that login excluded.
