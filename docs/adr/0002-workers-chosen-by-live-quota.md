# Workers are chosen by live quota headroom, not a fixed order

The strongest model families can have the least quota to spare, and a worker run that ends on a usage limit is wasted. So each role lists candidates, and before the launch plan the orchestrator reads `quota-axi --json` once and takes the candidate with the most headroom that still satisfies the cross-family rule. Without `quota-axi`, it uses the table order and moves to the next candidate on a quota error. T3's usage data is spend history only and has no remaining-quota view, so it informs re-scoring, not selection.

Refined by ADR 0009: quota is read per account (every enabled T3 provider instance) and ranked by spend pace within a tier that Jev picks.

ADR 0012 replaces the measure used for ranking: our own spend priority and capacity check, calculated from raw limits. `quota-all`, the command that showed every account's quota, is gone.

ADR 0016 replaces the claim that T3 has no view of remaining quota: T3 is now the first source and quota-axi the fallback.

Accounts: each enabled T3 provider instance is an account. `plan-workers` reads their quota and ranks them like any other candidate with no special case, and a worker is pinned to its account at start (`t3Instance`, or `launch-worker --account`).
